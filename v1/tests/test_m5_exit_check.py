"""NEXA-M5-010: the M5 exit check reads the repository and, on core, the node registry."""

import json

from v1.edge import enroll
from v1.edge.inbox import Inbox
from v1.edge.registry import Registry
from v1.tools import m5_exit_check as m


def test_every_criterion_has_its_documents_evidence_and_tests():
    r = m.run(False, "")
    assert set(r["checks"]) == {"X1", "X2", "X3", "X4", "X5", "X6", "X7"}
    for k, c in r["checks"].items():
        assert c["result"] in ("pass", "condition"), (k, c)
        if k != "X7":
            assert not c["missing_docs"] and not c["missing_evidence"] and not c["missing_tests"], (k, c)
            assert "hutjena" in c["field_sites"]
    assert r["technically_ready"] is True
    # One school of seven is not the pilot profile: M5 cannot be complete on that.
    assert r["checks"]["X7"]["result"] == "condition" and r["complete"] is False


def test_live_counts_only_trusted_healthy_pilot_schools(tmp_path):
    d = str(tmp_path)
    reg = Registry.at(d)
    ib = Inbox(f"{d}/inbox.sqlite")
    issue = lambda sub, roles, typ, ttl, extra: json.dumps({"sub": sub})  # noqa: E731
    for school in ("hutjena", "sogeri", "pomnsoe"):
        reg.register(school, "tegra-ubuntu", actor="t")
        enroll.redeem(d, enroll.make_code(d, school, "tegra-ubuntu"), "tegra-ubuntu", bytes(32), issue)
    for school in ("hutjena", "sogeri"):
        key = f"{school}:edge:{school}:tegra-ubuntu"
        ib.receive(key, school, "e", [{"stream": "health", "seq": 1, "id": f"{key}-1", "kind": "node_health",
                                       "payload": {"schema": "nexa.node-health/1", "school": school,
                                                   "services": {"nexa": "active"}}}])
    reg.suspend(reg.live("sogeri", "tegra-ubuntu")["node_id"], actor="t", reason="test")
    live = m.live_pilot(d)
    assert live["schools_registered"] == ["hutjena", "pomnsoe", "sogeri"]
    assert live["schools_healthy_on_m5"] == ["hutjena"]          # pomnsoe never seen, sogeri suspended
    r = m.run(True, d)
    assert r["checks"]["X7"]["schools_demonstrated"] == 1 and "pilot fleet" in m.markdown(r).lower()


def test_live_without_the_core_environment_says_so(monkeypatch, capsys):
    monkeypatch.delenv("NEXA_EDGE_PACKAGE_DIR", raising=False)
    assert m.main(["--live"]) == 2
    assert "NEXA_EDGE_PACKAGE_DIR" in capsys.readouterr().out
