"""NEXA-M5-003: the on-node snapshot records ranked IDs and provenance, and compares runs."""
import json

import httpx

from v1.tools import edge_knowledge_snapshot as snap

REAL_CLIENT = httpx.Client


def _client(order):
    def handle(req):
        if req.url.path == "/health":
            return httpx.Response(200, json={"active_index": "edge_x_v1", "embed_fingerprint": "fp",
                                             "edge": {"package_version": 1}})
        ids = order(json.loads(req.content)["query"])
        return httpx.Response(200, json={"results": [{"chunk_id": i, "provenance": {
            "source_id": "s", "version_id": "s@1", "title": "T"}} for i in ids]})
    return lambda **kw: REAL_CLIENT(transport=httpx.MockTransport(handle), **{k: v for k, v in kw.items() if k != "url"})


def test_snapshot_and_compare(monkeypatch, tmp_path):
    monkeypatch.setattr(snap, "issue_token", lambda *a, **k: "t")
    monkeypatch.setattr(snap.httpx, "Client", _client(lambda q: [f"{q[:5]}-1", f"{q[:5]}-2"]))
    a, b, c = (str(tmp_path / f"{n}.json") for n in "abc")
    assert snap.main(["--out", a]) == 0 and snap.main(["--out", b]) == 0
    assert snap.main(["--compare", a, b]) == 0
    monkeypatch.setattr(snap.httpx, "Client", _client(lambda q: [f"{q[:5]}-2", f"{q[:5]}-1"]))
    snap.main(["--out", c])
    assert snap.main(["--compare", a, c]) == 1            # a changed ranking is caught
