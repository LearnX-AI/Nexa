"""NEXA-M5-005: edge identity, session continuity and access control.

Acceptance: users retain only approved offline capabilities, privilege cannot silently
expand during disconnection, and reconnect reconciles identity state safely.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from typing import Dict, Optional

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from v1.edge import identity as eid
from v1.edge.identity import IdentityState, OFFLINE_PERMISSIONS
from v1.edge.outbox import Outbox
from v1.identity import assertion as A
from v1.identity.rbac import permissions_for

from . import test_edge as te

school_node = te.school_node     # the school-node fixture of the M2-009 tests
home = te.home

KEY = bytes.fromhex("11" * 32)


def _ast(roles=("student",), sub="moodle:7", email="pupil@stu.edunex.edu.pg", school="hutjena", **kw):
    return A.issue(KEY, school_id=school, sub=sub, email=email, name="Test User", roles=roles, **kw)


# ------------------------------------------------------------------ the assertion itself

def test_an_assertion_is_verified_strictly_and_used_once():
    seen = A._Seen()
    ok = A.verify(_ast(), KEY, school_id="hutjena", seen=seen)
    assert ok["email"] == "pupil@stu.edunex.edu.pg" and ok["roles"] == ["student"]
    t = _ast()
    A.verify(t, KEY, school_id="hutjena", seen=seen)
    cases = {
        "already used": lambda: A.verify(t, KEY, school_id="hutjena", seen=seen),
        "bad signature": lambda: A.verify(_ast(), bytes(32), school_id="hutjena", seen=seen),
        "another school": lambda: A.verify(_ast(school="pomnsoe"), KEY, school_id="hutjena", seen=seen),
        "expired": lambda: A.verify(_ast(now=time.time() - 1000), KEY, school_id="hutjena", seen=seen),
        "lifetime too long": lambda: A.verify(_ast(ttl=3600), KEY, school_id="hutjena", seen=seen),
        "unknown role": lambda: A.verify(_ast(roles=("platform_admin",)), KEY, school_id="hutjena", seen=seen),
        "issuer not allowed": lambda: A.verify(_ast(), KEY, school_id="hutjena", issuers={"moodle:https://x"}, seen=seen),
    }
    for why, f in cases.items():
        with pytest.raises(A.AssertionError_, match=why):
            f()
    head, body, mac = _ast(roles=("student",)).split(".")
    forged = json.loads(base64.urlsafe_b64decode(body + "==="))
    forged["roles"] = ["teacher"]                          # change the role, keep the signature
    nb = base64.urlsafe_b64encode(json.dumps(forged).encode()).rstrip(b"=").decode()
    with pytest.raises(A.AssertionError_, match="bad signature"):
        A.verify(f"{head}.{nb}.{mac}", KEY, school_id="hutjena", seen=seen)


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_the_moodle_plugin_signs_what_the_node_accepts(tmp_path):
    plugin = os.path.join(os.path.dirname(__file__), "..", "integrations", "moodle", "local_nexa_integration",
                          "classes", "assertion.php")
    stub = tmp_path / "run.php"
    stub.write_text("""<?php
namespace { define('MOODLE_INTERNAL', 1); $CFG = (object)['wwwroot' => 'https://hutjena.edunex.edu.pg'];
  class DBStub { public $teacher = false; function record_exists_sql($s, $p) { return $this->teacher; } }
  $DB = new DBStub(); $DB->teacher = ($argv[1] === 'teacher');
  function is_siteadmin($u) { return $u->id == 2; } function fullname($u) { return $u->firstname . ' ' . $u->lastname; } }
namespace core { class text { static function strtolower($s) { return strtolower($s); } } }
namespace { class_alias('core\\\\text', 'core_text'); require '""" + plugin + """';
  $u = (object)['id' => (int)$argv[2], 'email' => 'Mr.Kila@EduNex.edu.pg', 'firstname' => 'Kila', 'lastname' => 'Ōma'];
  echo \\local_nexa_integration\\assertion::make($u, str_repeat('11', 32), 'hutjena'); }
""")
    for who, uid, want in (("teacher", 15, ["teacher"]), ("student", 16, ["student"]), ("student", 2, ["school_admin"])):
        tok = subprocess.run(["php", str(stub), who, str(uid)], capture_output=True, text=True, check=True).stdout
        c = A.verify(tok, KEY, school_id="hutjena", issuers={"moodle:https://hutjena.edunex.edu.pg"})
        assert c["roles"] == want and c["email"] == "mr.kila@edunex.edu.pg" and c["name"] == "Kila Ōma"
        assert c["sub"] == f"moodle:{uid}" and c["exp"] - c["iat"] == 300


# ------------------------------------------------------------------ offline capabilities and privilege

def _state(tmp_path, clock=None):
    ob = Outbox(str(tmp_path / "outbox.sqlite"))
    st = IdentityState(str(tmp_path), enqueue=lambda kind, p: ob.enqueue("identity", kind, p),
                       clock=clock or time.time)
    return st, ob


def _claims(roles, sub="moodle:9", iat=None):
    return {"sub": sub, "email": f"{sub[7:]}@edunex.edu.pg", "roles": list(roles), "iat": iat or time.time()}


def test_offline_users_keep_only_the_approved_capabilities(tmp_path):
    st, _ = _state(tmp_path)
    for asked in (["student"], ["teacher"], ["school_admin"], ["teacher", "school_admin"]):
        roles, _ = st.admit(_claims(asked, sub=f"moodle:{len(asked)}{asked[-1]}"), online=False)
        assert not (set(roles) & eid.ADMIN_ROLES)                 # no admin role is ever honoured offline
        allowed = set().union(*(OFFLINE_PERMISSIONS.get(r, set()) for r in roles))
        held = permissions_for(roles)
        for privileged in ("admin", "knowledge.admin", "knowledge.edge.sync", "agents.approve", "agents.admin",
                           "knowledge.lms.admin", "knowledge.lms.sync", "tools.invoke"):
            assert privileged not in held and privileged not in allowed
    with pytest.raises(eid.Refused) as e:                       # privileged operations need the link
        eid.privileged_check(["school_admin"], online=False, confirmed_online=True)
    assert e.value.status == 503
    with pytest.raises(eid.Refused) as e:
        eid.privileged_check(["school_admin"], online=True, confirmed_online=False)
    assert e.value.status == 403
    eid.privileged_check(["school_admin"], online=True, confirmed_online=True)


def test_privilege_cannot_expand_silently_while_offline(tmp_path):
    st, ob = _state(tmp_path)
    roles, notes = st.admit(_claims(["school_admin"], sub="moodle:5"), online=False)
    assert roles == ["student"] and "withheld while offline: school_admin" in notes[0]
    roles, notes = st.admit(_claims(["teacher"], sub="moodle:6"), online=False)     # a new teacher, appointed offline
    assert roles == ["teacher"] and "provisional" in notes[0]
    st.admit(_claims(["teacher"], sub="moodle:6"), online=False)                    # reported once, not every request
    events = [b["payload"]["event"] for b in ob.due_batch() if b["stream"] == "identity"]
    assert events == ["privilege_withheld", "provisional_grant"]
    assert st.status()["provisional"][0]["sub"] == "moodle:6"
    roles, _ = st.admit(_claims(["school_admin"], sub="moodle:5"), online=True)     # back online: honoured
    assert roles == ["school_admin"]
    st.admit(_claims(["teacher"], sub="moodle:6"), online=True)
    assert st.status()["provisional"] == []
    assert "provisional_confirmed" in [b["payload"]["event"] for b in ob.due_batch() if b["stream"] == "identity"]


def test_revocation_offline_and_reconnect_reconciliation(tmp_path):
    t = [1_800_000_000.0]
    st, ob = _state(tmp_path, clock=lambda: t[0])
    st.admit(_claims(["teacher"], sub="moodle:8", iat=t[0]), online=False)
    t[0] += 60
    st.revoke(subject="moodle:8", reason="lost device", source="local")
    with pytest.raises(eid.Refused, match="lost device"):                      # sessions from before are refused
        st.admit(_claims(["teacher"], sub="moodle:8", iat=t[0] - 30), online=False)
    t[0] += 60
    assert st.admit(_claims(["teacher"], sub="moodle:8", iat=t[0]), online=False)  # a fresh sign-in is fine
    assert any(b["kind"] == "revocation" for b in ob.due_batch())               # reported to core
    on_file = json.load(open(st.revocations_file))["revocations"]
    assert on_file[0]["subject"] == "moodle:8" and oct(os.stat(st.revocations_file).st_mode)[-3:] == "644"
    # reconnect: core adds a suspension; nothing local is lost
    core = [{"subject": "moodle:44", "not_before": t[0], "until": t[0] + 3600, "reason": "suspended by core"}]
    r = st.reconcile(core)
    assert r["core_revocations_added"] == 1
    with pytest.raises(eid.Refused, match="suspended by core"):                 # until: new sign-ins refused too
        st.admit(_claims(["student"], sub="moodle:44", iat=t[0] + 10), online=True)
    assert st.reconcile([]) == {"core_revocations_added": 0, "provisional_outstanding": 1}   # moodle:8, until online
    assert {x["subject"] for x in st.all_revocations()} == {"moodle:8", "moodle:44"}   # reconnect never removes one


def test_a_rebuilt_node_gets_its_schools_revocations_back(tmp_path, monkeypatch):
    from v1.edge import web
    from v1.edge.inbox import Inbox
    from v1.knowledge import config
    monkeypatch.setattr(config, "EDGE_PACKAGE_DIR", str(tmp_path / "core"))
    inbox = Inbox(str(tmp_path / "core" / "inbox.sqlite"))
    r = inbox.receive("hutjena:edge", "hutjena", "e1", [{"id": "r1", "stream": "identity", "seq": 1, "kind": "revocation",
                                                         "payload": {"subject": "moodle:8", "not_before": 1.0,
                                                                     "reason": "lost device", "email": ""}}])
    assert r["results"][0]["status"] == "committed"
    os.makedirs(tmp_path / "core" / "identity")
    json.dump({"revocations": [{"email": "x@edunex.edu.pg", "not_before": 2.0, "reason": "core"}]},
              open(tmp_path / "core" / "identity" / "hutjena-revocations.json", "w"))
    got = web.core_revocations("hutjena")
    assert {g.get("subject") or g.get("email") for g in got} == {"moodle:8", "x@edunex.edu.pg"}
    assert web.core_revocations("pomnsoe") == []                               # never another school's
    fresh, _ = _state(tmp_path / "rebuilt")
    assert fresh.reconcile(got)["core_revocations_added"] == 2


# ------------------------------------------------------------------ over HTTP on a school node

def test_school_node_accepts_lms_users_and_applies_offline_rules(school_node, monkeypatch):
    from v1.edge import web
    from v1.knowledge import config
    c, _ = school_node
    monkeypatch.setattr(config, "EDGE_ASSERTION_KEY", KEY.hex())
    monkeypatch.setattr(config, "EDGE_ASSERTION_ISSUERS", set())
    monkeypatch.setattr(web.Link, "up", False)
    monkeypatch.setattr(web.Link, "last_ok", 0.0)
    pom = dict(school="pomnsoe")
    h = {"Authorization": "Bearer " + _ast(roles=("teacher",), sub="moodle:31", email="t@edunex.edu.pg", **pom)}
    a = c.post("/v1/knowledge/answer", headers=h, json={"question": "During which phase of the cell cycle is DNA copied?"})
    assert a.status_code == 200                                         # a teacher can work offline
    adm = {"Authorization": "Bearer " + _ast(roles=("school_admin",), sub="moodle:2", email="a@edunex.edu.pg", **pom)}
    assert c.post("/v1/edge/sync", headers=adm).status_code == 403     # admin withheld offline
    assert c.post("/v1/edge/identity/revoke", headers=adm, json={"subject": "moodle:31", "reason": "x"}).status_code == 403
    assert c.post("/v1/knowledge/ingest", headers=h).status_code == 409  # read-only node, whatever the role
    monkeypatch.setattr(web.Link, "up", True)                           # the link is back
    monkeypatch.setattr(web.Link, "last_ok", time.time())
    assert c.post("/v1/edge/sync", headers=adm).status_code == 200      # honoured online (the pull itself may fail)
    r = c.post("/v1/edge/identity/revoke", headers=adm, json={"subject": "moodle:31", "reason": "left school"})
    assert r.status_code == 200
    a = c.post("/v1/knowledge/answer", headers=h, json={"question": "What is DNA?"})
    assert a.status_code == 401 and "left school" in a.json()["detail"]
    bad = {"Authorization": "Bearer " + _ast(school="hutjena")}       # signed for another school
    assert c.post("/v1/knowledge/answer", headers=bad, json={"question": "x"}).status_code == 401
    st = c.get("/v1/edge/identity", headers=adm).json()
    assert st["online"] is True and st["revocations"][-1]["subject"] == "moodle:31"


# ------------------------------------------------------------------ the school chat (v0)

SRC = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()


def _v0(tmp_path, mode="assertion", owners=None):
    ns = {"os": os, "re": re, "json": json, "base64": base64, "uuid": uuid, "threading": threading,
          "Optional": Optional, "Dict": Dict, "HTTPException": HTTPException, "BaseModel": BaseModel,
          "datetime": __import__("datetime"), "normalize_email_address": lambda e: (e or "").strip().lower()}
    os.environ.update({"NEXA_IDENTITY_MODE": mode, "NEXA_ASSERTION_KEY": KEY.hex(), "NEXA_SCHOOL_ID": "hutjena",
                       "NEXA_REVOCATIONS_FILE": str(tmp_path / "revocations.json")})
    try:
        exec(SRC[SRC.index("# ==================== SIGNED SCHOOL IDENTITY"):SRC.index("# ====================== FASTAPI")], ns)
    finally:
        for k in ("NEXA_IDENTITY_MODE", "NEXA_ASSERTION_KEY", "NEXA_SCHOOL_ID", "NEXA_REVOCATIONS_FILE"):
            os.environ.pop(k, None)
    ns["_session_owned_by"] = lambda sid, email: (owners or {}).get(sid, email) == email
    app = FastAPI()
    ns["app"] = app
    app.add_middleware(ns["SchoolIdentityGate"])
    i, j = SRC.index("class SessionRequest(BaseModel):"), SRC.index("@app.post(\"/upload\")")
    exec(SRC[i:j], ns)

    class Chat(BaseModel):
        message: str
        user_email: Optional[str] = None
        user_name: Optional[str] = None

    def role_of(email):
        ident = ns["_IDENTITY"].get()
        return ident["role"] if ident else ("teacher" if email.endswith("@edunex.edu.pg") else "student")

    @app.post("/chat")
    def chat(req: Chat):
        return {"email": req.user_email, "name": req.user_name, "role": role_of(req.user_email)}

    @app.get("/api/chat-sessions/{email}")
    def sessions(email: str):
        return {"email": email}

    @app.get("/api/chat-history/{sid}")
    def history(sid: str):
        return {"sid": sid}
    return TestClient(app), ns


def test_the_school_chat_trusts_the_signed_identity_not_the_email(tmp_path):
    c, ns = _v0(tmp_path, owners={"s-other": "someone@stu.edunex.edu.pg"})
    forged = {"message": "hi", "user_email": "principal@edunex.edu.pg", "user_name": "Principal"}
    assert c.post("/chat", json=forged).status_code == 401                         # no session: refused
    s = c.post("/api/session", json={"assertion": _ast(roles=("student",), email="pupil@stu.edunex.edu.pg")}).json()
    assert s["role"] == "student" and s["email"] == "pupil@stu.edunex.edu.pg"
    h = {"X-NEXA-Session": s["session_token"]}
    r = c.post("/chat", headers=h, json=forged).json()
    assert r == {"email": "pupil@stu.edunex.edu.pg", "name": "Test User", "role": "student"}   # the body is ignored
    assert c.get("/api/chat-sessions/principal@edunex.edu.pg", headers=h).status_code == 403
    assert c.get("/api/chat-sessions/pupil@stu.edunex.edu.pg", headers=h).status_code == 200
    assert c.get("/api/chat-history/s-other", headers=h).status_code == 403
    t = c.post("/api/session", json={"assertion": _ast(roles=("student",), sub="moodle:70",
                                                       email="new.teacher@edunex.edu.pg")}).json()
    assert t["role"] == "student"                                       # the LMS says student: the email domain does not count
    tok = _ast()
    assert c.post("/api/session", json={"assertion": tok}).status_code == 200
    assert c.post("/api/session", json={"assertion": tok}).status_code == 401   # one use
    assert c.post("/api/session", json={"assertion": _ast(school="pomnsoe")}).status_code == 401
    tampered = s["session_token"][:-2] + ("AA" if not s["session_token"].endswith("AA") else "BB")
    assert c.post("/chat", headers={"X-NEXA-Session": tampered}, json=forged).status_code == 401
    # a revocation on the node ends the session at once
    json.dump({"revocations": [{"subject": "moodle:7", "not_before": time.time() + 1, "reason": "left school"}]},
              open(tmp_path / "revocations.json", "w"))
    assert c.post("/chat", headers=h, json=forged).status_code == 401
    assert c.post("/api/session", json={"assertion": _ast()}).status_code == 401
    (tmp_path / "revocations.json").write_text("{not json")                   # unreadable list: fail closed
    s2 = _ast(sub="moodle:99", email="other@stu.edunex.edu.pg")
    assert c.post("/api/session", json={"assertion": s2}).status_code == 401


def test_legacy_mode_is_unchanged_until_a_school_switches(tmp_path):
    c, _ = _v0(tmp_path, mode="legacy")
    r = c.post("/chat", json={"message": "hi", "user_email": "t@edunex.edu.pg"}).json()
    assert r["email"] == "t@edunex.edu.pg" and r["role"] == "teacher"


def test_the_chat_page_exchanges_the_assertion_and_sends_the_session():
    page = open(os.path.join(os.path.dirname(__file__), "..", "..", "index.html"), encoding="utf-8").read()
    assert "urlParams.get('assertion')" in page and "'/api/session'" in page
    assert "X-NEXA-Session" in page and "searchParams.delete('assertion')" in page
    assert "window.nexaSessionInfo && window.nexaSessionInfo.role" in page


def test_v0_and_v1_agree_on_assertions(tmp_path):
    _, ns = _v0(tmp_path)
    tok = _ast(roles=("teacher",))
    assert ns["verify_school_assertion"](tok)["roles"] == ["teacher"]
    assert A.verify(tok, KEY, school_id="hutjena", one_time=False)["roles"] == ["teacher"]
    for bad in (_ast(ttl=3600), _ast(school="pomnsoe"), _ast(now=time.time() - 1000)):
        with pytest.raises(HTTPException):
            ns["verify_school_assertion"](bad)
        with pytest.raises(A.AssertionError_):
            A.verify(bad, KEY, school_id="hutjena", one_time=False)
