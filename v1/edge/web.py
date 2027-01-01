"""HTTP side of NEXA-M2-009, for both roles of the knowledge service.

Core NEXA (NEXA_EDGE_PACKAGE_DIR set): serves each school's packages to its
school server, and accepts answer requests a school server forwards on behalf
of a student or teacher.

    GET  /v1/edge/packages/{school}/latest            latest manifest
    GET  /v1/edge/packages/{school}/{version}/bundle  ?from=N: delta if one
                                                       exists from N, else full
    POST /v1/edge/reports                              sync and usage counts (legacy, unqueued)
    POST /v1/edge/inbox                                a school server's outbox batch (NEXA-M5-004)
    GET  /v1/edge/inbox/status                         per school and stream: committed, rejected

School server (NEXA_EDGE_MODE=true):
- read-only: requests that would change content are refused (409); content
  changes are made on core NEXA and arrive in packages;
- /v1/knowledge/lms/* is passed through to core NEXA unchanged (the school's
  Moodle may point at its school server); when the core is unreachable the
  school server answers 503 and the Moodle plugin keeps the event in its
  outbox and retries (NEXA-M2-007);
- answers: retrieval is always local. Generation goes to core NEXA when
  NEXA_EDGE_ANSWER_ROUTE=core_first and the core answers in time, else to the
  local model; repeated questions are answered from a cache keyed by package
  version, role and question;
    GET  /v1/edge/status   package, sync history, routing, cache, outbox
    POST /v1/edge/sync     pull now (admin)
    GET  /v1/edge/outbox   pending, retrying and rejected records (admin)
    POST /v1/edge/outbox/retry   requeue rejected records (admin)

Data minimisation: a forwarded answer request carries the question, the
asker's role and the school, never the learner's identity; reports carry
counts only.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import time
from typing import Any, Optional

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from ..identity.principal import Principal
from ..knowledge import config

ACT_AS_HEADER = "X-NEXA-Act-As-Role"
DELEGABLE = ("student", "teacher")
READ_PATHS = ("/v1/knowledge/query", "/v1/knowledge/answer", "/v1/edge/sync", "/v1/edge/outbox", "/v1/edge/identity")
ADMIN_ROLES = {"admin", "platform_admin", "school_admin"}


# ---------------------------------------------------------------- core side

def _school_allowed(principal: Principal, school: str) -> bool:
    if "edge_node" in principal.roles:
        return principal.school_id == school
    return bool({"admin", "platform_admin"} & set(principal.roles))


def _latest_dir(school: str) -> Optional[str]:
    root = os.path.join(config.EDGE_PACKAGE_DIR, school)
    try:
        versions = sorted(int(n[1:]) for n in os.listdir(root) if n.startswith("v") and n[1:].isdigit())
    except OSError:
        return None
    for v in reversed(versions):
        d = os.path.join(root, f"v{v}", "full")
        if os.path.exists(os.path.join(d, "manifest.json")):
            return d
    return None


def effective_principal(principal: Principal, request: Request) -> Principal:
    """A school server answering on behalf of one of its users: the request is
    authorised as that role at that school, never more."""
    if "edge_node" not in principal.roles:
        if config.EDGE_MODE and config.EDGE_SCHOOL_ID and principal.school_id != config.EDGE_SCHOOL_ID and \
                not ({"admin", "platform_admin"} & set(principal.roles)):
            # A school server serves one school: its users are that school's.
            return Principal(subject=principal.subject, roles=principal.roles, token_type=principal.token_type,
                             school_id=config.EDGE_SCHOOL_ID, attrs=principal.attrs)
        return principal
    role = request.headers.get(ACT_AS_HEADER, "student")
    if role not in DELEGABLE:
        raise HTTPException(status_code=403, detail=f"a school server may act only as {', '.join(DELEGABLE)}")
    return Principal(subject=f"edge:{principal.school_id}:{role}", roles=(role,), token_type="user",
                     school_id=principal.school_id, attrs={"via_edge": principal.subject})


def install_core(app, require_principal) -> None:
    from fastapi import Depends

    @app.get("/v1/edge/packages/{school}/latest")
    async def edge_latest(school: str, principal: Principal = Depends(require_principal)):
        if not _school_allowed(principal, school):
            raise HTTPException(status_code=403, detail="Not permitted")
        d = _latest_dir(school)
        if not d:
            raise HTTPException(status_code=404, detail=f"no package built for school {school}")
        with open(os.path.join(d, "manifest.json")) as fh:
            m = json.load(fh)
        return {k: m[k] for k in ("school_id", "version", "created_at", "index", "stats", "policy_key")}

    @app.get("/v1/edge/packages/{school}/{version}/bundle")
    async def edge_bundle(school: str, version: int, request: Request,
                          principal: Principal = Depends(require_principal)):
        if not _school_allowed(principal, school):
            raise HTTPException(status_code=403, detail="Not permitted")
        vd = os.path.join(config.EDGE_PACKAGE_DIR, school, f"v{version}")
        frm = request.query_params.get("from")
        names = [f"nexa-edge-{school}-v{version}-delta-from-v{frm}.tar.gz"] if frm else []
        names.append(f"nexa-edge-{school}-v{version}-full.tar.gz")
        for n in names:
            p = os.path.join(vd, n)
            if os.path.exists(p):
                return FileResponse(p, media_type="application/gzip", filename=n)
        raise HTTPException(status_code=404, detail="no such package")

    @app.post("/v1/edge/reports")
    async def edge_report(request: Request, principal: Principal = Depends(require_principal)):
        if "edge_node" not in principal.roles:
            raise HTTPException(status_code=403, detail="Not permitted")
        body = await request.json()
        allowed = {"version", "answers", "routes", "cache_hits", "statuses", "sync", "period"}
        rec = {k: v for k, v in body.items() if k in allowed}   # counts only: nothing else is kept
        rec.update(school_id=principal.school_id, received_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        os.makedirs(config.EDGE_PACKAGE_DIR, exist_ok=True)
        with open(os.path.join(config.EDGE_PACKAGE_DIR, "reports.jsonl"), "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        return {"stored": True}

    @app.post("/v1/edge/inbox")
    async def edge_inbox(request: Request, principal: Principal = Depends(require_principal)):
        if "edge_node" not in principal.roles:
            raise HTTPException(status_code=403, detail="Not permitted")
        try:
            body = await request.json()
            node = f"{principal.school_id or '-'}:{principal.subject}"
            return core_inbox().receive(node, principal.school_id, str(body.get("epoch") or ""), body.get("items") or [])
        except (ValueError, AttributeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/v1/edge/identity/{school}/revocations")
    async def edge_identity_revocations(school: str, principal: Principal = Depends(require_principal)):
        if "edge_node" not in principal.roles or principal.school_id != school:
            raise HTTPException(status_code=403, detail="Not permitted")
        return {"school_id": school, "revocations": core_revocations(school)}

    @app.post("/v1/edge/enroll")
    async def edge_enroll(request: Request):
        """A (re)built school node exchanges a one-time enrolment code for its credentials (NEXA-M5-009).
        No bearer token: the code is the proof. Reached through the node's SSH tunnel."""
        from ..identity.tokens import issue_token
        from .enroll import EnrollError, redeem
        master = os.environ.get("NEXA_EDGE_MASTER_KEY", "")
        if not config.EDGE_PACKAGE_DIR or len(master) != 64:
            raise HTTPException(status_code=503, detail="this core cannot enrol school nodes")
        try:
            body = await request.json()
            return redeem(config.EDGE_PACKAGE_DIR, str(body.get("code") or ""), str(body.get("node") or ""),
                          bytes.fromhex(master), issue_token)
        except EnrollError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except (ValueError, AttributeError):
            raise HTTPException(status_code=400, detail="code and node are required")

    @app.get("/v1/edge/admin/{school}/commands")
    async def edge_admin_commands(school: str, principal: Principal = Depends(require_principal)):
        """Signed operator commands waiting for a school's nodes (NEXA-M5-008). Each node checks the
        signature itself; this endpoint only hands them out."""
        if "edge_node" not in principal.roles or principal.school_id != school:
            raise HTTPException(status_code=403, detail="Not permitted")
        return {"school_id": school, "commands": core_admin_commands(school)}

    @app.get("/v1/edge/releases/{release}/{part}")
    async def edge_release(release: str, part: str, principal: Principal = Depends(require_principal)):
        """A signed code release (NEXA-M5-008): part 'manifest' (signed) or 'bundle' (tar)."""
        if "edge_node" not in principal.roles or not release.isalnum() or part not in ("manifest", "bundle"):
            raise HTTPException(status_code=403 if "edge_node" not in principal.roles else 404, detail="Not found")
        d = os.path.join(config.EDGE_PACKAGE_DIR, "releases")
        p = os.path.join(d, f"{release}.json" if part == "manifest" else f"{release}.tar")
        if not os.path.exists(p):
            raise HTTPException(status_code=404, detail="no such release")
        return FileResponse(p, media_type="application/json" if part == "manifest" else "application/x-tar")

    @app.get("/v1/edge/fleet")
    async def edge_fleet(school: Optional[str] = None, details: bool = False,
                         principal: Principal = Depends(require_principal)):
        """Each school node's latest health and versions (NEXA-M5-008). No learner content is ever in it."""
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        if "platform_admin" not in principal.roles and "admin" not in principal.roles:
            school = principal.school_id
        rows = core_inbox().fleet(school)
        if not details:
            for r in rows:
                r.pop("health", None)
        return {"nodes": rows}

    @app.get("/v1/edge/registry")
    async def edge_registry(school: Optional[str] = None, principal: Principal = Depends(require_principal)):
        """The national node registry joined with each node's health (NEXA-M6-001). Identity, profile,
        rollout, trust, versions and health states only: no learner data."""
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        if "platform_admin" not in principal.roles and "admin" not in principal.roles:
            school = principal.school_id
        from .enroll import revocations
        from .registry import Registry, summary
        health = core_inbox().fleet(school)          # 503 first when this core serves no school nodes
        rows = Registry.at(config.EDGE_PACKAGE_DIR).status(health, school,
                                                           revocations=revocations(config.EDGE_PACKAGE_DIR))
        return {"summary": summary(rows), "nodes": rows}

    @app.get("/v1/edge/registry/events")
    async def edge_registry_events(node_id: Optional[str] = None, school: Optional[str] = None, limit: int = 200,
                                   principal: Principal = Depends(require_principal)):
        """The registry's audit log: onboarding, changes and offboarding (NEXA-M6-001)."""
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        from .registry import Registry
        core_inbox()                                  # 503 when this core serves no school nodes
        reg = Registry.at(config.EDGE_PACKAGE_DIR)
        if "platform_admin" not in principal.roles and "admin" not in principal.roles:
            school = principal.school_id
            if node_id and (reg.get(node_id) or {}).get("school_id") != school:
                raise HTTPException(status_code=404, detail="Not found")
        return {"events": reg.events(node_id=node_id, school_id=school, limit=min(max(limit, 1), 1000)),
                "chain": reg.verify()}

    @app.get("/v1/edge/inbox/status")
    async def edge_inbox_status(school: Optional[str] = None, principal: Principal = Depends(require_principal)):
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        if "platform_admin" not in principal.roles and "admin" not in principal.roles:
            school = principal.school_id
        return core_inbox().status(school)


def core_revocations(school: str) -> list[dict]:
    """What core tells a school's nodes on reconnection: revocations made at core for that
    school (EDGE_PACKAGE_DIR/identity/<school>-revocations.json) plus those the school's own
    nodes reported (so a rebuilt node gets them back)."""
    out: list[dict] = []
    p = os.path.join(config.EDGE_PACKAGE_DIR, "identity", f"{school}-revocations.json")
    if os.path.exists(p):
        with open(p) as fh:
            out += json.load(fh).get("revocations", [])
    out += core_inbox().revocations_for(school)
    return out


def core_admin_commands(school: str) -> list[dict]:
    """Signed commands at core for a school that have not expired (EDGE_PACKAGE_DIR/admin/<school>/*.json)."""
    from .admin import parse_iso
    d = os.path.join(config.EDGE_PACKAGE_DIR, "admin", school)
    out = []
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not n.endswith(".json"):
            continue
        try:
            env = json.load(open(os.path.join(d, n)))
            if parse_iso(env["command"]["expires_at"]) > time.time():
                out.append(env)
        except (OSError, ValueError, KeyError):
            continue
    return out


def core_inbox():
    """Core NEXA's inbox, beside the school packages it serves (NEXA_EDGE_PACKAGE_DIR)."""
    from .inbox import Inbox
    if not config.EDGE_PACKAGE_DIR:
        raise HTTPException(status_code=503, detail="this core does not serve school servers (NEXA_EDGE_PACKAGE_DIR unset)")
    return Inbox(os.path.join(config.EDGE_PACKAGE_DIR, "inbox.sqlite"))


# ---------------------------------------------------------------- school side

class AnswerCache:
    def __init__(self, size: int, ttl_s: int):
        self.size, self.ttl = size, ttl_s
        self._d: "collections.OrderedDict[str, tuple[float, dict]]" = collections.OrderedDict()
        self.hits = self.misses = 0

    @staticmethod
    def key(version: Optional[int], principal: Principal, question: str, general: Optional[bool],
            scope: str = "") -> str:
        """scope: the request's filters, course context and audience (JSON), so
        a Grade 11 answer is never served to a Grade 12 course."""
        q = " ".join(re.findall(r"[a-z0-9]+", question.lower()))
        role = "teacher" if {"teacher", "school_admin"} & set(principal.roles) else (
            "admin" if {"admin", "platform_admin"} & set(principal.roles) else "student")
        return hashlib.sha256(f"{version}|{role}|{principal.school_id}|{general}|{scope}|{q}".encode()).hexdigest()

    def get(self, k: str) -> Optional[dict]:
        hit = self._d.get(k)
        if hit and time.time() - hit[0] < self.ttl:
            self._d.move_to_end(k)
            self.hits += 1
            return hit[1]
        self.misses += 1
        return None

    def put(self, k: str, body: dict) -> None:
        if body.get("status") in ("generation_unavailable", "clarification_needed"):
            return
        self._d[k] = (time.time(), body)
        self._d.move_to_end(k)
        while len(self._d) > self.size:
            self._d.popitem(last=False)


CACHE = AnswerCache(config.EDGE_ANSWER_CACHE_SIZE, config.EDGE_ANSWER_CACHE_TTL_S)
IN_FLIGHT: dict[str, Any] = {}   # cache key -> future of the answer being written
COUNTS: dict[str, collections.Counter] = {"routes": collections.Counter(), "statuses": collections.Counter()}


def package_age(manifest: Optional[dict]) -> Optional[dict]:
    """How old the school's copy is (NEXA-M5-003). None without a package."""
    import datetime as _dt
    built = (manifest or {}).get("created_at")
    if not built:
        return None
    try:
        when = _dt.datetime.fromisoformat(built.replace("Z", "+00:00"))
    except ValueError:
        return None
    days = (_dt.datetime.now(_dt.timezone.utc) - when).days
    return {"built": built[:10], "age_days": days, "stale": days > config.EDGE_STALE_DAYS}


def stale_note(age: Optional[dict]) -> Optional[str]:
    if not age or not age["stale"]:
        return None
    return (f"This school's copy of the curriculum was last updated on {age['built']} ({age['age_days']} days ago). "
            "Newer material may exist: check with your teacher.")


async def forward_answer(body: dict[str, Any], principal: Principal, trace_id: str) -> Optional[dict]:
    """Ask core NEXA to write the answer (its larger model). None when the core
    is unreachable, slow or refuses: the caller answers locally."""
    if config.EDGE_ANSWER_ROUTE != "core_first" or not (config.EDGE_CORE_URL and config.EDGE_CORE_TOKEN):
        return None
    import httpx
    role = "teacher" if {"teacher", "school_admin"} & set(principal.roles) else "student"
    try:
        async with httpx.AsyncClient(timeout=config.EDGE_CORE_TIMEOUT_S) as c:
            r = await c.post(config.EDGE_CORE_URL.rstrip("/") + "/v1/knowledge/answer", json=body,
                             headers={"Authorization": f"Bearer {config.EDGE_CORE_TOKEN}", ACT_AS_HEADER: role,
                                      "X-NEXA-Trace-Id": trace_id})
        if r.status_code == 200:
            return r.json()
    except httpx.HTTPError:
        pass
    return None


def install_edge(app, store_of) -> None:
    """School-server behaviour. Installed always, active only while
    config.EDGE_MODE is true (checked per request)."""
    from fastapi import Depends

    from ..knowledge.auth import require_principal
    from ..identity.rbac import can

    @app.middleware("http")
    async def _school_node(request: Request, call_next):
        path = request.url.path
        if not config.EDGE_MODE:
            if path.startswith(("/v1/edge/status", "/v1/edge/sync", "/v1/edge/outbox", "/v1/edge/identity")) and \
                    not path.endswith("/revocations"):
                return JSONResponse(status_code=404, content={"detail": "not a school node"})
            return await call_next(request)
        if path.startswith("/v1/knowledge/lms/"):
            return await _proxy_lms(request)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith("/v1/") and \
                not path.startswith(READ_PATHS):
            return JSONResponse(status_code=409, content={
                "detail": "read-only school node: content and indexes are changed on core NEXA and arrive "
                          "in this school's knowledge package"})
        return await call_next(request)

    @app.on_event("startup")
    async def _edge_sync_loop():
        import asyncio
        if config.EDGE_MODE and config.EDGE_CORE_URL and config.EDGE_CORE_TOKEN and config.EDGE_SYNC_INTERVAL_S > 0:
            asyncio.get_running_loop().create_task(_sync_forever())

    @app.get("/v1/edge/health")
    async def edge_health(principal: Principal = Depends(require_principal)):
        """This node's health now, as it is reported to core (NEXA-M5-008)."""
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        import asyncio
        return await asyncio.to_thread(node_health)

    @app.get("/v1/edge/status")
    async def edge_status(principal: Principal = Depends(require_principal)):
        if not can(principal, "knowledge.query"):
            raise HTTPException(status_code=403, detail="Not permitted")
        from .sync import history
        st = store_of()
        m = (st.manifest() if hasattr(st, "manifest") else None) or {}
        return {"school_id": config.EDGE_SCHOOL_ID, "package": {**{k: m.get(k) for k in
                                                                   ("version", "created_at", "stats", "index")},
                                                                **(package_age(m) or {})},
                "answer_route": config.EDGE_ANSWER_ROUTE, "core_url": config.EDGE_CORE_URL or None,
                "cache": {"entries": len(CACHE._d), "hits": CACHE.hits, "misses": CACHE.misses},
                "generation": _gen_stats(),
                "routes": dict(COUNTS["routes"]), "statuses": dict(COUNTS["statuses"]),
                "sync": history(config.EDGE_HOME, 10),
                "outbox": _outbox_summary()}

    @app.get("/v1/edge/outbox")
    async def edge_outbox(principal: Principal = Depends(require_principal)):
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        return edge_outbox_store().status()

    @app.post("/v1/edge/outbox/retry")
    async def edge_outbox_retry(request: Request, principal: Principal = Depends(require_principal)):
        require_privileged(principal)
        try:
            ids = (await request.json()).get("ids")
        except ValueError:
            ids = None
        new = edge_outbox_store().requeue_dead(ids if isinstance(ids, list) and ids else None)
        return {"requeued": len(new), "ids": new}

    @app.get("/v1/edge/identity")
    async def edge_identity(principal: Principal = Depends(require_principal)):
        if not (ADMIN_ROLES & set(principal.roles)):
            raise HTTPException(status_code=403, detail="Not permitted")
        return {"online": core_online(), **identity_state().status()}

    @app.post("/v1/edge/identity/revoke")
    async def edge_identity_revoke(request: Request, principal: Principal = Depends(require_principal)):
        require_privileged(principal)
        body = await request.json()
        try:
            rec = identity_state().revoke(subject=str(body.get("subject") or ""), email=str(body.get("email") or ""),
                                          reason=str(body.get("reason") or "revoked by school admin"),
                                          until=body.get("until"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return rec

    @app.post("/v1/edge/sync")
    async def edge_sync(principal: Principal = Depends(require_principal)):
        require_privileged(principal)
        from .sync import SyncError, pull
        try:
            got = await pull(config.EDGE_HOME, config.EDGE_CORE_URL, config.EDGE_CORE_TOKEN, sync_key(),
                             config.EDGE_SCHOOL_ID, probe=embed_probe, reembed=reembed_fn())
        except (SyncError, RuntimeError) as exc:     # RuntimeError: the node is not configured to sync
            return {"installed": None, "detail": str(exc)}
        return {"installed": got.__dict__ if got else None, "detail": "installed" if got else "up to date"}


async def _proxy_lms(request: Request) -> Response:
    import httpx
    if not config.EDGE_CORE_URL:
        return JSONResponse(status_code=503, content={"detail": "core NEXA not configured on this school node"})
    url = config.EDGE_CORE_URL.rstrip("/") + request.url.path
    headers = {k: v for k, v in request.headers.items() if k.lower() in ("authorization", "content-type",
                                                                          "x-nexa-trace-id")}
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.request(request.method, url, params=dict(request.query_params), headers=headers,
                                content=await request.body())
    except httpx.HTTPError as exc:
        return JSONResponse(status_code=503, headers={"Retry-After": "300"}, content={
            "detail": f"core NEXA not reachable from this school ({type(exc).__name__}); keep the event and retry"})
    return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))


def sync_key() -> bytes:
    k = config.EDGE_SYNC_KEY
    if not k:
        raise RuntimeError("NEXA_EDGE_SYNC_KEY is not set")
    return bytes.fromhex(k) if re.fullmatch(r"[0-9a-fA-F]{64}", k) else k.encode()


def reembed_fn():
    """The school server's document embedder, or None when re-embedding is off."""
    if not config.EDGE_REEMBED:
        return None
    from ..knowledge.embeddings import Embedder
    emb = Embedder(config.EMBED_MODEL)

    async def embed(texts: list[str]) -> list[list[float]]:
        vecs, _ = await emb.embed_documents(texts)
        return vecs
    return embed


async def embed_probe(texts: list[str]) -> list[list[float]]:
    """Embed the package's probe texts with the local model, raw (the texts
    already carry their prefix)."""
    from ..knowledge import embeddings
    vecs, _ = await embeddings._gateway(texts, config.EMBED_MODEL, None)
    return vecs


BUCKET = None


def bucket():
    global BUCKET
    if BUCKET is None:
        from .outbox import TokenBucket
        rate = config.EDGE_SYNC_MAX_KBPS * 1024
        BUCKET = TokenBucket(rate, burst=max(rate, 4096) if rate else None)   # about one second of traffic
    return BUCKET


def edge_outbox_store():
    from .outbox import Outbox
    return Outbox(os.path.join(config.EDGE_HOME, "outbox.sqlite"), batch_items=config.EDGE_OUTBOX_BATCH,
                  batch_bytes=config.EDGE_OUTBOX_BATCH_KB * 1024, item_max_bytes=config.EDGE_OUTBOX_ITEM_MAX_KB * 1024,
                  retry_base_s=config.EDGE_RETRY_BASE_S, retry_max_s=config.EDGE_RETRY_MAX_S)


def _outbox_summary() -> Optional[dict]:
    if not config.EDGE_OUTBOX:
        return None
    try:
        st = edge_outbox_store().status(list_limit=3)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:200]}
    return {k: st[k] for k in ("pending", "retrying", "dead", "oldest_pending_age_s", "next_attempt",
                               "last_acknowledged")}


class Link:
    """Whether the last contact with core NEXA worked; a change to 'up' releases the backlog."""
    up: Optional[bool] = None
    last_ok: float = 0.0


def core_online() -> bool:
    """The node counts as online when its last contact with core succeeded, recently
    (NEXA-M5-005: privileged roles and operations need this)."""
    from .identity import ONLINE_WINDOW_S
    return bool(Link.up) and (time.time() - Link.last_ok) < ONLINE_WINDOW_S


def identity_state():
    from .identity import IdentityState

    def enqueue(kind: str, payload: dict) -> None:
        if config.EDGE_OUTBOX:
            edge_outbox_store().enqueue("identity", kind, payload)
    return IdentityState(config.EDGE_HOME, enqueue=enqueue)


def require_privileged(principal: Principal) -> None:
    """Privileged node operations (NEXA-M5-005): an admin role confirmed while online, and a
    live link to core. Node tokens minted by the operator count as confirmed."""
    from .identity import Refused, privileged_check
    try:
        privileged_check(principal.roles, core_online() or not config.EDGE_MODE,
                         not principal.attrs.get("offline", False))
    except Refused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc


async def fetch_core_revocations(transport_get=None) -> Optional[list[dict]]:
    import httpx
    url = config.EDGE_CORE_URL.rstrip("/") + f"/v1/edge/identity/{config.EDGE_SCHOOL_ID}/revocations"
    try:
        if transport_get:
            status, body = await transport_get(url)
        else:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.get(url, headers={"Authorization": f"Bearer {config.EDGE_CORE_TOKEN}"})
            status, body = r.status_code, (r.json() if r.status_code == 200 else None)
    except Exception:  # noqa: BLE001
        return None
    return body.get("revocations", []) if status == 200 and isinstance(body, dict) else None


async def outbox_cycle(transport=None, revocations_get=None) -> Optional[dict]:
    """One store-and-forward cycle: if the link was down, probe it (an empty batch) and, when it
    answers, make every waiting record due; then send everything due, in order, throttled."""
    from .outbox import http_transport
    if not (config.EDGE_OUTBOX and config.EDGE_CORE_URL and config.EDGE_CORE_TOKEN):
        return None
    ob = edge_outbox_store()
    tr = transport or http_transport(config.EDGE_CORE_URL, config.EDGE_CORE_TOKEN)
    if Link.up is not True:
        try:
            status, _ = await tr({"epoch": ob.epoch, "items": []})
            reachable = status == 200
        except Exception:  # noqa: BLE001
            reachable = False
        if reachable:
            ob.reconnected()
            Link.up, Link.last_ok = True, time.time()
            try:                                   # reconnect: take core's revocations (NEXA-M5-005)
                identity_state().reconcile(await fetch_core_revocations(revocations_get))
            except Exception:  # noqa: BLE001
                pass
        else:
            Link.up = False
            return {"link": "down"}
    r = await ob.drain(tr, bucket())
    Link.up = r.error is None
    if Link.up:
        Link.last_ok = time.time()
    return {"link": "up" if Link.up else "down", **r.__dict__}


async def admin_cycle(get=None) -> dict:
    """Node (NEXA-M5-008): fetch signed commands and any release they need into EDGE_HOME/admin, for
    the root agent; send the agent's results to core through the outbox. Never runs a command itself."""
    import httpx
    from .admin import ACTIONS
    adm = os.path.join(config.EDGE_HOME, "admin")
    out = {"fetched": 0, "results": 0}
    for d in ("inbox", "results", "releases", "fetched"):
        os.makedirs(os.path.join(adm, d), exist_ok=True)
    # results first: they go out even while core cannot be reached (the outbox keeps them)
    for n in sorted(os.listdir(os.path.join(adm, "results"))):
        p = os.path.join(adm, "results", n)
        if not n.endswith(".json"):
            continue
        try:
            edge_outbox_store().enqueue("admin", "admin_result", json.load(open(p)), record_id="admin-" + n[:-5])
            os.remove(p)
            out["results"] += 1
        except (OSError, ValueError):
            continue
    # the node profile (NEXA-M5-009), when it has changed since it was last sent
    prof_p = os.path.join(adm, "profile.json")
    if os.path.exists(prof_p):
        try:
            from .profile import digest
            prof = json.load(open(prof_p))
            d = digest(prof)
            sent_p = os.path.join(adm, "profile.sent")
            if not os.path.exists(sent_p) or open(sent_p).read().strip() != d:
                edge_outbox_store().enqueue("profile", "node_profile", prof, record_id="profile-" + d)
                with open(sent_p, "w") as fh:
                    fh.write(d)
                out["profile"] = d
        except (OSError, ValueError):
            pass
    if not (config.EDGE_CORE_URL and config.EDGE_CORE_TOKEN):
        return out
    base = config.EDGE_CORE_URL.rstrip("/")
    hdr = {"Authorization": f"Bearer {config.EDGE_CORE_TOKEN}"}

    async def fetch(url, binary=False):
        if get:
            return await get(url)
        async with httpx.AsyncClient(timeout=600) as c:
            r = await c.get(url, headers=hdr)
            return r.status_code, (r.content if binary else (r.json() if r.status_code == 200 else None))
    try:
        status, body = await fetch(f"{base}/v1/edge/admin/{config.EDGE_SCHOOL_ID}/commands")
    except Exception:  # noqa: BLE001
        return out
    if status != 200 or not isinstance(body, dict):
        return out
    for env in body.get("commands", [])[:50]:
        cmd = env.get("command") if isinstance(env, dict) else None
        cid = str((cmd or {}).get("id") or "")
        if not cid.isalnum() or (cmd or {}).get("action") not in ACTIONS:
            continue
        marker = os.path.join(adm, "fetched", cid)
        if os.path.exists(marker):
            continue                                   # handed to the agent before (it keeps its own ledger too)
        if cmd["action"] == "update_code":
            rel = str((cmd.get("args") or {}).get("release") or "")
            if rel.isalnum():
                for part, ext, binary in (("manifest", "json", False), ("bundle", "tar", True)):
                    dest = os.path.join(adm, "releases", f"{rel}.{ext}")
                    if os.path.exists(dest):
                        continue
                    try:
                        st, data = await fetch(f"{base}/v1/edge/releases/{rel}/{part}", binary=binary)
                    except Exception:  # noqa: BLE001
                        st, data = 0, None
                    if st != 200 or data is None:
                        break
                    with open(dest + ".part", "wb" if binary else "w") as fh:
                        fh.write(data) if binary else json.dump(data, fh)
                    os.replace(dest + ".part", dest)
        p = os.path.join(adm, "inbox", f"{cid}.json")
        with open(p + ".part", "w") as fh:
            json.dump(env, fh)
        os.replace(p + ".part", p)
        open(marker, "w").close()
        out["fetched"] += 1
    return out


def node_health() -> dict:
    """This node's health and version state (NEXA-M5-008): states, versions and counts only."""
    from .health import collect
    link = {"up": Link.up, "last_ok": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(Link.last_ok)) if Link.last_ok else None,
            "online": core_online()}
    return collect(config.EDGE_HOME, config.EDGE_SCHOOL_ID, outbox_status=lambda: edge_outbox_store().status(0),
                   link=link)


def enqueue_health() -> None:
    try:
        edge_outbox_store().enqueue("health", "node_health", node_health())
    except Exception:  # noqa: BLE001 - a health report is never worth breaking the loop
        pass


def enqueue_report() -> None:
    """Counts only, through the outbox: a report made offline is delivered later, once."""
    from .edgestore import current_version
    try:
        edge_outbox_store().enqueue("reports", "report", {
            "version": current_version(config.EDGE_HOME), "routes": dict(COUNTS["routes"]),
            "statuses": dict(COUNTS["statuses"]), "cache_hits": CACHE.hits,
            "period": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    except Exception:  # noqa: BLE001 - a report is never worth breaking the loop
        pass


async def _sync_forever() -> None:
    """Pull on a schedule (a failed pull changes nothing and is retried next time), and run the
    outbox every NEXA_EDGE_OUTBOX_INTERVAL_S so records go out soon after the link returns."""
    import asyncio

    from .sync import SyncError, pull
    last_pull, last_prune, last_health, last_admin = 0.0, 0.0, 0.0, 0.0
    while True:
        now = time.time()
        if config.EDGE_OUTBOX and now - last_admin >= config.EDGE_ADMIN_POLL_S:
            last_admin = now
            try:
                await admin_cycle()
            except Exception:  # noqa: BLE001 - never let the loop die
                pass
        if config.EDGE_OUTBOX and now - last_health >= config.EDGE_HEALTH_INTERVAL_S:
            last_health = now
            await asyncio.to_thread(enqueue_health)
        if now - last_pull >= config.EDGE_SYNC_INTERVAL_S:
            last_pull = now
            try:
                await pull(config.EDGE_HOME, config.EDGE_CORE_URL, config.EDGE_CORE_TOKEN, sync_key(),
                           config.EDGE_SCHOOL_ID, probe=embed_probe, reembed=reembed_fn(), bucket=bucket())
            except (SyncError, RuntimeError):
                pass
            except Exception:  # noqa: BLE001 - never let the loop die
                pass
            if config.EDGE_OUTBOX:
                enqueue_report()
            else:
                await send_report()
        try:
            await outbox_cycle()
            if now - last_prune > 86400:
                edge_outbox_store().prune(config.EDGE_OUTBOX_KEEP_DAYS)
                last_prune = now
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(max(5, min(config.EDGE_OUTBOX_INTERVAL_S, config.EDGE_SYNC_INTERVAL_S)))


async def send_report() -> None:
    import httpx
    from .edgestore import current_version
    body = {"version": current_version(config.EDGE_HOME), "routes": dict(COUNTS["routes"]),
            "statuses": dict(COUNTS["statuses"]), "cache_hits": CACHE.hits}
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            await c.post(config.EDGE_CORE_URL.rstrip("/") + "/v1/edge/reports", json=body,
                         headers={"Authorization": f"Bearer {config.EDGE_CORE_TOKEN}"})
    except httpx.HTTPError:
        pass


def _gen_stats() -> dict:
    from ..knowledge.limiter import GENERATION
    return GENERATION.stats()
