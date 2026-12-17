"""NEXA Knowledge Service. NEXA-ADR-0004.

M1 skeleton plus the M2 knowledge layer:
- NEXA-M2-001 source metadata contract and authority rules (metadata.py, authority.py)
- NEXA-M2-002 controlled ingestion, parsing and OCR (ingestion/)
- NEXA-M2-003 normalization and semantic chunking (processing/)
- NEXA-M2-004 embedding service and index versions (embeddings.py, indexing.py)
- NEXA-M2-005 hybrid retrieval, filtering and reranking (retrieval.py)
- NEXA-M2-006 provenance, citations and grounded answers (grounding.py)
- NEXA-M2-007 EduNeX / LMS synchronisation (lms_sync.py)

Governed RAG boundary. Verifies the caller, enforces knowledge permissions,
embeds through the Model Gateway, and retrieves from a pluggable vector store.

Run:
    export NEXA_IDENTITY_SECRET=...                 # shared, to verify callers
    export NEXA_KNOWLEDGE_GATEWAY_TOKEN=...         # service token for the gateway
    export NEXA_KNOWLEDGE_REGISTRY=sqlite:////var/lib/nexa/knowledge/registry.db
    export NEXA_KNOWLEDGE_BLOB_DIR=/var/lib/nexa/knowledge/originals
    uvicorn v1.knowledge.main:app --host 127.0.0.1 --port 8103
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import ValidationError as PydanticValidationError
from starlette.concurrency import run_in_threadpool

from v1.identity.principal import Principal
from v1.identity.rbac import can
from v1.observability import TraceMiddleware, audit_event, log_event, metrics, metrics_endpoint, new_trace_id
from v1.shared.config import preflight

from . import __version__, config, curriculum, embeddings, general, grounding, outline, spelling
from .access import retrieval_filter
from .auth import require_principal
from .ingestion import PIPELINE_VERSION
from .ingestion.pipeline import Pipeline
from .ingestion.validation import ValidationError
from .metadata import SCHEMA_VERSION, json_schema
from .processing.chunking import CHUNKER_VERSION, ChunkingConfig
from .processing.normalize import NORMALIZER_VERSION
from .lms_sync import LmsSync, ReconcileRequest, SyncBatch, SyncError, contract_schema
from .retrieval import RetrievalRequest, Retriever
from .schemas import (
    AnswerRequest,
    IngestManifest,
    IngestRequest,
    IngestResponse,
    IndexActivateRequest,
    IndexBuildRequest,
    JobRetryRequest,
    LmsItemRequest,
    QueryFilters,
    QueryRequest,
    QueryResponse,
    QueryResult,
)
from .indexing import IndexError_, IndexManager
from .store import get_store

app = FastAPI(title="NEXA Knowledge Service", version=__version__)
app.add_middleware(TraceMiddleware, service="nexa-knowledge")
app.add_route("/metrics", metrics_endpoint, include_in_schema=False)


# One process-wide store, pipeline and index manager. With the in-memory store
# vectors live only in this worker; with pgvector they persist. The registry and
# originals persist when NEXA_KNOWLEDGE_REGISTRY and NEXA_KNOWLEDGE_BLOB_DIR
# point at disk.
_STORE = get_store()
PIPE = Pipeline()
INDEX = IndexManager(_STORE, PIPE.registry)
_RETRIEVER: Optional[Retriever] = None
_LMS: Optional[LmsSync] = None

# School edge (NEXA-M2-009): core serves packages; a school server is read-only.
from v1.edge import web as edge_web  # noqa: E402
from .auth import require_principal as _require_principal_dep  # noqa: E402
edge_web.install_core(app, _require_principal_dep)
edge_web.install_edge(app, lambda: INDEX.store)   # active only when NEXA_EDGE_MODE=true


def retriever() -> Retriever:
    """The retriever over the current INDEX (rebuilt if INDEX is replaced)."""
    global _RETRIEVER
    if _RETRIEVER is None or _RETRIEVER.index is not INDEX:
        _RETRIEVER = Retriever(INDEX)
    return _RETRIEVER


def lms() -> LmsSync:
    global _LMS
    if _LMS is None or _LMS.index is not INDEX or _LMS.pipe is not PIPE:
        _LMS = LmsSync(PIPE, INDEX)
    return _LMS


@app.on_event("startup")
async def _startup():
    required = ["NEXA_IDENTITY_SECRET", "NEXA_KNOWLEDGE_GATEWAY_TOKEN"]
    if config.STORE_BACKEND == "pgvector":
        required.append("NEXA_KNOWLEDGE_PG_DSN")
    preflight("nexa-knowledge", required)
    await INDEX.store.open()
    import asyncio
    if config.REINDEX_ON_START:
        asyncio.get_running_loop().create_task(reindex_all())
    if config.LMS_RETRY_INTERVAL_S > 0 and not config.EDGE_MODE:
        asyncio.get_running_loop().create_task(_lms_retry_loop())


async def _lms_retry_loop():
    """Retry failed, retryable LMS events (for example while the gateway was down)."""
    import asyncio
    while True:
        await asyncio.sleep(config.LMS_RETRY_INTERVAL_S)
        try:
            done = await lms().retry_failed(new_trace_id())
            if done["retried"]:
                audit_event(action="knowledge.lms.retry_failed", decision="done", principal="nexa-knowledge",
                            **done)
        except Exception:  # noqa: BLE001 - never let the loop die
            pass


@app.on_event("shutdown")
async def _shutdown():
    await INDEX.store.close()


def _trace(request: Request) -> str:
    return getattr(request.state, "trace_id", None) or new_trace_id()


def _require(principal: Principal, perm: str, action: str, trace_id: str, **extra: Any) -> None:
    if not can(principal, perm):
        audit_event(action=action, decision="deny", principal=principal.subject, trace_id=trace_id, **extra)
        raise HTTPException(status_code=403, detail="Not permitted")
    audit_event(action=action, decision="allow", principal=principal.subject, trace_id=trace_id, **extra)


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    keys = ("job_id", "state", "stage", "file_name", "mime_type", "checksum", "version_id", "run_id",
            "attempts", "retryable", "error_code", "error_detail", "warnings", "created_at", "updated_at")
    return {k: job.get(k) for k in keys}


@app.get("/health")
async def health():
    try:
        active = await INDEX.active()
        index = {"active_index": active.index_id, "embed_fingerprint": active.fingerprint} if active \
            else {"active_index": None}
    except Exception as exc:  # the store being down must show, not crash health
        index = {"active_index": None, "store_error": type(exc).__name__}
    return {
        "status": "ok" if "store_error" not in index else "degraded",
        "service": "nexa-knowledge",
        "version": __version__,
        "store": config.STORE_BACKEND,
        "embed_model": config.EMBED_MODEL,
        **index,
        **({"edge": {"school_id": config.EDGE_SCHOOL_ID, "answer_route": config.EDGE_ANSWER_ROUTE,
                     "package_version": (INDEX.store.manifest() or {}).get("version")
                     if hasattr(INDEX.store, "manifest") else None}} if config.EDGE_MODE else {}),
        "metadata_schema": SCHEMA_VERSION,
        "pipeline": PIPELINE_VERSION,
        "normalizer": NORMALIZER_VERSION,
        "chunker": CHUNKER_VERSION,
        "retrieval": {"mode": config.RETRIEVAL_MODE, "rerank": "auto" if config.RERANK is None else config.RERANK,
                      "profile": config.RETRIEVAL_PROFILE, "defaults_by_model": config.RETRIEVAL_DEFAULTS},
        "citation_schema": grounding.CITATION_SCHEMA_VERSION,
        "lms_contract": "nexa.lms-sync/1.0",
    }


# ------------------------------------------------------------------ M1 endpoints

@app.post("/v1/knowledge/ingest", response_model=IngestResponse)
async def ingest(
    req: IngestRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """Raw text ingest (M1). Kept for compatibility; curriculum sources go
    through /v1/knowledge/sources so they get the M2 metadata contract."""
    trace_id = _trace(request)
    _require(principal, "knowledge.ingest", "knowledge.ingest", trace_id)
    started = time.time()
    try:
        count = await INDEX.add_raw([{"text": d.text, "metadata": d.metadata} for d in req.documents], trace_id)
    except embeddings.EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    x_nexa = {
        "service": "nexa-knowledge",
        "op": "ingest",
        "trace_id": trace_id,
        "latency_ms": int((time.time() - started) * 1000),
        "principal": principal.subject,
        "count": count,
    }
    return IngestResponse(ingested=count, x_nexa=x_nexa)


@app.post("/v1/knowledge/query", response_model=QueryResponse)
async def query(
    req: QueryRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """Hybrid retrieval (NEXA-M2-005). Results are in final rank order; each
    carries its stage scores, the reasons it was selected and its provenance.
    explain=true adds the pipeline report (filters applied, candidate counts,
    authority adjustments, timings)."""
    trace_id = _trace(request)
    principal = edge_web.effective_principal(principal, request)
    if not can(principal, "knowledge.query"):
        audit_event(action="knowledge.query", decision="deny",
                    principal=principal.subject, trace_id=trace_id)
        raise HTTPException(status_code=403, detail="Not permitted")
    started = time.time()
    try:
        spell = await spelling.check(INDEX, req.query)
    except Exception:  # noqa: BLE001 - search the query as typed
        spell = spelling.Check()
    rr = await _retrieve(spell.corrected or req.query, req.top_k, req.filters, principal, trace_id,
                         mode=req.mode, rerank=req.rerank, profile=req.profile,
                         context=req.context.model_dump(exclude_none=True) if req.context else None)
    idx = rr.index.index_id if rr.index else None
    fp = rr.index.fingerprint if rr.index else None
    results = [
        QueryResult(text=r["text"], score=r["score"], metadata=r.get("metadata", {}),
                    citation=(r.get("metadata") or {}).get("citation"), chunk_id=r["chunk_id"], rank=r["rank"],
                    scores=r["scores"], reasons=r["reasons"], authority=r.get("authority"),
                    provenance=grounding.provenance_of(r, idx, fp).model_dump(exclude_none=True))
        for r in rr.results
    ]
    x_nexa = {
        "service": "nexa-knowledge",
        "op": "query",
        "trace_id": trace_id,
        "latency_ms": int((time.time() - started) * 1000),
        "principal": principal.subject,
        "returned": len(results),
        "index": idx,
        "mode": rr.explain.get("mode"),
    }
    if spell.corrections or spell.ambiguous:
        x_nexa["spelling"] = spell.payload()
    metrics.observe("nexa_knowledge_retrieval_ms", rr.explain.get("timings_ms", {}).get("total", 0.0),
                    mode=rr.explain.get("mode", "none"))
    return QueryResponse(query=req.query, results=results, retrieval=rr.explain if req.explain else None,
                         x_nexa=x_nexa)


async def _retrieve(text: str, top_k: Optional[int], filters, principal: Principal, trace_id: str, **kw):
    where = retrieval_filter(principal)
    flt = filters.model_dump(exclude_none=True) if filters else {}
    try:
        return await retriever().retrieve(
            RetrievalRequest(query=text, top_k=top_k or config.DEFAULT_TOP_K, filters=flt,
                             **{k: v for k, v in kw.items() if v is not None}), where, trace_id)
    except embeddings.ModelChanged as exc:
        audit_event(action="knowledge.query", decision="refuse", principal=principal.subject,
                    trace_id=trace_id, reason="embedding_model_changed")
        raise HTTPException(status_code=503, detail=str(exc))
    except embeddings.EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# ------------------------------------------------------------------ M2-006 grounded answers

_STAFF_ROLES = {"teacher", "school_admin", "ai_engineer", "admin", "platform_admin", "national_admin"}


@app.post("/v1/knowledge/answer")
async def answer(req: AnswerRequest, request: Request, principal: Principal = Depends(require_principal)):
    """Answer from approved curriculum passages only, with machine-readable
    citations (NEXA-M2-006 contract). Weak, conflicting or missing evidence
    gives a controlled response, never an unsupported one.

    On core NEXA a school server may ask on behalf of one of its users
    (NEXA-M2-009): the request is authorised as that role at that school. On a
    school server, repeated questions come from the answer cache and, with
    NEXA_EDGE_ANSWER_ROUTE=core_first, core NEXA writes the answer when it is
    reachable; retrieval and the fallback answer are always local."""
    principal = edge_web.effective_principal(principal, request)
    if not config.EDGE_MODE:
        return await _answer(req, request, principal)
    trace_id = _trace(request)
    manifest = INDEX.store.manifest() if hasattr(INDEX.store, "manifest") else None
    version = (manifest or {}).get("version")
    age = edge_web.package_age(manifest)

    def _aged(body: dict) -> dict:
        """Stale-content behaviour (NEXA-M5-003): the answer says how old the school's copy is."""
        if age:
            body.setdefault("x_nexa", {}).update(package_built=age["built"], package_age_days=age["age_days"],
                                                 package_stale=age["stale"])
            note = edge_web.stale_note(age)
            if note and body.get("citations") and note not in (body.get("notes") or []):
                body["notes"] = list(body.get("notes") or []) + [note]
        return body
    scope = json.dumps(req.model_dump(include={"filters", "context", "audience", "top_k"}, exclude_none=True),
                       sort_keys=True)
    key = edge_web.CACHE.key(version, principal, req.question, req.general, scope)
    hit = edge_web.CACHE.get(key)
    if hit is not None:
        body = json.loads(json.dumps(hit))
        body.setdefault("x_nexa", {}).update(trace_id=trace_id, route="cache", package_version=version)
        edge_web.COUNTS["routes"]["cache"] += 1
        return _aged(body)
    # Single flight: the same new question asked by several students at once is
    # answered once; the others wait for that answer instead of queueing their own.
    pending = edge_web.IN_FLIGHT.get(key)
    if pending is not None:
        shared = json.loads(json.dumps(await asyncio.shield(pending)))
        shared.setdefault("x_nexa", {}).update(trace_id=trace_id, route="shared", package_version=version)
        edge_web.COUNTS["routes"]["shared"] += 1
        return _aged(shared)
    fut = asyncio.get_running_loop().create_future()
    edge_web.IN_FLIGHT[key] = fut
    try:
        body = await edge_web.forward_answer(req.model_dump(exclude_unset=True), principal, trace_id)
        route = "core"
        if body is None:
            body, route = await _answer(req, request, principal), "local"
        body.setdefault("x_nexa", {}).update(route=route, package_version=version, school_id=config.EDGE_SCHOOL_ID)
        edge_web.COUNTS["routes"][route] += 1
        edge_web.COUNTS["statuses"][body.get("status")] += 1
        edge_web.CACHE.put(key, body)
        fut.set_result(body)
        return _aged(json.loads(json.dumps(body)))
    except BaseException as exc:
        if not fut.done():
            fut.set_exception(exc)
            fut.exception()  # mark retrieved: waiters re-raise it; no "never retrieved" warning
        raise
    finally:
        edge_web.IN_FLIGHT.pop(key, None)


async def _answer(req: AnswerRequest, request: Request, principal: Principal):
    trace_id = _trace(request)
    _require(principal, "knowledge.query", "knowledge.answer", trace_id)
    try:
        spell = await spelling.check(INDEX, req.question)
    except Exception as exc:  # noqa: BLE001 - answer the question as typed
        log_event(event="spelling_failed", service="nexa-knowledge", trace_id=trace_id, error=type(exc).__name__)
        spell = spelling.Check()
    if spell.ambiguous:
        out = grounding.GroundedAnswer(
            status="clarification_needed", answer=spelling.clarification_text(spell), confidence="none",
            evidence=grounding.Evidence(level="none", reasons=["a word of the question is not in the curriculum "
                                                               "and is close to more than one curriculum word"]),
            source_kind="none", spelling=spell.payload(), notes=["no search was run"])
        metrics.inc("nexa_knowledge_answers_total", status=out.status)
        audit_event(action="knowledge.answer", decision=out.status, principal=principal.subject, trace_id=trace_id,
                    citations=0, fabricated=0, source_kind=out.source_kind)
        body = out.model_dump(mode="json")
        body["x_nexa"] = {"service": "nexa-knowledge", "op": "answer", "trace_id": trace_id, "index": None}
        return body
    asked = spell.corrected or req.question
    built = None
    if config.CURRICULUM_OUTLINE:
        try:
            built = await outline.build(INDEX, retrieval_filter(principal), asked)
        except Exception as exc:  # noqa: BLE001 - fall back to ordinary retrieval
            log_event(event="outline_failed", service="nexa-knowledge", trace_id=trace_id, error=type(exc).__name__)
    guard_notes: list[str] = []
    if built:
        rr, question, outline_notes = built
    else:
        filters = req.filters
        named = curriculum.grades_named(asked) if config.GRADE_GUARD else []
        if named and not (filters and filters.grades):
            # The question names a grade: answer only from that grade's material,
            # never silently from another grade's (NEXA-M4-004).
            filters = (filters.model_copy(update={"grades": named}) if filters
                       else QueryFilters(grades=named))
            guard_notes.append("searched only Grade " + ", ".join(str(g) for g in named)
                               + " material, because the question names "
                               + ("that grade" if len(named) == 1 else "those grades"))
        rr = await _retrieve(asked, req.top_k or min(config.DEFAULT_TOP_K, 6), filters, principal, trace_id,
                             context=req.context.model_dump(exclude_none=True) if req.context else None)
        question, outline_notes = asked, []
    audience = req.audience or ("teacher" if set(principal.roles) & _STAFF_ROLES else "student")
    if audience == "teacher" and not set(principal.roles) & _STAFF_ROLES:
        audience = "student"
    out = await grounding.answer(question, rr, audience, trace_id,
                                 allow_general=general.enabled_for(principal.roles, req.general))
    if guard_notes:
        out.notes.extend(guard_notes)
        if out.status not in ("grounded", "grounded_weak") and out.source_kind != "general_knowledge":
            out.notes.append("NEXA holds no approved Grade " + ", ".join(str(g) for g in
                             curriculum.grades_named(asked)) + " material that answers this")
    if outline_notes and out.status in ("grounded", "grounded_weak"):
        out.notes.extend(outline_notes)
        out.answer = (out.answer or "").rstrip() + "\n\n" + " ".join(outline_notes)
    if spell.corrections:
        line = spelling.correction_line(spell)
        out.spelling = spell.payload()
        out.notes.insert(0, line)
        # Say so only where the correction changed what was found in the
        # curriculum; a general answer simply answers the question.
        if out.source_kind == "curriculum":
            out.answer = line + "\n\n" + (out.answer or "")
    metrics.inc("nexa_knowledge_answers_total", status=out.status)
    audit_event(action="knowledge.answer", decision=out.status, principal=principal.subject, trace_id=trace_id,
                citations=len(out.integrity.valid_markers), fabricated=len(out.integrity.fabricated_markers),
                source_kind=out.source_kind)
    body = out.model_dump(mode="json")
    if req.explain:
        body["retrieval"] = rr.explain
    body["x_nexa"] = {"service": "nexa-knowledge", "op": "answer", "trace_id": trace_id,
                      "index": rr.index.index_id if rr.index else None}
    return body


@app.get("/v1/knowledge/chunks/{chunk_id}")
async def get_chunk(chunk_id: str, request: Request, principal: Principal = Depends(require_principal)):
    """Trace a citation back to its document: the chunk, its location, its
    source version and the original file (by checksum). Visible only when the
    caller could have retrieved the chunk."""
    trace_id = _trace(request)
    _require(principal, "knowledge.query", "knowledge.chunks.get", trace_id)
    c = PIPE.registry.get_chunk(chunk_id)
    src = PIPE.registry.get_source(c["version_id"]) if c else None
    if not c or not src or not retrieval_filter(principal)(c.get("source") or {}):
        raise HTTPException(status_code=404, detail="chunk not found")
    from .indexing import store_metadata
    item = {"chunk_id": chunk_id, "metadata": store_metadata(c)}
    md = src["metadata"]
    return {
        "chunk_id": chunk_id, "text": c["text"], "active": c["active"],
        "provenance": grounding.provenance_of(item).model_dump(exclude_none=True),
        "source": {"version_id": src["version_id"], "source_id": src["source_id"], "status": src["status"],
                   "title": md.get("title"), "source_type": md.get("source_type"),
                   "content_checksum": md.get("content_checksum"), "file_name": md.get("file_name"),
                   "mime_type": md.get("mime_type"), "page_count": md.get("page_count"),
                   "source_uri": md.get("source_uri"), "approved_by": md.get("approved_by"),
                   "effective_from": md.get("effective_from")},
        "original": {"checksum": md.get("content_checksum"),
                     "available": PIPE.blobs.get(md.get("content_checksum") or "") is not None,
                     "path": f"/v1/knowledge/sources/{src['version_id']}/original"},
    }


@app.get("/v1/knowledge/sources/{version_id}/original")
async def get_original(version_id: str, request: Request, principal: Principal = Depends(require_principal)):
    """The original file of a source version, byte for byte. Content staff only."""
    _require(principal, "knowledge.ingest", "knowledge.sources.original", _trace(request), version=version_id)
    src = PIPE.registry.get_source(version_id)
    if not src:
        raise HTTPException(status_code=404, detail="source version not found")
    data = PIPE.blobs.get(src["checksum"])
    if data is None:
        raise HTTPException(status_code=404, detail="original not in the blob store")
    return Response(content=data, media_type=src["metadata"].get("mime_type") or "application/octet-stream",
                    headers={"X-NEXA-Checksum": src["checksum"]})


@app.get("/v1/knowledge/schema/grounded-answer")
async def grounded_answer_schema(principal: Principal = Depends(require_principal)):
    return grounding.citation_json_schema()


# ------------------------------------------------------------------ M2-007 LMS synchronisation

def _sync_error(exc: SyncError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _site_scope(principal: Principal) -> Optional[str]:
    """None for administrators (all sites), else the token's bound site."""
    if can(principal, "knowledge.lms.admin"):
        return None
    if can(principal, "knowledge.lms.sync") and principal.attrs.get("lms_site"):
        return principal.attrs["lms_site"]
    raise HTTPException(status_code=403, detail="Not permitted")


@app.get("/v1/knowledge/lms/schema")
async def lms_schema():
    return contract_schema()


@app.post("/v1/knowledge/lms/events")
async def lms_events(batch: SyncBatch, request: Request, background: BackgroundTasks, wait: bool = False,
                     principal: Principal = Depends(require_principal)):
    """Receive a batch of LMS change events. "accepted" means NEXA has stored
    the event and owns it from here (the LMS may drop it from its outbox);
    events are applied in the background, or before replying with wait=true."""
    trace_id = _trace(request)
    _require(principal, "knowledge.lms.sync", "knowledge.lms.events", trace_id, site=batch.site.site_id,
             events=len(batch.events))
    try:
        results, todo = lms().receive(batch, principal)
    except SyncError as exc:
        raise _sync_error(exc)
    if wait:
        applied = {e["event_id"]: e for e in await lms().apply_many(todo, trace_id)}
        for r in results:
            if r["event_id"] in applied:
                e = applied[r["event_id"]]
                r.update(state=e["state"], version_id=e.get("version_id"),
                         error=e.get("error_detail") if e["state"] != "applied" else None)
    elif todo:
        background.add_task(lms().apply_many, todo, trace_id)
    return {"contract": "nexa.lms-sync/1.0", "received": len(results), "results": results}


@app.head("/v1/knowledge/lms/content/{digest}")
async def lms_has_content(digest: str, principal: Principal = Depends(require_principal)):
    _site_scope(principal)
    return Response(status_code=200 if lms().has_content(digest) else 404)


@app.put("/v1/knowledge/lms/content/{digest}")
async def lms_put_content(digest: str, request: Request, principal: Principal = Depends(require_principal)):
    """Upload a file the LMS will reference by SHA-256 in an upsert event."""
    trace_id = _trace(request)
    _require(principal, "knowledge.lms.sync", "knowledge.lms.content", trace_id)
    data = await request.body()
    try:
        return lms().put_content(digest, data)
    except SyncError as exc:
        raise _sync_error(exc)


@app.post("/v1/knowledge/lms/reconcile")
async def lms_reconcile(req: ReconcileRequest, request: Request, principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    _require(principal, "knowledge.lms.sync", "knowledge.lms.reconcile", trace_id, site=req.site.site_id,
             course=req.course_id)
    try:
        return await lms().reconcile(req, principal, trace_id)
    except SyncError as exc:
        raise _sync_error(exc)


@app.get("/v1/knowledge/lms/status")
async def lms_status(principal: Principal = Depends(require_principal)):
    site = _site_scope(principal)
    out = lms().status()
    if site:
        out["recent_failures"] = [f for f in out["recent_failures"] if f["item_key"].split(":")[1] == site]
        out["site"] = site
    return out


@app.get("/v1/knowledge/lms/events")
async def lms_list_events(state: Optional[str] = None, limit: int = 100,
                          principal: Principal = Depends(require_principal)):
    site = _site_scope(principal)
    evs = PIPE.registry.list_lms_events(state, min(max(limit, 1), 500))
    if site:
        evs = [e for e in evs if e["item_key"].split(":")[1] == site]
    return {"events": [{k: v for k, v in e.items() if k != "payload"} for e in evs]}


@app.get("/v1/knowledge/lms/items")
async def lms_list_items(site_id: Optional[str] = None, state: Optional[str] = None,
                         principal: Principal = Depends(require_principal)):
    """LMS items with their last applied event (NEXA-M4-004: re-scoping an
    LMS site's content replays these events). A site-bound token sees its
    own site only."""
    site = _site_scope(principal)
    rows = PIPE.registry.list_lms_items(site or site_id, state)
    return {"items": rows}


@app.get("/v1/knowledge/lms/events/{event_id}")
async def lms_get_event(event_id: str, principal: Principal = Depends(require_principal)):
    site = _site_scope(principal)
    e = PIPE.registry.get_lms_event(event_id)
    if not e or (site and e["item_key"].split(":")[1] != site):
        raise HTTPException(status_code=404, detail="event not found")
    return e


@app.post("/v1/knowledge/lms/events/{event_id}/retry")
async def lms_retry(event_id: str, request: Request, principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    site = _site_scope(principal)
    e = PIPE.registry.get_lms_event(event_id)
    if not e or (site and e["item_key"].split(":")[1] != site):
        raise HTTPException(status_code=404, detail="event not found")
    try:
        return await lms().retry(event_id, trace_id)
    except SyncError as exc:
        raise _sync_error(exc)


@app.post("/v1/knowledge/lms/events/retry-failed")
async def lms_retry_failed(request: Request, principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    _require(principal, "knowledge.lms.admin", "knowledge.lms.retry_failed", trace_id)
    return await lms().retry_failed(trace_id)


# ------------------------------------------------------------------ M2 ingestion

async def index_version(version_id: str, trace_id: Optional[str] = None) -> int:
    """Embed one approved source version into the active index (and any index
    still building). Raises EmbeddingError."""
    out = await INDEX.index_version(version_id, trace_id)
    return out.get("indexed", 0)


async def index_job(job_id: str, trace_id: Optional[str] = None) -> dict[str, Any]:
    """Index a job's source version. Only approved sources are indexed."""
    reg = PIPE.registry
    job = reg.get_job(job_id)
    if not job or job["stage"] != "index" or not job.get("version_id"):
        return job or {}
    run = reg.get_run(job["run_id"]) if job.get("run_id") else None
    final_state = "partial" if run and run["status"] == "partial" else "succeeded"
    src = reg.get_source(job["version_id"])
    if src is None:
        return reg.update_job(job_id, state="failed", error_code="source_missing", retryable=False)
    if src["metadata"].get("approval_status") != "approved":
        warnings = [w for w in job["warnings"] if not w.startswith("not indexed")]
        warnings.append("not indexed: source is not approved; retry with an approval metadata patch")
        return reg.update_job(job_id, state=final_state, warnings=warnings)
    try:
        await index_version(job["version_id"], trace_id)
    except embeddings.EmbeddingError as exc:
        return reg.update_job(job_id, state="failed", error_code="index_error", error_detail=str(exc)[:500],
                              retryable=True)
    return reg.update_job(job_id, state=final_state, stage="done", error_code=None, error_detail=None)


async def reindex_all(trace_id: Optional[str] = None) -> dict[str, int]:
    """Re-embed every active, approved source into the active index. Needed after
    a restart with the in-memory store; cached vectors make it cheap."""
    try:
        return await INDEX.reindex_all(trace_id=trace_id)
    except embeddings.EmbeddingError as exc:
        return {"indexed_sources": 0, "failed_sources": -1, "error": str(exc)[:300]}


async def _process_and_index(job_id: str, trace_id: str) -> None:
    job = await run_in_threadpool(PIPE.process, job_id)
    if job.get("stage") == "index" and job.get("state") in ("succeeded", "partial", "queued"):
        await index_job(job_id, trace_id)


def _parse_manifest(raw: Optional[str]) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        m = IngestManifest(**json.loads(raw))
        if m.chunking:
            ChunkingConfig(**m.chunking)
    except (json.JSONDecodeError, PydanticValidationError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"invalid manifest: {exc}")
    return m.model_dump(exclude_none=True)


@app.post("/v1/knowledge/sources", status_code=202)
async def upload_source(
    request: Request,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    manifest: Optional[str] = Form(None),
    principal: Principal = Depends(require_principal),
):
    """Upload a curriculum file. manifest is JSON: {"metadata": {...}, "chunking": {...}}.
    Returns the job; processing continues in the background."""
    trace_id = _trace(request)
    _require(principal, "knowledge.ingest", "knowledge.source.upload", trace_id, file=file.filename)
    man = _parse_manifest(manifest)
    data = await file.read(config.MAX_FILE_BYTES + 1)
    if len(data) > config.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="file exceeds size limit")
    job, created = await run_in_threadpool(PIPE.submit, file.filename or "upload", data, man, principal.subject)
    if created and job["state"] == "queued":
        background.add_task(_process_and_index, job["job_id"], trace_id)
    return {"created": created, "job": _job_view(job)}


@app.post("/v1/knowledge/lms-items", status_code=202)
async def push_lms_item(
    req: LmsItemRequest,
    request: Request,
    background: BackgroundTasks,
    principal: Principal = Depends(require_principal),
):
    """EduNeX or LMS content pushed as HTML or text with its LMS reference."""
    trace_id = _trace(request)
    _require(principal, "knowledge.ingest", "knowledge.lms.push", trace_id, item=req.lms.item_id)
    try:
        job, created = await run_in_threadpool(PIPE.submit_lms, req.model_dump(exclude_none=True), principal.subject)
    except ValidationError as exc:
        raise HTTPException(status_code=413 if exc.code == "too_large" else 422, detail=exc.detail)
    if created and job["state"] == "queued":
        background.add_task(_process_and_index, job["job_id"], trace_id)
    return {"created": created, "job": _job_view(job)}


@app.get("/v1/knowledge/jobs")
async def list_jobs(request: Request, state: Optional[str] = None, limit: int = 100,
                    principal: Principal = Depends(require_principal)):
    _require(principal, "knowledge.ingest", "knowledge.jobs.list", _trace(request))
    return {"jobs": [_job_view(j) for j in PIPE.registry.list_jobs(state, min(max(limit, 1), 500))]}


@app.get("/v1/knowledge/jobs/{job_id}")
async def get_job(job_id: str, request: Request, principal: Principal = Depends(require_principal)):
    _require(principal, "knowledge.ingest", "knowledge.jobs.get", _trace(request))
    job = PIPE.registry.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return _job_view(job)


@app.post("/v1/knowledge/jobs/{job_id}/retry", status_code=202)
async def retry_job(job_id: str, request: Request, background: BackgroundTasks,
                    body: Optional[JobRetryRequest] = None,
                    principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    _require(principal, "knowledge.ingest", "knowledge.jobs.retry", trace_id, job=job_id)
    if not PIPE.registry.get_job(job_id):
        raise HTTPException(status_code=404, detail="job not found")
    patch = body.metadata_patch if body else None
    job = await run_in_threadpool(PIPE.retry, job_id, patch)
    if job["stage"] == "index" and job["state"] in ("queued", "succeeded", "partial"):
        background.add_task(index_job, job_id, trace_id)
    return _job_view(job)


@app.get("/v1/knowledge/sources")
async def list_sources(request: Request, status: Optional[str] = "active",
                       principal: Principal = Depends(require_principal)):
    _require(principal, "knowledge.query", "knowledge.sources.list", _trace(request))
    rows = PIPE.registry.list_sources(status)
    return {"sources": [{"version_id": r["version_id"], "source_id": r["source_id"], "status": r["status"],
                         "title": r["metadata"].get("title"), "source_type": r["metadata"].get("source_type"),
                         "subject": r["metadata"].get("subject"), "grade_levels": r["metadata"].get("grade_levels"),
                         "approval_status": r["metadata"].get("approval_status"),
                         "access_classification": r["metadata"].get("access_classification")} for r in rows]}


@app.get("/v1/knowledge/sources/{version_id}")
async def get_source(version_id: str, request: Request, principal: Principal = Depends(require_principal)):
    _require(principal, "knowledge.query", "knowledge.sources.get", _trace(request))
    src = PIPE.registry.get_source(version_id)
    if not src:
        raise HTTPException(status_code=404, detail="source version not found")
    runs = PIPE.registry.runs_of(version_id)
    return {"source": src, "runs": runs}


@app.post("/v1/knowledge/sources/{version_id}/reindex", status_code=202)
async def reindex_source(version_id: str, request: Request, background: BackgroundTasks,
                         principal: Principal = Depends(require_principal)):
    """Re-embed one approved, active source version (or every one with
    version_id "all") through the Model Gateway."""
    trace_id = _trace(request)
    _require(principal, "knowledge.ingest", "knowledge.reindex", trace_id, version=version_id)
    if version_id == "all":
        background.add_task(reindex_all, trace_id)
        return {"queued": "all"}
    src = PIPE.registry.get_source(version_id)
    if not src:
        raise HTTPException(status_code=404, detail="source version not found")
    if src["status"] != "active" or src["metadata"].get("approval_status") != "approved":
        raise HTTPException(status_code=409, detail="only active, approved sources are indexed")
    background.add_task(index_version, version_id, trace_id)
    return {"queued": version_id}


@app.get("/v1/knowledge/sources/{version_id}/chunks")
async def get_source_chunks(version_id: str, request: Request, active: bool = True,
                            principal: Principal = Depends(require_principal)):
    """Chunk review for content staff (chunk quality review, M2-003)."""
    _require(principal, "knowledge.ingest", "knowledge.chunks.review", _trace(request))
    if not PIPE.registry.get_source(version_id):
        raise HTTPException(status_code=404, detail="source version not found")
    return {"chunks": PIPE.registry.chunks_of(version_id, active_only=active)}


@app.get("/v1/knowledge/schema/source-metadata")
async def source_metadata_schema(principal: Principal = Depends(require_principal)):
    return json_schema()


# ------------------------------------------------------------------ M2-004 index versions

def _index_error(exc: IndexError_) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


@app.get("/v1/knowledge/indexes")
async def list_indexes(request: Request, principal: Principal = Depends(require_principal)):
    _require(principal, "knowledge.admin", "knowledge.indexes.list", _trace(request))
    active = await INDEX.store.active_index_id()
    return {"active_index": active,
            "indexes": [r.to_dict() for r in await INDEX.store.list_indexes()]}


@app.get("/v1/knowledge/indexes/{index_id}")
async def get_index(index_id: str, request: Request, check_model: bool = False,
                    principal: Principal = Depends(require_principal)):
    """One index. With check_model=true, also asks the gateway which model it
    serves now and reports whether this index still matches it."""
    trace_id = _trace(request)
    _require(principal, "knowledge.admin", "knowledge.indexes.get", trace_id)
    rec = await INDEX.store.get_index(index_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="index not found")
    out = rec.to_dict()
    if check_model:
        try:
            now = await INDEX.embedder(rec.logical).describe(trace_id)
            out["gateway_fingerprint"] = now.fingerprint
            out["model_matches"] = now.fingerprint == rec.fingerprint
        except embeddings.EmbeddingError as exc:
            out["gateway_error"] = str(exc)[:300]
    return out


async def _build(index_id: str, activate: bool, trace_id: str) -> None:
    await INDEX.run_build(index_id, activate=activate, trace_id=trace_id)


@app.post("/v1/knowledge/indexes", status_code=202)
async def build_index(request: Request, background: BackgroundTasks, body: Optional[IndexBuildRequest] = None,
                      principal: Principal = Depends(require_principal)):
    """Build a new index from every active, approved source, beside the active
    one. It is validated when the build ends; activate it explicitly or set
    activate_when_ready."""
    trace_id = _trace(request)
    body = body or IndexBuildRequest()
    _require(principal, "knowledge.admin", "knowledge.indexes.build", trace_id,
             model=body.embed_model or config.EMBED_MODEL)
    try:
        rec = await INDEX.start_build(body.embed_model, note=body.note, trace_id=trace_id)
    except IndexError_ as exc:
        raise _index_error(exc)
    background.add_task(_build, rec.index_id, body.activate_when_ready, trace_id)
    return rec.to_dict()


@app.post("/v1/knowledge/indexes/{index_id}/activate")
async def activate_index(index_id: str, request: Request, body: Optional[IndexActivateRequest] = None,
                         principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    force = bool(body and body.force)
    _require(principal, "knowledge.admin", "knowledge.indexes.activate", trace_id, index=index_id, force=force)
    try:
        return (await INDEX.activate(index_id, force=force, trace_id=trace_id)).to_dict()
    except IndexError_ as exc:
        raise _index_error(exc)


@app.post("/v1/knowledge/indexes/rollback")
async def rollback_index(request: Request, principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    _require(principal, "knowledge.admin", "knowledge.indexes.rollback", trace_id)
    try:
        return (await INDEX.rollback(trace_id=trace_id)).to_dict()
    except IndexError_ as exc:
        raise _index_error(exc)


@app.post("/v1/knowledge/indexes/{index_id}/validate")
async def validate_index(index_id: str, request: Request, principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    _require(principal, "knowledge.admin", "knowledge.indexes.validate", trace_id, index=index_id)
    if await INDEX.store.get_index(index_id) is None:
        raise HTTPException(status_code=404, detail="index not found")
    try:
        result = await INDEX.validate(index_id, trace_id)
    except embeddings.ModelChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except embeddings.EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    await INDEX.store.update_index(index_id, validation=result)
    return result


@app.delete("/v1/knowledge/indexes/{index_id}")
async def retire_index(index_id: str, request: Request, principal: Principal = Depends(require_principal)):
    trace_id = _trace(request)
    _require(principal, "knowledge.admin", "knowledge.indexes.retire", trace_id, index=index_id)
    try:
        return (await INDEX.retire(index_id)).to_dict()
    except IndexError_ as exc:
        raise _index_error(exc)
