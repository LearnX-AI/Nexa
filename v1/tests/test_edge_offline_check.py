"""NEXA-M5-002: the offline capability check records every capability and fails when one fails."""
import json

import httpx

from v1.tools import edge_offline_check as chk


def _handler(broken=()):
    def handle(req: httpx.Request):
        u = str(req.url)
        if "github.com" in u:
            raise httpx.ConnectError("offline", request=req)
        if u.endswith("/v1/knowledge/answer"):
            q = json.loads(req.content)["question"]
            if "Romeo" in q:
                return httpx.Response(200, json={"status": "general", "answer": "Shakespeare.", "citations": []})
            return httpx.Response(200, json={"status": "grounded", "answer": "Denaturation, annealing, extension "
                                             "and more words for a teacher answer.", "citations": [{"used": True}]})
        if u.endswith(":8103/health"):
            return httpx.Response(200, json={"edge": {"package_version": 1}, "embed_fingerprint": "fp"})
        if u.endswith("/upload"):
            return httpx.Response(200, json={"message": "ok"})
        if "/api/chat-history/" in u:
            return httpx.Response(200, json={"messages": [{}] * 6})
        if u.endswith("/chat"):
            m = json.loads(req.content)["message"]
            if "chat" in broken:
                return httpx.Response(500, text="boom")
            replies = {"Create a lesson plan.": "Which topic should the lesson cover?", "Acids and bases": "Which grade "
                       "is it for?", "Grade 11": "Which subject is it for?", "Chemistry": "How long is the lesson?",
                       "40 minutes": "Lesson plan " + "x" * 400}
            if m in replies:
                return httpx.Response(200, json={"response": replies[m]})
            if "field trip" in m:
                return httpx.Response(200, json={"response": "Thursday 19 March."})
            if "2x^2" in m:
                return httpx.Response(200, json={"response": "x = 3 and x = 1/2"})
            if "just ask" in m:
                return httpx.Response(200, json={"response": "You asked about the field trip document."})
            if "Search the web" in m or "https://" in m:
                return httpx.Response(200, json={"response": "I can't do that right now: this server has no internet."})
            if "Draw" in m:
                return httpx.Response(200, json={"response": "Image generation isn't available on this server."})
            return httpx.Response(200, json={"response": "A reply long enough for the check. " * 8})
        return httpx.Response(404)
    return handle


def _run(monkeypatch, tmp_path, broken=()):
    chk.RESULTS.clear()
    monkeypatch.setattr(chk, "issue_token", lambda *a, **k: "t")
    real = httpx.Client
    monkeypatch.setattr(chk.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(_handler(broken))))
    monkeypatch.setattr(chk.time, "time", lambda: 0.0)   # instant fake node: the cached answer is "fast"
    return chk.main(["--out", str(tmp_path)])


def test_all_capabilities_pass_and_are_reported(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path) == 0
    ids = [r["id"] for r in chk.RESULTS]
    assert ids == ["E1", "E2", "E3", "E4", "E5", "V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "V10"]
    md = next(tmp_path.glob("nexa-offline-*.md")).read_text()
    assert "Internet during the run: unreachable" in md and md.count("| pass |") == 15


def test_a_failing_service_fails_the_run(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path, broken=("chat",)) == 1
    assert not all(r["ok"] for r in chk.RESULTS if r["service"] == "v0")
