"""NEXA-M5-006: the data-flow registry covers every flow in the code, and the
retention tool enforces what it says.

The registry (docs/architecture/NEXA-M5-006-data-flows.json) is the reviewed
matrix. These tests fail when code adds a flow the matrix does not list: a new
outbox stream or inbox kind, a new edge/core endpoint, or a new outside call
in the v0 chat. Register it (with purpose, sensitivity, retention, basis,
owner and sync behaviour) and get it reviewed before merging.
"""

import datetime as dt
import json
import os
import re
import sqlite3
from pathlib import Path

import pytest

from v1.edge import inbox as inbox_mod
from v1.tools import v0_retention as ret

ROOT = Path(__file__).resolve().parents[2]
REG = json.loads((ROOT / "docs/architecture/NEXA-M5-006-data-flows.json").read_text())
FLOWS = REG["flows"]
REQUIRED = ["id", "name", "direction", "category", "data", "purpose", "sensitivity", "treatment",
            "retention_edge", "retention_central", "basis", "owner", "sync_behaviour", "status"]
DIRECTIONS = {"edge→central", "central→edge", "edge→external", "central→external", "local (edge)", "local (central)"}
CATEGORIES = {"learner", "teacher", "usage", "transcript", "assessment", "analytics", "operational",
              "identity", "content"}


def test_every_flow_is_complete():
    ids = [f["id"] for f in FLOWS]
    assert len(ids) == len(set(ids))
    for f in FLOWS:
        for k in REQUIRED:
            assert f.get(k) not in (None, "", []), f"{f.get('id')}: {k} missing"
        assert f["treatment"] in REG["treatments"], f["id"]
        assert f["sensitivity"] in REG["sensitivity"], f["id"]
        assert f["direction"] in DIRECTIONS, f["id"]
        assert f["category"] in CATEGORIES, f["id"]
        assert f["status"] in {"enforced", "configured", "needs-decision"}, f["id"]


def test_both_directions_and_all_required_categories_are_covered():
    dirs = {f["direction"] for f in FLOWS}
    assert {"edge→central", "central→edge"} <= dirs
    cats = {f["category"] for f in FLOWS}
    # the task's categories: learner, teacher (identity/content), usage,
    # transcript, assessment, analytics, operational
    assert {"learner", "usage", "transcript", "assessment", "analytics", "operational"} <= cats
    assert any("teacher" in f["owner"].lower() or "teacher" in " ".join(f["data"]).lower()
               or f["category"] == "content" for f in FLOWS)


def test_sensitive_learner_data_never_syncs_freely():
    for f in FLOWS:
        if f["direction"] in ("edge→central", "edge→external", "central→external") and f["sensitivity"] == "personal-minor":
            assert f["treatment"] in {"pseudonymise", "minimise", "aggregate", "prohibited", "prohibited-by-default"}, f["id"]
        if f["category"] in {"transcript", "assessment"} and f["direction"] == "local (edge)":
            assert f["treatment"] in {"local-only", "prohibited"}, f["id"]


def _inbox_kinds() -> set:
    src = Path(inbox_mod.__file__).read_text()
    return set(re.findall(r'kind == "([a-z_]+)"', src))


def test_every_inbox_kind_is_registered():
    kinds = _inbox_kinds()
    assert kinds == {"report", "sync_event", "identity_event", "revocation", "probe", "node_health", "admin_result", "node_profile"}
    registered = {f.get("inbox_kind") for f in FLOWS}
    assert kinds <= registered, kinds - registered


def test_every_outbox_stream_is_registered():
    streams = set()
    for p in (ROOT / "v1/edge").glob("*.py"):
        src = p.read_text()
        streams |= set(re.findall(r'\.enqueue\("([a-z_]+)",\s*"[a-z_]+"', src))
        # IdentityState.enqueue(kind, ...) is wired to the "identity" stream in web.py
        streams |= set(re.findall(r'enqueue\("([a-z_]+)", kind', src))
    assert {"sync", "reports", "identity", "probe", "health", "admin", "profile"} <= streams
    registered = {f.get("outbox_stream") for f in FLOWS}
    assert streams <= registered, streams - registered


def test_no_transcript_leaves_the_school():
    """No outbox kind or inbox field may carry message text or a user's name."""
    for kind in _inbox_kinds():
        stored = inbox_mod.validate(kind, {
            "event": "provisional_grant" if kind == "identity_event" else "x", "subject": "moodle:1",
            "not_before": 1, "user_prompt": "secret question", "nexa_response": "a", "user_name": "N",
            "question": "q", "text": "t", "status": "ok",
            "schema": "nexa.node-profile/1" if kind == "node_profile" else "nexa.node-health/1"}) if kind != "probe" else None
        if stored is not None:
            for k in ("user_prompt", "nexa_response", "user_name", "question", "text"):
                assert k not in stored, (kind, k)
    with pytest.raises(inbox_mod.Rejected):
        inbox_mod.validate("transcript", {"user_prompt": "x"})


def test_every_edge_endpoint_is_registered_or_local():
    src = (ROOT / "v1/edge/web.py").read_text()
    routes = set(re.findall(r'@app\.(?:get|post|put|delete)\("(/v1/edge/[^"]+)"', src))
    registered = " ".join(" ".join(f.get("endpoints", [])) for f in FLOWS)
    local_admin = {"/v1/edge/status", "/v1/edge/sync", "/v1/edge/identity", "/v1/edge/identity/revoke",
                   "/v1/edge/outbox", "/v1/edge/outbox/flush"}
    missing = {r for r in routes if r not in registered and r not in local_admin
               and not r.startswith(("/v1/edge/status", "/v1/edge/outbox"))}
    assert not missing, f"edge endpoints not in the data-flow registry: {sorted(missing)}"


def _enclosing_def(lines, i):
    for j in range(i, -1, -1):
        m = re.match(r"\s*(?:async\s+)?def\s+(\w+)", lines[j])
        if m:
            return m.group(1)
    return ""


def test_every_outside_call_in_v0_is_registered():
    lines = (ROOT / "main.py").read_text().splitlines()
    markers = [m for f in FLOWS for m in f.get("v0_markers", [])]
    pat = re.compile(r"requests\.(get|post|put)\(|_rq\.(get|post)\(|DDGS\(|ChatOpenAI\(|urlopen\(|httpx\.")
    unregistered = []
    for i, line in enumerate(lines):
        if not pat.search(line) or line.lstrip().startswith("#"):
            continue
        if "127.0.0.1" in line or "localhost" in line:
            continue
        fn = _enclosing_def(lines, i)
        if not any(m in line or m.rstrip("(") == fn for m in markers):
            unregistered.append(f"main.py:{i + 1} in {fn}()")
    assert not unregistered, f"outside calls not in the data-flow registry: {unregistered}"


def test_school_defaults_keep_learner_data_local():
    from v1.knowledge import config
    assert config.EDGE_ANSWER_ROUTE == "local" or os.environ.get("NEXA_EDGE_ANSWER_ROUTE")
    src = (ROOT / "main.py").read_text()
    assert re.search(r"ChatOpenAI\([^)]*\) if _openai_key else None", src), \
        "the v0 chat must only use OpenAI when a key is configured (flow X1)"
    assert "OPENAI_API_KEY" not in (ROOT / "v1/edge/deploy/install.sh").read_text()
    chk = (ROOT / "v1/edge/deploy/data_boundary_check.sh").read_text()
    for needle in ("OPENAI_API_KEY", "NEXA_IMAGES", "NEXA_EDGE_ANSWER_ROUTE", "NEXA_IDENTITY_MODE", "v0_retention.py"):
        assert needle in chk


# ---- the retention tool -------------------------------------------------------------------


@pytest.fixture
def v0(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE nexa_chat_logs (log_id INTEGER PRIMARY KEY, session_id TEXT, user_name TEXT, "
                 "user_email TEXT, user_prompt TEXT, nexa_response TEXT, timestamp_utc TEXT)")
    conn.execute("CREATE TABLE nexa_shared_chats (id INTEGER PRIMARY KEY, share_token TEXT, session_id TEXT, "
                 "created_by_email TEXT, created_at_utc TEXT, expires_at_utc TEXT, is_active INT)")
    now = dt.datetime(2026, 12, 18, 12, 0, 0)
    old, recent = now - dt.timedelta(days=400), now - dt.timedelta(days=10)
    rows = [("s-old", "a@x.pg", old), ("s-old", "a@x.pg", old + dt.timedelta(minutes=1)),
            ("s-mixed", "b@x.pg", old), ("s-mixed", "b@x.pg", recent),  # continued recently: kept whole
            ("s-new", "a@x.pg", recent)]
    for sid, em, ts in rows:
        conn.execute("INSERT INTO nexa_chat_logs (session_id, user_name, user_email, user_prompt, nexa_response, "
                     "timestamp_utc) VALUES (?,?,?,?,?,?)", (sid, "N", em, "q", "a", ts.strftime("%Y-%m-%d %H:%M:%S")))
    conn.execute("INSERT INTO nexa_shared_chats (share_token, session_id, created_by_email) VALUES ('t1','s-old','a@x.pg')")
    conn.execute("INSERT INTO nexa_shared_chats (share_token, session_id, created_by_email) VALUES ('t2','s-mixed','b@x.pg')")
    conn.commit()
    home = tmp_path / "v0"
    (home / "uploads").mkdir(parents=True)
    oldf, newf = home / "uploads/old.pdf", home / "uploads/new.pdf"
    oldf.write_text("x")
    newf.write_text("y")
    os.utime(oldf, (now.timestamp() - 40 * 86400,) * 2)
    os.utime(newf, (now.timestamp() - 86400,) * 2)
    (home / "user_memory.json").write_text(json.dumps({"a@x.pg": {"DOE": "Dept"}, "b@x.pg": {"X": "Y"}}))
    return ret.Db(conn, "?"), str(home), now


def test_purge_dry_run_changes_nothing(v0):
    db, home, now = v0
    out = ret.purge(db, home, now, apply=False)
    assert out == {"sessions": 1, "uploads": 1, "applied": False}
    assert db.q("SELECT COUNT(*) FROM nexa_chat_logs")[0][0] == 5


def test_purge_deletes_whole_expired_conversations_uploads_and_their_share_links(v0):
    db, home, now = v0
    out = ret.purge(db, home, now, apply=True)
    assert out["messages_deleted"] == 2 and out["share_links_deleted"] == 1
    assert {r[0] for r in db.q("SELECT DISTINCT session_id FROM nexa_chat_logs")} == {"s-mixed", "s-new"}
    assert [r[0] for r in db.q("SELECT share_token FROM nexa_shared_chats")] == ["t2"]
    assert sorted(os.listdir(os.path.join(home, "uploads"))) == ["new.pdf"]


def test_erase_user_removes_their_chats_shares_and_memory_and_prints_no_email(v0, capsys):
    db, home, _ = v0
    out = ret.erase_user(db, home, "A@x.pg", apply=True)
    assert out["messages"] == 3 and out["sessions"] == 2 and out["memory_entries"] == 1
    assert "a@x.pg" not in json.dumps(out).lower() and out["user"].startswith("user#")
    assert db.q("SELECT COUNT(*) FROM nexa_chat_logs WHERE user_email='a@x.pg'")[0][0] == 0
    assert db.q("SELECT COUNT(*) FROM nexa_chat_logs")[0][0] == 2
    assert [r[0] for r in db.q("SELECT share_token FROM nexa_shared_chats")] == ["t2"]
    assert json.loads(Path(home, "user_memory.json").read_text()) == {"b@x.pg": {"X": "Y"}}
    assert "restart" in out["next"]


def test_report_holds_counts_only(v0):
    db, home, now = v0
    out = ret.report(db, home, now)
    assert out["messages"] == 5 and out["users"] == 2 and out["sessions_past_retention"] == 1
    blob = json.dumps(out)
    assert "@" not in blob and "q" != blob


def test_doc_matrix_is_generated_from_the_registry():
    from v1.tools import data_flow_matrix as m
    doc = m.DOC.read_text()
    assert m.render() in doc, "run: python v1/tools/data_flow_matrix.py --write"
    for f in FLOWS:
        assert f"| {f['id']} |" in doc


def test_deploy_scripts_have_no_sigpipe_exits_under_pipefail():
    """install.sh stopped silently on Hutjena (21 Dec 2026): `ip route | awk '{...; exit}'` under
    `set -o pipefail` fails with SIGPIPE when awk stops reading early."""
    for p in (ROOT / "v1/edge/deploy").glob("*.sh"):
        src = p.read_text()
        if "pipefail" not in src:
            continue
        for n, line in enumerate(src.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            assert not re.search(r"\|\s*awk\b[^|]*\bexit\b", line), f"{p.name}:{n}"
            assert not re.search(r"\|\s*grep\s+-q\b", line), f"{p.name}:{n}"
