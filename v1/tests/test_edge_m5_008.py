"""NEXA-M5-008: node health and version state reach operators without learner content."""

import json
import os
import sqlite3
import time

import pytest

from v1.edge import health, inbox as inbox_mod
from v1.edge.inbox import Inbox
from v1.edge.outbox import Outbox

SECRET_CHAT = "my phone number is 7123 4567 and my email is pupil@school.pg"


@pytest.fixture
def node(tmp_path, monkeypatch):
    home = tmp_path / "edge"
    (home / "packages" / "v2").mkdir(parents=True)
    (home / "packages" / "v2" / "manifest.json").write_text(json.dumps({
        "created_at": "2026-12-14T00:00:00Z", "stats": {"sources": 496, "chunks": 6367},
        "index": {"index_id": "core_v7", "dim": 768}}))
    (home / "packages" / "v2" / "knowledge.sqlite").write_bytes(b"x" * 1000)
    (home / "current").write_text("2")
    (home / "previous").write_text("1")
    (home / "sync-log.jsonl").write_text(json.dumps({"at": "2026-12-26T00:00:00Z", "event": "up_to_date", "version": 2}) + "\n")
    (home / "admin").mkdir()
    (home / "admin" / "node-state.json").write_text(json.dumps(
        {"at": "2026-12-26T00:00:00Z", "security_updates": 0, "reboot_required": False, "audit": {"fail": 0, "warn": 4}}))
    # Learner data that must never be read into a health record.
    v0 = tmp_path / "v0"
    (v0 / "uploads").mkdir(parents=True)
    (v0 / "uploads" / "essay.txt").write_text(SECRET_CHAT)
    (v0 / "user_memory.json").write_text(json.dumps({"pupil@school.pg": {"note": SECRET_CHAT}}))
    (v0 / "main.py").write_text("print('chat')\n")
    (home / "identity").mkdir()
    db = sqlite3.connect(home / "identity" / "identity.sqlite")
    db.execute("CREATE TABLE seen (sub TEXT, email TEXT)")
    db.execute("INSERT INTO seen VALUES ('moodle:26', 'pupil@school.pg')")
    db.commit()
    db.close()
    app = tmp_path / "app"
    app.mkdir()
    (app / "RELEASE.json").write_text(json.dumps({"release": "447b837", "installed_at": "2026-12-26T03:56:00Z"}))
    monkeypatch.setattr(health, "V0_HOME", str(v0))
    monkeypatch.setattr(health, "APP_DIR", str(app))
    monkeypatch.setattr(health, "OLLAMA_URL", "http://127.0.0.1:9")  # unreachable: reported, not fatal
    monkeypatch.setattr(health, "services", lambda names=health.SERVICES: {n: "active" for n in names})
    return str(home), tmp_path


def test_collect_reports_state_and_versions(node):
    home, tmp = node
    ob = Outbox(os.path.join(tmp, "outbox.sqlite"))
    ob.enqueue("reports", "report", {"version": 2})
    h = health.collect(home, "hutjena", outbox_status=lambda: ob.status(0), link={"up": True, "online": True})
    assert set(h) <= health.KEYS and h["schema"] == "nexa.node-health/1" and h["school"] == "hutjena"
    assert h["package"]["current"] == 2 and h["package"]["previous"] == 1 and h["package"]["chunks"] == 6367
    assert h["sync"]["event"] == "up_to_date"
    assert h["outbox"]["pending"] == 1 and h["outbox"]["streams"]["reports"]["pending"] == 1
    assert h["versions"]["code"]["release"] == "447b837" and len(h["versions"]["chat"]) == 12
    assert h["node_state"]["audit"]["fail"] == 0
    assert h["models"]["error"] == "ollama unreachable"
    assert all(s == "active" for s in h["services"].values())
    assert h["disk"]["data"]["free_gb"] > 0


def test_collect_never_contains_learner_content(node):
    home, _ = node
    blob = json.dumps(health.collect(home, "hutjena"))
    assert "@" not in blob and "7123" not in blob and "moodle:26" not in blob and "essay" not in blob


def test_core_inbox_keeps_only_health_keys_and_refuses_emails():
    stored = inbox_mod.validate("node_health", {"schema": "nexa.node-health/1", "school": "hutjena",
                                                "services": {"nexa": "active"}, "chat_log": SECRET_CHAT})
    assert "chat_log" not in stored and stored["services"] == {"nexa": "active"}
    with pytest.raises(inbox_mod.Rejected):
        inbox_mod.validate("node_health", {"schema": "nexa.node-health/1", "node": "x", "link": {"note": "a@b.pg"}})
    with pytest.raises(inbox_mod.Rejected):
        inbox_mod.validate("node_health", {"school": "hutjena"})


def _send(inbox, node, school, seq, payload):
    return inbox.receive(node, school, "e1", [{"stream": "health", "seq": seq, "id": f"{node}-{seq}",
                                              "kind": "node_health", "payload": payload}])


def test_fleet_shows_latest_per_node_with_state_and_problems(tmp_path):
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    base = {"schema": "nexa.node-health/1", "versions": {"code": {"release": "447b837"}, "chat": "abc123def456"},
            "package": {"current": 2}, "disk": {"data": {"free_gb": 40.0}}, "outbox": {"pending": 0, "rejected": 0}}
    _send(ib, "hut-1", "hutjena", 1, {**base, "school": "hutjena", "services": {"nexa": "failed"}})
    _send(ib, "hut-1", "hutjena", 2, {**base, "school": "hutjena", "services": {"nexa": "active"},
                                      "node_state": {"audit": {"fail": 0}, "security_updates": 0}})
    _send(ib, "pom-1", "pomnsoe", 1, {**base, "school": "pomnsoe", "services": {"nexa-edge-knowledge": "inactive"},
                                      "disk": {"data": {"free_gb": 2.0}}, "node_state": {"reboot_required": True}})
    rows = {r["node_id"]: r for r in ib.fleet()}
    assert rows["hut-1"]["state"] == "ok" and rows["hut-1"]["code"] == "447b837" and rows["hut-1"]["problems"] == []
    p = rows["pom-1"]
    assert p["state"] == "attention"
    assert "down: nexa-edge-knowledge" in p["problems"] and "disk 2.0 GB free" in p["problems"]
    assert "reboot required" in p["problems"]
    # Age decides stale and offline.
    later = {r["node_id"]: r for r in ib.fleet(now=time.time() + 3 * 3600)}
    assert later["hut-1"]["state"] == "stale"
    assert {r["node_id"]: r for r in ib.fleet(now=time.time() + 2 * 86400)}["hut-1"]["state"] == "offline"
    # A school admin sees only their school.
    assert [r["node_id"] for r in ib.fleet("hutjena")] == ["hut-1"]


def test_health_goes_through_the_outbox_exactly_once(tmp_path, node):
    home, _ = node
    ob = Outbox(str(tmp_path / "ob.sqlite"))
    ib = Inbox(str(tmp_path / "ib.sqlite"))
    h = health.collect(home, "hutjena")
    ob.enqueue("health", "node_health", h)
    batch = ob.due_batch()
    r1 = ib.receive("hut-1", "hutjena", ob.epoch, batch)
    r2 = ib.receive("hut-1", "hutjena", ob.epoch, batch)  # a resend after a lost acknowledgement
    assert [x["status"] for x in r1["results"]] == ["committed"]
    assert [x["status"] for x in r2["results"]] == ["duplicate"]
    assert len(ib.fleet()) == 1
