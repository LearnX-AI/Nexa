"""NEXA-M5-004: store-and-forward between a school server and core NEXA.

Acceptance: sync survives repeated disconnect/reconnect cycles without duplicate or lost
committed records, and gives auditable status for pending and failed items.
"""
import asyncio
import os
import random

import httpx
import pytest

from v1.edge import sync
from v1.edge.inbox import Inbox
from v1.edge.outbox import Outbox, OutboxError, TokenBucket, backoff_s
from v1.identity import tokens
from v1.knowledge import config
from v1.knowledge import main as km


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def _ob(tmp_path, clock, **kw):
    return Outbox(str(tmp_path / "edge" / "outbox.sqlite"), clock=clock, rng=random.Random(7), **kw)


def _direct(inbox, node="hutjena:edge"):
    async def post(body):
        return 200, inbox.receive(node, "hutjena", body["epoch"], body["items"])
    return post


# ------------------------------------------------------------------ outbox basics

def test_records_are_durable_ordered_and_enqueued_once(tmp_path):
    clock = Clock()
    ob = _ob(tmp_path, clock)
    a = ob.enqueue("sync", "sync_event", {"event": "installed", "version": 1}, record_id="evt-1")
    assert ob.enqueue("sync", "sync_event", {"event": "installed", "version": 1}, record_id="evt-1") == a  # retried producer
    ob.enqueue("sync", "sync_event", {"event": "offline"})
    ob.enqueue("reports", "report", {"version": 1})
    again = _ob(tmp_path, clock)                                   # "restart": same file, same epoch, same records
    assert again.epoch == ob.epoch
    batch = again.due_batch()
    assert [(b["stream"], b["seq"]) for b in batch] == [("reports", 1), ("sync", 1), ("sync", 2)]
    with pytest.raises(OutboxError, match="limit"):
        ob.enqueue("reports", "report", {"x": "y" * 100_000})


def test_a_waiting_record_holds_back_the_rest_of_its_stream_only(tmp_path):
    clock = Clock()
    inbox = Inbox(str(tmp_path / "core" / "inbox.sqlite"))
    ob = _ob(tmp_path, clock)
    for i in range(3):
        ob.enqueue("sync", "sync_event", {"event": f"e{i}"})
    ob.enqueue("reports", "report", {"version": 1})

    async def down(body):
        raise httpx.ConnectError("no route")
    r = asyncio.run(ob.send_once(down))
    assert r.failed == 4 and "ConnectError" in r.error
    assert ob.due_batch() == []                                   # all waiting for their backoff
    st = ob.status()
    assert st["retrying"] == 4 and st["retrying_records"][0]["last_error"].startswith("ConnectError")
    assert ob.reconnected() == 4                                   # the link is back: due now
    asyncio.run(ob.drain(_direct(inbox)))
    assert [r["seq"] for r in inbox.records("hutjena:edge", ob.epoch, "sync")] == [1, 2, 3]
    assert ob.status()["pending"] == 0


def test_backoff_grows_with_jitter_and_is_capped():
    rng = random.Random(1)
    waits = [backoff_s(a, 5, 900, rng) for a in range(1, 12)]
    assert 2.5 <= waits[0] <= 5 and 40 <= waits[4] <= 80 and all(w <= 900 for w in waits)
    assert waits[-1] >= 450                                        # capped, not unbounded


def test_bandwidth_is_throttled():
    t = [0.0]

    async def sleep(s):
        t[0] += s
    b = TokenBucket(1024, burst=1024, clock=lambda: t[0], sleep=sleep)

    async def go():
        for _ in range(10):
            await b.consume(1024)
    asyncio.run(go())
    assert 8.5 <= t[0] <= 9.5                                      # 10 KB at 1 KB/s, first KB from the burst
    assert asyncio.run(TokenBucket(0).consume(10**9)) is None      # 0 = unlimited


# ------------------------------------------------------------------ core inbox

def test_inbox_commits_once_in_order_and_explains_everything_else(tmp_path):
    inbox = Inbox(str(tmp_path / "inbox.sqlite"))
    node, ep = "hutjena:edge", "e1"
    it = lambda i, s, kind="sync_event", p=None: {"id": i, "stream": "sync", "seq": s, "kind": kind,  # noqa: E731
                                                  "payload": p or {"event": i}}
    r = inbox.receive(node, "hutjena", ep, [it("a", 1), it("c", 3)])
    assert [x["status"] for x in r["results"]] == ["committed", "out_of_order"] and r["committed"] == {"sync": 1}
    r = inbox.receive(node, "hutjena", ep, [it("a", 1), it("b", 2), it("c", 3)])
    assert [x["status"] for x in r["results"]] == ["duplicate", "committed", "committed"]
    r = inbox.receive(node, "hutjena", ep, [it("x", 2)])          # a used sequence number under another id
    assert r["results"][0]["status"] == "rejected" and "already committed" in r["results"][0]["detail"]
    r = inbox.receive(node, "hutjena", ep, [it("d", 4, kind="learner_chat", p={"text": "my essay"})])
    assert r["results"][0]["status"] == "rejected" and r["committed"] == {"sync": 4}   # the stream moves on
    assert inbox.records(node, ep, "sync")[-1]["payload"] == {}  # the reason is kept, the content is not
    r = inbox.receive(node, "hutjena", ep, [it("d", 4, kind="learner_chat")])
    assert r["results"][0]["status"] == "rejected"                 # resent: same answer, not applied
    r = inbox.receive(node, "hutjena", "e2", [it("z", 1)])         # a rebuilt school server: a new epoch
    assert r["results"][0]["status"] == "committed"
    rep = inbox.receive(node, "hutjena", ep, [{"id": "r1", "stream": "reports", "seq": 1, "kind": "report",
                                               "payload": {"version": 1, "user": "s1", "questions": ["q"]}}])
    assert rep["results"][0]["status"] == "committed"
    assert inbox.records(node, ep, "reports")[0]["payload"] == {"version": 1}   # counts only


# ------------------------------------------------------------------ the acceptance test

class Chaos:
    """A link to core that, call by call, is down, drops the request, drops the acknowledgement
    after the core committed, or is cut part-way through a batch (the core commits only some)."""

    def __init__(self, inbox, rng):
        self.inbox, self.rng, self.down = inbox, rng, False
        self.calls = {"down": 0, "drop_request": 0, "drop_ack": 0, "partial": 0, "ok": 0}

    async def __call__(self, body):
        if self.down:
            self.calls["down"] += 1
            raise httpx.ConnectError("link down")
        roll = self.rng.random()
        if roll < 0.15:
            self.calls["drop_request"] += 1
            raise httpx.ConnectTimeout("lost on the way")
        if roll < 0.30:
            self.inbox.receive("hutjena:edge", "hutjena", body["epoch"], body["items"])
            self.calls["drop_ack"] += 1
            raise httpx.ReadTimeout("acknowledgement lost")
        if roll < 0.45 and len(body["items"]) > 1:
            k = self.rng.randrange(1, len(body["items"]))
            self.inbox.receive("hutjena:edge", "hutjena", body["epoch"], body["items"][:k])
            self.calls["partial"] += 1
            raise httpx.RemoteProtocolError("connection reset mid-batch")
        self.calls["ok"] += 1
        return 200, self.inbox.receive("hutjena:edge", "hutjena", body["epoch"], body["items"])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_repeated_disconnects_lose_nothing_and_duplicate_nothing(tmp_path, seed):
    rng = random.Random(seed)
    clock = Clock()
    inbox = Inbox(str(tmp_path / "core" / "inbox.sqlite"))
    link = Chaos(inbox, rng)
    path = tmp_path / "edge"
    made: dict[str, list[tuple[str, dict]]] = {"sync": [], "reports": [], "probe": []}
    bad = set()
    ob = _ob(tmp_path, clock, batch_items=7)
    reconnects = 0
    for step in range(400):
        clock.t += rng.uniform(1, 40)
        if step % 25 == 0:
            was = link.down
            link.down = rng.random() < 0.5                         # a disconnect or reconnect
            if was and not link.down:
                reconnects += 1
                ob.reconnected()
        for _ in range(rng.randrange(0, 4)):                       # the school keeps producing, online or not
            s = rng.choice(list(made))
            kind = {"sync": "sync_event", "reports": "report", "probe": "probe"}[s]
            payload = {"sync": {"event": f"e{step}"}, "reports": {"version": step}, "probe": {"n": step}}[s]
            if rng.random() < 0.03:
                kind = "not_a_kind"                                # some records the core will refuse
            rid = ob.enqueue(s, kind, payload)
            made[s].append((rid, payload))
            if kind == "not_a_kind":
                bad.add(rid)
        if rng.random() < 0.1:
            ob = Outbox(str(path / "outbox.sqlite"), clock=clock, rng=rng, batch_items=7)   # a restart
        asyncio.run(ob.drain(link, max_batches=5))
    link.down = False                                              # finally a stable link
    for _ in range(50):
        clock.t += 1000
        ob.reconnected()
        asyncio.run(ob.drain(link))
        if ob.status()["pending"] == 0:
            break

    assert reconnects >= 2 and link.calls["drop_ack"] and link.calls["partial"] and link.calls["drop_request"]
    st = ob.status()
    assert st["pending"] == 0 and st["dead"] == len(bad)
    assert {d["id"] for d in ob.status(list_limit=1000)["dead_records"]} == bad
    for s, recs in made.items():
        got = inbox.records("hutjena:edge", ob.epoch, s)
        assert [g["seq"] for g in got] == list(range(1, len(recs) + 1)), s          # no gap: nothing lost
        assert [g["id"] for g in got] == [rid for rid, _ in recs], s                 # in order, each once
        for g, (rid, payload) in zip(got, recs):
            assert g["status"] == ("rejected" if rid in bad else "committed")
            if rid not in bad:
                assert g["payload"] == payload
    v = inbox.verify(ob.epoch)
    assert set(v) == set(made) and all(x["exactly_once_in_order"] for x in v.values())
    assert sum(x["rejected"] for x in v.values()) == len(bad)


# ------------------------------------------------------------------ resumable package download

def test_an_interrupted_download_resumes_where_it_stopped(tmp_path):
    data = os.urandom(300_000)
    seen = []

    def handler(req: httpx.Request):
        rng = req.headers.get("range")
        seen.append((rng, req.headers.get("if-range")))
        if len(seen) == 1:                                        # first attempt: cut off after 100 KB
            async def cut():
                yield data[:100_000]
                raise httpx.ReadError("link dropped")
            return httpx.Response(200, headers={"etag": '"v7"'}, content=cut())
        start = int(rng.split("=")[1].rstrip("-"))
        return httpx.Response(206, headers={"etag": '"v7"', "content-range": f"bytes {start}-{len(data) - 1}/{len(data)}"},
                              content=data[start:])
    home = str(tmp_path / "home")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await sync._download(c, "http://core/b", {}, {}, home, "hutjena-v2-from-1")
    with pytest.raises(sync.SyncError, match="resumes"):
        asyncio.run(go())
    part = asyncio.run(go())
    with open(part, "rb") as fh:
        assert fh.read() == data
    assert seen[1] == ("bytes=100000-", '"v7"')                    # only the rest travelled, if the file is unchanged
    ev = [h["event"] for h in sync.history(home)]
    assert "download_interrupted" in ev and "download_resumed" in ev


def test_a_changed_file_is_fetched_whole_not_spliced(tmp_path):
    new = os.urandom(50_000)
    home = str(tmp_path / "home")
    d = os.path.join(home, "downloads")
    os.makedirs(d)
    part = os.path.join(d, "x.tar.gz.part")
    with open(part, "wb") as fh:
        fh.write(b"old bytes")
    with open(part + ".etag", "w") as fh:
        fh.write('"old"')

    def handler(req):                                              # If-Range does not match: the whole new file
        return httpx.Response(200, headers={"etag": '"new"'}, content=new)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await sync._download(c, "http://core/b", {}, {}, home, "x")
    with open(asyncio.run(go()), "rb") as fh:
        assert fh.read() == new


# ------------------------------------------------------------------ over HTTP, end to end

def test_school_outbox_to_core_inbox_over_http(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "EDGE_PACKAGE_DIR", str(tmp_path / "core"))
    monkeypatch.setattr(config, "EDGE_HOME", str(tmp_path / "edge"))
    monkeypatch.setattr(config, "EDGE_CORE_URL", "http://core")
    tok = tokens.issue_token("edge:hutjena", ["edge_node"], "service", 600, extra={"school_id": "hutjena"})
    monkeypatch.setattr(config, "EDGE_CORE_TOKEN", tok)
    from v1.edge import web
    asgi = httpx.ASGITransport(app=km.app)
    up = [False]

    async def post(body):
        if not up[0]:
            raise httpx.ConnectError("offline")
        async with httpx.AsyncClient(transport=asgi, base_url="http://core") as c:
            r = await c.post("/v1/edge/inbox", json=body, headers={"Authorization": f"Bearer {tok}"})
        return r.status_code, r.json()
    sync._log(config.EDGE_HOME, {"event": "installed", "version": 2, "kind": "full"})  # goes to the outbox too
    web.enqueue_report()
    web.Link.up = None
    assert asyncio.run(web.outbox_cycle(post)) == {"link": "down"}
    assert web.edge_outbox_store().status()["pending"] == 2
    up[0] = True
    r = asyncio.run(web.outbox_cycle(post))
    assert r["link"] == "up" and r["acked"] == 3            # + the reconnection's identity record (NEXA-M5-005)
    st = web.core_inbox().status("hutjena")
    assert {s["stream"]: s["committed"] for s in st["streams"]} == {"sync": 1, "reports": 1, "identity": 1}
    admin = tokens.issue_token("user:a", ["platform_admin"], "user", 300)
    async def status():
        async with httpx.AsyncClient(transport=asgi, base_url="http://core") as c:
            return (await c.get("/v1/edge/inbox/status", headers={"Authorization": f"Bearer {admin}"})).json()
    assert asyncio.run(status())["streams"]
    async def other_school():
        async with httpx.AsyncClient(transport=asgi, base_url="http://core") as c:
            return await c.post("/v1/edge/inbox", json={"epoch": "e", "items": []},
                                headers={"Authorization": f"Bearer {admin}"})
    assert asyncio.run(other_school()).status_code == 403          # only a school server posts to the inbox
