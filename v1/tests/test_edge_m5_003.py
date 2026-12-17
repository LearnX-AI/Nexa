"""NEXA-M5-003: storage limit, refusals recorded, stale-content behaviour, deterministic offline retrieval."""
import asyncio
import json
import os
import shutil
from collections import namedtuple

import pytest
from collections import Counter

from v1.edge import sync
from v1.edge import web as edge_web
from v1.knowledge import config

from . import test_edge as te
from .test_edge import KEY, _build, _h, _probe, corpus

school_node = te.school_node     # the school-node fixture of the M2-009 tests


@pytest.fixture
def home(tmp_path):
    return str(tmp_path / "edge")


def _log(path):
    return [json.loads(x) for x in open(os.path.join(path, "sync-log.jsonl"))]


def test_too_little_disk_space_is_refused_and_recorded(tmp_path, home, monkeypatch):
    v1 = _build(tmp_path, corpus(), 1)[0]
    asyncio.run(sync.install_bundle(home, v1.bundle, KEY, "pomnsoe", _probe))
    v2 = _build(tmp_path / "b", corpus(), 2)[0]
    du = namedtuple("du", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: du(10**9, 10**9, 50 * 2**20))   # 50 MB free
    with pytest.raises(sync.SyncError, match="not enough disk space"):
        asyncio.run(sync.install_bundle(home, v2.bundle, KEY, "pomnsoe", _probe))
    ev = _log(home)[-1]
    assert ev["event"] == "refused" and "disk space" in ev["reason"] and ev["serving"] == 1
    assert sync.current_version(home) == 1


def test_every_refused_package_is_recorded_and_changes_nothing(tmp_path, home):
    v1 = _build(tmp_path, corpus(), 1)[0]
    asyncio.run(sync.install_bundle(home, v1.bundle, KEY, "pomnsoe", _probe))
    with pytest.raises(sync.SyncError, match="not newer"):              # reconnecting to the same release
        asyncio.run(sync.install_bundle(home, v1.bundle, KEY, "pomnsoe", _probe))
    bad = tmp_path / "bad.tar"
    data = bytearray(open(v1.bundle, "rb").read())
    data[len(data) // 2] ^= 0xFF
    bad.write_bytes(bytes(data))
    with pytest.raises(sync.SyncError) as e:                            # altered on the way: said so,
        asyncio.run(sync.install_bundle(home, str(bad), KEY, "pomnsoe", _probe))   # even at the same version
    assert "not newer" not in str(e.value)
    refused = [e for e in _log(home) if e["event"] == "refused"]
    assert len(refused) == 2 and all(e["serving"] == 1 for e in refused)
    assert sync.current_version(home) == 1


@pytest.fixture(autouse=True)
def _own_counters(monkeypatch):
    monkeypatch.setattr(edge_web, "COUNTS", {"routes": Counter(), "statuses": Counter()})


def test_a_stale_package_still_answers_and_says_how_old_it_is(school_node, monkeypatch):
    c, _ = school_node
    q = {"question": "During which phase of the cell cycle is DNA copied?"}
    fresh = c.post("/v1/knowledge/answer", headers=_h(["student"]), json=q).json()
    assert fresh["x_nexa"]["package_stale"] is False and not any("last updated" in n for n in fresh["notes"])
    monkeypatch.setattr(config, "EDGE_STALE_DAYS", -1)                  # every package is now "old"
    old = c.post("/v1/knowledge/answer", headers=_h(["student"]), json=q).json()   # from the cache
    assert old["status"] == "grounded" and old["x_nexa"]["package_stale"] is True
    assert any("last updated" in n for n in old["notes"])
    s = c.get("/v1/edge/status", headers=_h(["student"])).json()
    assert s["package"]["stale"] is True and s["package"]["age_days"] >= 0


def test_package_age():
    assert edge_web.package_age(None) is None
    a = edge_web.package_age({"created_at": "2000-01-01T00:00:00+00:00"})
    assert a["stale"] and a["age_days"] > 9000 and "2000-01-01" in edge_web.stale_note(a)


def test_offline_retrieval_is_deterministic(school_node):
    c, _ = school_node
    runs = []
    for _ in range(3):
        runs.append([[x["chunk_id"] for x in c.post("/v1/knowledge/query", headers=_h(["student"]),
                                                     json={"query": q, "top_k": 5}).json()["results"]]
                     for q in ("DNA copied cell cycle", "electromagnets transformers", "school garden")])
    assert runs[0] == runs[1] == runs[2]
    r = c.post("/v1/knowledge/query", headers=_h(["student"]), json={"query": "DNA copied cell cycle",
                                                                      "top_k": 3}).json()["results"]
    assert r and all(x["provenance"].get("source_id") and x["provenance"].get("version_id") for x in r)


def test_a_package_damaged_in_its_compressed_data_is_refused_and_recorded(tmp_path, home):
    v1 = _build(tmp_path, corpus(), 1)[0]
    asyncio.run(sync.install_bundle(home, v1.bundle, KEY, "pomnsoe", _probe))
    data = bytearray(open(v1.bundle, "rb").read())
    for i in range(20, len(data) - 20, max(1, len(data) // 40)):      # many positions: header, data, trailer
        bad = tmp_path / f"bad-{i}.tar.gz"
        d = bytearray(data)
        d[i] ^= 0xFF
        bad.write_bytes(bytes(d))
        with pytest.raises(sync.SyncError):
            asyncio.run(sync.install_bundle(home, str(bad), KEY, "pomnsoe", _probe))
    assert sync.current_version(home) == 1
    assert all(e["serving"] == 1 for e in _log(home) if e["event"] == "refused")
