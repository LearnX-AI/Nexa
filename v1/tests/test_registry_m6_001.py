"""NEXA-M6-001: national school-node registry and fleet coordination.

Acceptance:
  A1 every managed school node is uniquely identifiable;
  A2 central systems can determine health/version state without exposing learner data;
  A3 stale, unknown and untrusted nodes are clearly flagged;
  A4 node onboarding and offboarding are auditable.
"""

import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from v1.edge import enroll
from v1.edge.inbox import Inbox
from v1.edge.registry import STATUS_KEYS, Registry, RegistryError, summary
from v1.identity import tokens
from v1.knowledge import config
from v1.knowledge import main as km

MASTER = bytes(range(32))
SECRET = "pupil@school.pg said 7123 4567 in her essay about osmosis"


def _issue(sub, roles, typ, ttl, extra):
    return json.dumps({"sub": sub, "roles": roles, "typ": typ, "ttl": ttl, **extra})


def _health(ib, school, host, seq, release="447b837", **extra):
    payload = {"schema": "nexa.node-health/1", "school": school, "node": host,
               "services": {"nexa": "active"}, "versions": {"code": {"release": release}, "chat": "abc123def456"},
               "package": {"current": 7}, "disk": {"data": {"free_gb": 400.0}},
               "outbox": {"pending": 0, "rejected": 0}, **extra}
    key = f"{school}:edge:{school}:{host}"
    ib.receive(key, school, "e1", [{"stream": "health", "seq": seq, "id": f"{key}-{seq}",
                                    "kind": "node_health", "payload": payload}])


def _onboard(d, school, host, reg=None):
    reg = reg or Registry.at(d)
    reg.register(school, host, actor="sehan")
    enroll.redeem(d, enroll.make_code(d, school, host, issued_by="sehan"), host, MASTER, _issue)
    return reg.live(school, host)


# ---- A1: unique identity -------------------------------------------------------------------------

def test_each_node_has_a_unique_id_that_is_never_reused(tmp_path):
    reg = Registry.at(str(tmp_path))
    a = reg.register("hutjena", "tegra-ubuntu", actor="sehan", school_name="Hutjena Secondary", region="Bougainville")
    assert a["node_id"].startswith("nxn-") and a["state"] == "planned" and a["subject"] == "edge:hutjena:tegra-ubuntu"
    assert a["hardware"] == "jetson-orin-nx-16gb" and a["runtime"] == "edge-v1" and a["cohort"] == "pilot"
    assert "image_generation" not in a["capabilities"] and "local_inference" in a["capabilities"]
    with pytest.raises(RegistryError, match="already registered"):
        reg.register("hutjena", "tegra-ubuntu", actor="sehan")
    # The same host name at another school is another node.
    b = reg.register("pomnsoe", "tegra-ubuntu", actor="sehan")
    assert b["node_id"] != a["node_id"]
    # A replacement machine: the old record is decommissioned, the new one gets a new id.
    reg.decommission(a["node_id"], actor="sehan", reason="board failed; replaced")
    c = reg.register("hutjena", "tegra-ubuntu", actor="sehan")
    assert c["node_id"] not in (a["node_id"], b["node_id"])
    assert reg.get(a["node_id"])["state"] == "decommissioned"
    assert reg.live("hutjena", "tegra-ubuntu")["node_id"] == c["node_id"]
    with pytest.raises(RegistryError, match="decommissioned"):
        reg.update(a["node_id"], actor="sehan", cohort="stable")


def test_profiles_and_rollout_are_validated(tmp_path):
    reg = Registry.at(str(tmp_path))
    core = reg.register("nsoe", "spark-e531", actor="sehan", role="core", hardware="dgx-spark")
    assert core["runtime"] == "core-v1" and "image_generation" in core["capabilities"]
    for bad in ({"hardware": "raspberry"}, {"cohort": "beta"}, {"role": "hub"}, {"capabilities": ["chat", "mining"]}):
        with pytest.raises(RegistryError):
            reg.register("sogeri", "n1", actor="sehan", **bad)
    with pytest.raises(RegistryError):
        reg.register("sogeri", "x; rm -rf /", actor="sehan")
    n = reg.register("sogeri", "tegra-ubuntu", actor="sehan")
    n = reg.update(n["node_id"], actor="sehan", cohort="canary", capabilities=["chat", "curriculum_rag"],
                   hardware="dgx-spark", reason="moved to bigger hardware")
    assert n["cohort"] == "canary" and n["capabilities"] == ["chat", "curriculum_rag"] and n["hardware"] == "dgx-spark"


def test_registry_refuses_personal_data_in_free_text(tmp_path):
    reg = Registry.at(str(tmp_path))
    with pytest.raises(RegistryError, match="personal data"):
        reg.register("hutjena", "n1", actor="sehan", notes="contact the principal at head@hutjena.pg")
    with pytest.raises(RegistryError, match="personal data"):
        reg.register("hutjena", "n1", actor="sehan", notes="call +675 7123 4567")
    n = reg.register("hutjena", "n1", actor="sehan", notes="in the library, on the UPS")
    with pytest.raises(RegistryError):
        reg.update(n["node_id"], actor="sehan", notes="student jane@school.pg")
    cols = {r[1] for r in sqlite3.connect(tmp_path / "registry.sqlite").execute("PRAGMA table_info(nodes)")}
    assert not cols & {"email", "user", "users", "learner", "student", "phone"}


# ---- onboarding through enrolment ----------------------------------------------------------------

def test_only_registered_active_nodes_can_be_enrolled(tmp_path):
    d = str(tmp_path)
    with pytest.raises(ValueError, match="not registered"):
        enroll.make_code(d, "hutjena", "tegra-ubuntu")
    reg = Registry.at(d)
    n = reg.register("hutjena", "tegra-ubuntu", actor="sehan")
    assert Registry.trust(n) == "pending"
    out = enroll.redeem(d, enroll.make_code(d, "hutjena", "tegra-ubuntu", issued_by="sehan"), "tegra-ubuntu",
                        MASTER, _issue)
    assert out["node_id"] == n["node_id"]
    n = reg.get(n["node_id"])
    assert n["state"] == "active" and Registry.trust(n) == "trusted"
    assert abs(n["token_expires_at"] - (n["enrolled_at"] + enroll.TOKEN_TTL_S)) < 1
    # Suspended: no code, and a code issued before the suspension is refused.
    code = enroll.make_code(d, "hutjena", "tegra-ubuntu")
    reg.suspend(n["node_id"], actor="sehan", reason="stolen from the library")
    with pytest.raises(ValueError, match="suspended"):
        enroll.make_code(d, "hutjena", "tegra-ubuntu")
    with pytest.raises(enroll.EnrollError, match="not registered, or is suspended"):
        enroll.redeem(d, code, "tegra-ubuntu", MASTER, _issue)
    assert Registry.trust(reg.get(n["node_id"])) == "revoked"
    reg.reactivate(n["node_id"], actor="sehan", reason="recovered")
    enroll.redeem(d, enroll.make_code(d, "hutjena", "tegra-ubuntu"), "tegra-ubuntu", MASTER, _issue)
    assert Registry.trust(reg.get(n["node_id"])) == "trusted"


def test_trust_states_follow_tokens_and_revocation(tmp_path):
    d = str(tmp_path)
    n = _onboard(d, "hutjena", "tegra-ubuntu")
    now = time.time()
    assert Registry.trust(n, now) == "trusted"
    assert Registry.trust(n, now + enroll.TOKEN_TTL_S - 86400) == "expiring"
    assert Registry.trust(n, now + enroll.TOKEN_TTL_S + 1) == "expired"
    assert Registry.trust(n, now, revoked_before=now + 1) == "revoked"       # edge.cli node-revoke
    reg = Registry.at(d)
    reg.on_revoked("hutjena", "tegra-ubuntu", actor="sehan", at=now + 1)
    assert Registry.trust(reg.get(n["node_id"]), now + 2) == "revoked"
    reg.decommission(n["node_id"], actor="sehan", reason="retired")
    assert Registry.trust(reg.get(n["node_id"])) == "decommissioned"


# ---- A2 and A3: the national status view ---------------------------------------------------------

def test_status_joins_registry_with_health_and_flags_what_needs_attention(tmp_path):
    d = str(tmp_path)
    reg = Registry.at(d)
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    _onboard(d, "hutjena", "tegra-ubuntu", reg)                    # reporting, fine
    _onboard(d, "pomnsoe", "tegra-ubuntu", reg)                    # enrolled, never reported
    _onboard(d, "sogeri", "tegra-ubuntu", reg)                     # reports an old release
    revoked = _onboard(d, "school-d", "tegra-ubuntu", reg)          # revoked, still reporting
    reg.register("school-e", "tegra-ubuntu", actor="sehan")           # planned
    reg.set_cohort_target("pilot", "447b837", actor="sehan")
    _health(ib, "hutjena", "tegra-ubuntu", 1)
    _health(ib, "sogeri", "tegra-ubuntu", 1, release="1a2b3c4")
    _health(ib, "school-d", "tegra-ubuntu", 1)
    _health(ib, "rogue", "raspberrypi", 1)                          # not in the registry
    revs = {revoked["subject"]: time.time() + 5}
    rows = {(r["school_id"], r["hostname"]): r for r in reg.status(ib.fleet(), revocations=revs)}
    assert rows[("hutjena", "tegra-ubuntu")]["status"] == "ok"
    assert rows[("hutjena", "tegra-ubuntu")]["code"] == "447b837" and rows[("hutjena", "tegra-ubuntu")]["package"] == 7
    assert rows[("pomnsoe", "tegra-ubuntu")]["status"] == "never_seen"
    assert rows[("sogeri", "tegra-ubuntu")]["status"] == "drift" and "drift" in rows[("sogeri", "tegra-ubuntu")]["flags"]
    k = rows[("school-d", "tegra-ubuntu")]
    assert k["status"] == "untrusted" and k["trust"] == "revoked" and "untrusted" in k["flags"]
    u = rows[("rogue", "raspberrypi")]
    assert u["status"] == "unregistered" and u["trust"] == "unknown" and u["node_id"] is None
    assert rows[("school-e", "tegra-ubuntu")]["status"] == "planned"
    # Stale and offline come from the age of the last report.
    later = {(r["school_id"], r["hostname"]): r for r in reg.status(ib.fleet(now=time.time() + 3 * 3600),
                                                                      now=time.time() + 3 * 3600)}
    assert later[("hutjena", "tegra-ubuntu")]["status"] == "stale"
    much_later = time.time() + 2 * 86400
    gone = {(r["school_id"], r["hostname"]): r for r in reg.status(ib.fleet(now=much_later), now=much_later)}
    assert gone[("hutjena", "tegra-ubuntu")]["status"] == "offline"
    # The worst come first, and the summary counts them.
    order = [r["status"] for r in reg.status(ib.fleet(), revocations=revs)]
    assert order[:2] == ["untrusted", "unregistered"] and order[-1] == "planned"
    s = summary(list(rows.values()))
    assert s["nodes"] == 6 and s["schools"] == 6 and s["needs_attention"] == 4
    # A school admin's view is one school.
    assert {r["school_id"] for r in reg.status(ib.fleet("sogeri"), "sogeri")} == {"sogeri"}


def test_status_never_exposes_learner_data(tmp_path):
    d = str(tmp_path)
    reg = Registry.at(d)
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    _onboard(d, "hutjena", "tegra-ubuntu", reg)
    # A node (or an attacker with its token) tries to smuggle learner content into its health record.
    _health(ib, "hutjena", "tegra-ubuntu", 1, chat_log=SECRET, users=["pupil@school.pg"],
            link={"up": True, "note": "ok"})
    rows = reg.status(ib.fleet())
    assert all(set(r) <= STATUS_KEYS for r in rows)
    blob = json.dumps(rows)
    assert "@" not in blob and "7123" not in blob and "osmosis" not in blob


def test_a_replaced_nodes_history_does_not_steal_the_new_nodes_health(tmp_path):
    d = str(tmp_path)
    reg = Registry.at(d)
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    old = _onboard(d, "hutjena", "tegra-ubuntu", reg)
    reg.decommission(old["node_id"], actor="sehan", reason="replaced")
    new = _onboard(d, "hutjena", "tegra-ubuntu", reg)
    _health(ib, "hutjena", "tegra-ubuntu", 1)
    rows = reg.status(ib.fleet())
    assert [(r["node_id"], r["status"]) for r in rows] == [(new["node_id"], "ok")]


def test_a_decommissioned_node_that_still_reports_is_flagged(tmp_path):
    d = str(tmp_path)
    reg = Registry.at(d)
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    n = _onboard(d, "hutjena", "tegra-ubuntu", reg)
    reg.decommission(n["node_id"], actor="sehan", reason="retired")
    _health(ib, "hutjena", "tegra-ubuntu", 1)
    (r,) = reg.status(ib.fleet())
    assert r["node_id"] == n["node_id"] and r["status"] == "untrusted" and "decommissioned_but_reporting" in r["flags"]


# ---- A4: auditable onboarding and offboarding ----------------------------------------------------

def test_lifecycle_is_an_unbroken_audit_chain(tmp_path):
    d = str(tmp_path)
    reg = Registry.at(d)
    n = _onboard(d, "hutjena", "tegra-ubuntu", reg)
    reg.update(n["node_id"], actor="manuja", cohort="canary", reason="first to get release 2")
    reg.set_cohort_target("canary", "447b837", actor="sehan")
    reg.on_revoked("hutjena", "tegra-ubuntu", actor="sehan", at=time.time())
    reg.decommission(n["node_id"], actor="sehan", reason="retired at end of pilot")
    ev = list(reversed(reg.events(node_id=n["node_id"])))
    assert [e["event"] for e in ev] == ["registered", "enrol_code_issued", "enrolled", "updated", "revoked",
                                        "decommissioned"]
    assert [e["actor"] for e in ev] == ["sehan", "sehan", "sehan", "manuja", "sehan", "sehan"]
    assert ev[3]["detail"]["cohort"] == {"from": "pilot", "to": "canary"}
    assert ev[-1]["detail"]["reason"] == "retired at end of pilot"
    v = reg.verify()
    assert v["ok"] and v["events"] == 7
    # Editing or deleting a past event breaks the chain, and verify says where.
    db = sqlite3.connect(tmp_path / "registry.sqlite")
    db.execute("UPDATE events SET actor='nobody' WHERE seq=4")
    db.commit()
    assert reg.verify() == {"ok": False, "events": 3, "broken_at": 4}
    db.execute("UPDATE events SET actor='manuja' WHERE seq=4")
    db.execute("DELETE FROM events WHERE seq=2")
    db.commit()
    assert reg.verify()["ok"] is False


def test_adopting_a_node_enrolled_before_the_registry(tmp_path):
    reg = Registry.at(str(tmp_path))
    at = time.time() - 10 * 86400
    n = reg.adopt("hutjena", "tegra-ubuntu", actor="sehan", enrolled_at=at, token_expires_at=at + enroll.TOKEN_TTL_S)
    assert n["state"] == "active" and Registry.trust(n) == "trusted"
    assert reg.events(node_id=n["node_id"])[0]["event"] == "adopted"


# ---- over HTTP -----------------------------------------------------------------------------------

def test_registry_api_is_admin_only_and_school_scoped(tmp_path, monkeypatch):
    d = str(tmp_path / "core")
    monkeypatch.setattr(config, "EDGE_PACKAGE_DIR", d)
    reg = Registry.at(d)
    _onboard(d, "hutjena", "tegra-ubuntu", reg)
    _onboard(d, "sogeri", "tegra-ubuntu", reg)
    _health(Inbox(f"{d}/inbox.sqlite"), "hutjena", "tegra-ubuntu", 1)
    asgi = httpx.ASGITransport(app=km.app)

    async def get(path, roles, school=None):
        tok = tokens.issue_token("user:a", roles, "user", 300, extra={"school_id": school} if school else None)
        async with httpx.AsyncClient(transport=asgi, base_url="http://core") as c:
            return await c.get(path, headers={"Authorization": f"Bearer {tok}"})
    r = asyncio.run(get("/v1/edge/registry", ["platform_admin"]))
    assert r.status_code == 200
    b = r.json()
    assert b["summary"]["nodes"] == 2 and {n["status"] for n in b["nodes"]} == {"ok", "never_seen"}
    r = asyncio.run(get("/v1/edge/registry", ["school_admin"], "sogeri"))
    assert [n["school_id"] for n in r.json()["nodes"]] == ["sogeri"]
    assert asyncio.run(get("/v1/edge/registry", ["teacher"], "sogeri")).status_code == 403
    assert asyncio.run(get("/v1/edge/registry", ["student"])).status_code == 403
    ev = asyncio.run(get("/v1/edge/registry/events", ["platform_admin"])).json()
    assert ev["chain"]["ok"] and len(ev["events"]) == 6
    hut = reg.live("hutjena", "tegra-ubuntu")["node_id"]
    assert asyncio.run(get(f"/v1/edge/registry/events?node_id={hut}", ["school_admin"], "sogeri")).status_code == 404
    mine = asyncio.run(get("/v1/edge/registry/events", ["school_admin"], "sogeri")).json()["events"]
    assert {e["school_id"] for e in mine} == {"sogeri"}


def test_a_node_on_an_older_school_level_token_is_matched_by_its_host_name(tmp_path):
    """Hutjena, 1 Jan 2027: its health records arrive under the token subject edge:hutjena (issued before
    per-node tokens), so the registry showed it twice: 'unregistered' and 'never_seen'."""
    d = str(tmp_path)
    reg = Registry.at(d)
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    n = reg.adopt("hutjena", "tegra-ubuntu", actor="sehan")
    payload = {"schema": "nexa.node-health/1", "school": "hutjena", "node": "tegra-ubuntu",
               "services": {"nexa": "active"}, "versions": {"code": {"release": "447b837"}}}
    ib.receive("hutjena:edge:hutjena", "hutjena", "e1", [{"stream": "health", "seq": 1, "id": "h-1",
                                                          "kind": "node_health", "payload": payload}])
    (r,) = reg.status(ib.fleet())
    assert r["node_id"] == n["node_id"] and r["health"] == "ok" and r["code"] == "447b837"
    assert "legacy_token" in r["flags"] and r["status"] == "ok"
