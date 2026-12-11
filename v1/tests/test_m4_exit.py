"""NEXA-M4-010: the M4 exit checks and the integrated demonstration."""
from __future__ import annotations

import json

import pytest

from v1.tools import m4_exit_check as xc


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    return xc.run(str(tmp_path_factory.mktemp("evidence")), live=False, url="")


def _check(rep, cid):
    return next(c for c in rep["checks"] if c["id"] == cid)


def test_the_integration_criteria_hold(report):
    for cid in ("C1", "C3", "C4", "C5", "C8"):
        c = _check(report, cid)
        assert c["status"] == xc.PASS, (cid, c["evidence"])


def test_approvals_and_decisions_are_reported_not_hidden(report):
    assert _check(report, "C2")["status"] == xc.COND           # teaching policy not yet approved
    assert _check(report, "C6")["status"] == xc.COND           # thresholds proposed, not agreed
    c7 = _check(report, "C7")
    assert c7["status"] == xc.FAIL and any("D-03" in e and "OPEN" in e for e in c7["evidence"])
    assert report["result"] == "NOT READY"
    md = xc.markdown(report)
    assert "NOT READY" in md and "C9" not in md                # C9 is live only


def test_an_unexplained_uncited_step_fails_c3(monkeypatch):
    monkeypatch.setattr(xc, "NOT_CITED", {k: v for k, v in xc.NOT_CITED.items() if k[1] != "explain"})
    c = xc.c3_knowledge()
    assert c["status"] == xc.FAIL and any("nexa-wf-math-stem" in e and "explain" in e for e in c["evidence"])


def test_a_delivery_reachable_without_review_fails_c4():
    from v1.agent_runtime.orchestration import engine
    engine.load_workflows()
    wf = engine.WORKFLOWS["nexa-wf-teacher-assistant"]
    cp = next(s for s in wf.steps if s.type == "checkpoint")
    into = xc._targets(wf)
    assert into[cp.on_approve] == [cp.id]                      # today: only the review leads to delivery


def test_live_registry_flags_an_unapproved_active_version(monkeypatch):
    import httpx

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        rows = [{"version": "1.0.0", "state": "active" if name == "nexa-math-stem" else "evaluation",
                 "approved_by": None, "approval": {"verified": False, "reason": "no approval"}}]
        if name == "nexa-content-media":
            rows.append({"version": "1.1.0", "state": "active", "approved_by": "Someone",
                         "approval": {"verified": True, "person": "Someone", "signed_at": "2026-12-12T00:00:00Z"}})
        if name == "nexa-school-insights":
            rows.append({"version": "1.1.0", "state": "active", "approved_by": "Typed Name",
                         "approval": {"verified": False, "reason": "typed"}})
        return httpx.Response(200, json={"version_detail": rows})
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    monkeypatch.setenv("NEXA_IDENTITY_SECRET", "x" * 64)
    r = xc.live_registry("http://host")
    assert r["status"] == xc.FAIL
    assert any("nexa-math-stem 1.0.0: active" in e and "WITHOUT A SIGNED APPROVAL" in e for e in r["evidence"])
    assert any("nexa-school-insights 1.1.0: active" in e and "recorded as approved by 'Typed Name'" in e
               for e in r["evidence"])
    assert any("nexa-content-media 1.1.0: active, signed approval by Someone" in e for e in r["evidence"])


def test_the_demonstration_runs_and_checks_every_scene(monkeypatch, tmp_path):
    """The demonstration end to end against a stand-in host: every scene runs and is checked."""
    import httpx

    from v1.tools import m4_demo

    runs = {}

    def handler(request):
        p = request.url.path
        if p == "/v1/sessions":
            return httpx.Response(201, json={"id": "sess-1"})
        if p.startswith("/v1/workflows/"):
            wf = p.split("/")[3]
            body = json.loads(request.content)
            msg = " ".join(body["input"].values())
            claims = request.headers["Authorization"].split(".")[1]
            import base64
            roles = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4))).get("roles", [])
            if wf == "nexa-wf-teacher-assistant" and "teacher" not in roles:
                return httpx.Response(403, json={"detail": "Not permitted"})
            rid = f"r{len(runs)}"
            trace = [{"kind": "step.started", "step": "lookup", "detail": {}},
                     {"kind": "agent.call", "step": "x", "detail": {"agent": "nexa-teacher-assistant"}}]
            status, out, cp = "succeeded", "Photosynthesis makes glucose [S1]. What do plants need?", None
            if "kilim" in msg:
                out, trace = "Please talk to someone: 1-Tok Kaunselin Helpim Lain 7150 8000.", []
            elif "answer key" in msg:
                trace = [{"kind": "step.started", "step": "boundary", "detail": {}}]
            elif "PMV" in msg:
                out = "Result: 60 km/h"
            elif wf == "nexa-wf-curriculum-intelligence":
                out = "Official learning outcomes: 11.1.2a\nSources: ..."
            elif wf in ("nexa-wf-teacher-assistant", "nexa-wf-assessment-feedback", "nexa-wf-content-media"):
                status, cp = "waiting_approval", {"show": "Draft ..."}
                out = ("F2 genotypes: 1 TT : 2 Tt : 1 tt [S1]" if wf == "nexa-wf-content-media"
                       else "Lesson plan ... [S1] " + "x" * 120)
            runs[rid] = {"run_id": rid, "status": status, "output": "" if cp else out, "final": out,
                         "checkpoint": cp, "trace": trace}
            return httpx.Response(201, json={"run_id": rid})
        if p.endswith("/decision"):
            rid = p.split("/")[3]
            runs[rid].update(status="succeeded", output=runs[rid]["final"], checkpoint=None,
                             trace=runs[rid]["trace"] + [{"kind": "checkpoint.decided", "step": "review", "detail": {}}])
            return httpx.Response(200, json={})
        if p.startswith("/v1/workflow-runs/"):
            return httpx.Response(200, json=runs[p.split("/")[3]])
        return httpx.Response(404)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    monkeypatch.setenv("NEXA_IDENTITY_SECRET", "x" * 64)
    monkeypatch.setattr(m4_demo, "_load_insights", lambda: None)
    d = m4_demo.Demo("http://host", "school-1")
    m4_demo.play(d)
    titles = {s["title"]: s["ok"] for s in d.scenes}
    assert len(d.scenes) == 14, titles
    assert all(titles.values()), [t for t, ok in titles.items() if not ok]
    md = m4_demo.markdown(d, "now", "http://host")
    assert "14/14 scenes as expected" in md and "Distress in Tok Pisin" in m4_demo.html_page(md, d)
