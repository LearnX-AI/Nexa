"""Knowledge Service configuration (NEXA-ADR-0004).

Embeddings are obtained through the Model Gateway, never by importing an
embedding SDK here. The service presents its own service token to the gateway.
The vector store is pluggable; the M1 skeleton ships an in-memory backend and
defers the pgvector backend (NEXA-ADR-0002) to its own step.
"""
from __future__ import annotations
import os

# Model Gateway for embeddings.
GATEWAY_URL = os.environ.get("NEXA_GATEWAY_URL", "http://127.0.0.1:8100")

# Service token the Knowledge Service presents to the gateway. Minted from the
# identity CLI with role service. Required in any real deployment.
GATEWAY_TOKEN = os.environ.get("NEXA_KNOWLEDGE_GATEWAY_TOKEN", "")

# Logical embedding model name resolved by the gateway registry.
EMBED_MODEL = os.environ.get("NEXA_EMBED_MODEL", "nexa-embed-default")

# Request timeout to the gateway, seconds.
GATEWAY_TIMEOUT = float(os.environ.get("NEXA_GATEWAY_TIMEOUT", "120"))

# Which store backend to use: memory (tests and quick DEV) or pgvector
# (NEXA-ADR-0002, persistent, the default for QA, UAT and PROD).
STORE_BACKEND = os.environ.get("NEXA_KNOWLEDGE_STORE", "memory")

# PostgreSQL connection for the pgvector store, e.g.
# postgresql://nexa_knowledge@127.0.0.1:5432/nexa. Keep the password in
# /etc/nexa/knowledge.env or a .pgpass file, never in the repository.
PG_DSN = os.environ.get("NEXA_KNOWLEDGE_PG_DSN", "")
PG_SCHEMA = os.environ.get("NEXA_KNOWLEDGE_PG_SCHEMA", "knowledge")
PG_POOL_MAX = int(os.environ.get("NEXA_KNOWLEDGE_PG_POOL_MAX", "8"))

# ---- M2-004 embeddings and index versioning ----

# Task prefix scheme: auto (from the model version the gateway reports), none,
# or custom (NEXA_EMBED_DOC_PREFIX / NEXA_EMBED_QUERY_PREFIX).
EMBED_PREFIX_SCHEME = os.environ.get("NEXA_EMBED_PREFIX_SCHEME", "auto")
EMBED_DOC_PREFIX = os.environ.get("NEXA_EMBED_DOC_PREFIX", "")
EMBED_QUERY_PREFIX = os.environ.get("NEXA_EMBED_QUERY_PREFIX", "")
EMBED_BATCH = int(os.environ.get("NEXA_EMBED_BATCH", "32"))
EMBED_CACHE = os.environ.get("NEXA_EMBED_CACHE", "true").lower() == "true"

# A new index must pass validation before it can be activated: every expected
# chunk embedded, and self-retrieval recall@5 on a sample at or above this.
INDEX_SELF_RECALL_MIN = float(os.environ.get("NEXA_INDEX_SELF_RECALL_MIN", "0.8"))
INDEX_VALIDATION_SAMPLE = int(os.environ.get("NEXA_INDEX_VALIDATION_SAMPLE", "50"))

# pgvector HNSW parameters. ef_search is raised for filtered queries because
# pgvector 0.6 filters after the index scan.
HNSW_M = int(os.environ.get("NEXA_HNSW_M", "16"))
HNSW_EF_CONSTRUCTION = int(os.environ.get("NEXA_HNSW_EF_CONSTRUCTION", "64"))
HNSW_EF_SEARCH = int(os.environ.get("NEXA_HNSW_EF_SEARCH", "100"))

# Default number of results per query.
DEFAULT_TOP_K = int(os.environ.get("NEXA_KNOWLEDGE_TOP_K", "5"))

# ---- M2-005 retrieval ----

# PostgreSQL text search configuration for lexical retrieval. english stems
# (photosynthesis / photosynthetic) and drops stop words; the corpus is English.
FTS_CONFIG = os.environ.get("NEXA_KNOWLEDGE_FTS_CONFIG", "english")
# hybrid (vector + lexical, fused), vector, lexical, or auto: the default for
# the active index's embedding model, from the M2-005 benchmark on the DGX
# (RETRIEVAL_DEFAULTS below).
RETRIEVAL_MODE = os.environ.get("NEXA_RETRIEVAL_MODE", "auto")
# Reciprocal rank fusion constant and weights.
RRF_K = int(os.environ.get("NEXA_RRF_K", "60"))
RRF_WEIGHT_VECTOR = float(os.environ.get("NEXA_RRF_WEIGHT_VECTOR", "1.0"))
RRF_WEIGHT_LEXICAL = float(os.environ.get("NEXA_RRF_WEIGHT_LEXICAL", "1.0"))
# Reranking of the fused top candidates: on, off, or auto (per model, below).
RERANK = {"on": True, "off": False}.get(os.environ.get("NEXA_RERANK", "auto").lower())
# Per embedding model (prefix scheme), the configuration that scored best on
# the gold set in the M2-005 DGX benchmark, 2026-11-10; within 2 points of the
# best, the simpler and faster one. Score S (0.6 EN R@5 + 0.4 TPI R@5):
#   nomic-embed v1.5:   vector 79.0, hybrid 91.0, hybrid+rerank 87.0  -> hybrid
#   bge-m3 (CPU):       vector 96.0, hybrid 83.0, hybrid+rerank 95.0  -> vector
# English keyword matches outrank bge-m3's cross-lingual matches for Tok
# Pisin questions in hybrid fusion; nomic, which is English-only, gains from them.
RETRIEVAL_DEFAULTS = {
    "nomic-embed": {"mode": "hybrid", "rerank": False},
    "bge-m3": {"mode": "vector", "rerank": False},
    "default": {"mode": "hybrid", "rerank": False},
}
# Retrieval profile: central (DGX) or edge (school server). Sets how many
# candidates each retriever returns and how many are reranked.
RETRIEVAL_PROFILE = os.environ.get("NEXA_RETRIEVAL_PROFILE", "central")
PROFILES = {
    "central": {"candidates": 50, "rerank_pool": 30},
    "edge": {"candidates": 20, "rerank_pool": 15},
}

# ---- M2-006 grounding ----

# Evidence thresholds on the top passage's cosine similarity, per embedding
# prefix scheme (cosine scales differ by model): below min with low word
# coverage is no evidence; at or above strong is strong. Calibrated on the gold
# set by v1/tools/knowledge_retrieval_bench.py (NEXA-M2-006 section 4).
EVIDENCE_THRESHOLDS = {
    "nomic-embed": {"min": 0.59, "strong": 0.69},   # DGX calibration 2026-11-10, separation 0.882
    "bge-m3": {"min": 0.51, "strong": 0.59},        # DGX calibration 2026-11-10, separation 0.984
    "default": {"min": 0.50, "strong": 0.62},
}
if os.environ.get("NEXA_EVIDENCE_MIN") and os.environ.get("NEXA_EVIDENCE_STRONG"):
    EVIDENCE_THRESHOLDS = {"default": {"min": float(os.environ["NEXA_EVIDENCE_MIN"]),
                                       "strong": float(os.environ["NEXA_EVIDENCE_STRONG"])}}
# Share of the question's content words found in the top passage.
EVIDENCE_COVERAGE_STRONG = float(os.environ.get("NEXA_EVIDENCE_COVERAGE_STRONG", "0.6"))
EVIDENCE_COVERAGE_MIN = float(os.environ.get("NEXA_EVIDENCE_COVERAGE_MIN", "0.34"))
# A cited sentence sharing less than this share of its words with the cited
# passages is reported as weakly supported.
CITATION_MIN_SUPPORT = float(os.environ.get("NEXA_CITATION_MIN_SUPPORT", "0.25"))
# Answer generation through the Model Gateway.
ANSWER_MODEL = os.environ.get("NEXA_ANSWER_MODEL", "nexa-chat-precise")
ANSWER_TEMPERATURE = float(os.environ.get("NEXA_ANSWER_TEMPERATURE", "0.2"))
ANSWER_MAX_TOKENS = int(os.environ.get("NEXA_ANSWER_MAX_TOKENS", "700"))
ANSWER_TIMEOUT = float(os.environ.get("NEXA_ANSWER_TIMEOUT", "120"))
# Fair queue in front of answer generation (limiter.py): at most this many
# answers written at once (match the model server's parallelism, e.g. Ollama's
# OLLAMA_NUM_PARALLEL); 0 = no limit. A question waits at most the timeout.
GENERATION_CONCURRENCY = int(os.environ.get("NEXA_GENERATION_CONCURRENCY", "0"))
GENERATION_QUEUE_TIMEOUT_S = float(os.environ.get("NEXA_GENERATION_QUEUE_TIMEOUT_S", "600"))
# When the model server drops out mid-queue (for example Ollama restarted after
# running out of memory), a queued answer keeps its turn and retries for up to
# this many seconds instead of failing at once; 0 = fail at once (core default).
GENERATION_OUTAGE_WAIT_S = float(os.environ.get("NEXA_GENERATION_OUTAGE_WAIT_S", "0"))
GENERATION_OUTAGE_RETRY_S = float(os.environ.get("NEXA_GENERATION_OUTAGE_RETRY_S", "5"))
ANSWER_CONTEXT_CHARS = int(os.environ.get("NEXA_ANSWER_CONTEXT_CHARS", "7000"))

# Result diversity (retrieval.py): a passage whose text is a near copy (shingle
# Jaccard at or above NEXA_DEDUP_SIMILARITY) of a higher-ranked one is dropped:
# the same lesson synced from several Moodle courses otherwise fills the top
# results with copies. NEXA_MAX_PER_SOURCE caps passages per source; 0 = off
# (the default: on the DGX a cap of 2 dropped answers that were the third
# relevant passage of the right document, recall@5 95.8 -> 81.2).
MAX_PER_SOURCE = int(os.environ.get("NEXA_MAX_PER_SOURCE", "0"))
DEDUP_SIMILARITY = float(os.environ.get("NEXA_DEDUP_SIMILARITY", "0.8"))
# A shorter passage most of whose text is inside a higher-ranked one (shingle
# containment at or above this) is also a near copy: copies of a lesson split
# at different places (lesson note vs lecture note vs slides) have a low
# Jaccard but a containment of 0.9+. Only for passages of 20+ shingles.
DEDUP_CONTAINMENT = float(os.environ.get("NEXA_DEDUP_CONTAINMENT", "0.85"))
# Reference lists (bibliographies: "Retrieved from", "(n.d.)", URLs) answer no
# learner question but match its words; they are kept out of the top results
# unless the question asks for sources or references.
DEMOTE_REFERENCE_LISTS = os.environ.get("NEXA_DEMOTE_REFERENCE_LISTS", "true").lower() == "true"
# Course context (request "context": grades, subjects): a passage matching the
# learner's grade, and one matching the subject, each gain this much fused
# score. For scale: one place in a single ranked list is worth about 0.0003
# near the top (1/(60+r)), so 0.002 moves a matching passage up a few places
# among similar ones without lifting a weak match over a strong one.
CONTEXT_BONUS = float(os.environ.get("NEXA_CONTEXT_BONUS", "0.002"))

# School edge (NEXA-M2-009). Core NEXA: where per-school packages are built and
# served from. School server: NEXA_EDGE_MODE=true with NEXA_KNOWLEDGE_STORE=edge.
EDGE_PACKAGE_DIR = os.environ.get("NEXA_EDGE_PACKAGE_DIR", "")
EDGE_MODE = os.environ.get("NEXA_EDGE_MODE", "false").lower() == "true"
EDGE_HOME = os.environ.get("NEXA_EDGE_HOME", "/var/lib/nexa-edge")
EDGE_SCHOOL_ID = os.environ.get("NEXA_EDGE_SCHOOL_ID", "")
EDGE_CORE_URL = os.environ.get("NEXA_EDGE_CORE_URL", "")
EDGE_CORE_TOKEN = os.environ.get("NEXA_EDGE_CORE_TOKEN", "")
EDGE_SYNC_KEY = os.environ.get("NEXA_EDGE_SYNC_KEY", "")
# local: every answer written on the school server. core_first: core NEXA
# writes it when reachable within EDGE_CORE_TIMEOUT_S, else the school server.
EDGE_ANSWER_ROUTE = os.environ.get("NEXA_EDGE_ANSWER_ROUTE", "local").lower()
if EDGE_ANSWER_ROUTE not in ("local", "core_first"):
    raise ValueError("NEXA_EDGE_ANSWER_ROUTE must be local or core_first")
EDGE_CORE_TIMEOUT_S = float(os.environ.get("NEXA_EDGE_CORE_TIMEOUT_S", "25"))
EDGE_ANSWER_CACHE_SIZE = int(os.environ.get("NEXA_EDGE_ANSWER_CACHE_SIZE", "2000"))
# On a school node, how long a question waits for the embedding model before keyword
# search answers instead (NEXA-M5-002 fallback). A normal question embeds in well under a
# second; this rides out a short Ollama restart without making a student wait two minutes.
EDGE_EMBED_WAIT_S = float(os.environ.get("NEXA_EDGE_EMBED_WAIT_S", "20"))
EDGE_ANSWER_CACHE_TTL_S = int(os.environ.get("NEXA_EDGE_ANSWER_CACHE_TTL_S", "86400"))
EDGE_SYNC_INTERVAL_S = int(os.environ.get("NEXA_EDGE_SYNC_INTERVAL_S", "1800"))
# A school node's package older than this is still served (approved content stays approved),
# but its answers say how old the school's copy is (NEXA-M5-003 stale-content behaviour).
EDGE_STALE_DAYS = int(os.environ.get("NEXA_EDGE_STALE_DAYS", "45"))
# Store-and-forward to core NEXA (NEXA-M5-004): the school server's outbox and core's inbox.
EDGE_OUTBOX = os.environ.get("NEXA_EDGE_OUTBOX", "on").lower() != "off"
EDGE_OUTBOX_INTERVAL_S = int(os.environ.get("NEXA_EDGE_OUTBOX_INTERVAL_S", "60"))
# NEXA-M5-008: how often a school node reports its health to core (through the outbox).
EDGE_HEALTH_INTERVAL_S = int(os.environ.get("NEXA_EDGE_HEALTH_INTERVAL_S", "900"))
# NEXA-M5-008: how often a node looks for signed operator commands at core.
EDGE_ADMIN_POLL_S = int(os.environ.get("NEXA_EDGE_ADMIN_POLL_S", "120"))
EDGE_OUTBOX_BATCH = int(os.environ.get("NEXA_EDGE_OUTBOX_BATCH", "50"))
EDGE_OUTBOX_BATCH_KB = int(os.environ.get("NEXA_EDGE_OUTBOX_BATCH_KB", "256"))
EDGE_OUTBOX_ITEM_MAX_KB = int(os.environ.get("NEXA_EDGE_OUTBOX_ITEM_MAX_KB", "64"))
EDGE_OUTBOX_KEEP_DAYS = float(os.environ.get("NEXA_EDGE_OUTBOX_KEEP_DAYS", "30"))
EDGE_RETRY_BASE_S = float(os.environ.get("NEXA_EDGE_RETRY_BASE_S", "5"))
EDGE_RETRY_MAX_S = float(os.environ.get("NEXA_EDGE_RETRY_MAX_S", "900"))
# Shared by outbox sends and package downloads; 0 = unlimited.
EDGE_SYNC_MAX_KBPS = float(os.environ.get("NEXA_EDGE_SYNC_MAX_KBPS", "0"))
# School identity (NEXA-M5-005): the key the school's LMS signs assertions with, and the LMS
# sites allowed to issue them (comma-separated "moodle:<url>"; empty = any holder of the key).
EDGE_ASSERTION_KEY = os.environ.get("NEXA_ASSERTION_KEY", "")
EDGE_ASSERTION_ISSUERS = {x.strip() for x in os.environ.get("NEXA_ASSERTION_ISSUERS", "").split(",") if x.strip()}
# Re-embed a package's documents with the school server's own model when that
# model computes vectors differently from the core's (another Ollama version).
EDGE_REEMBED = os.environ.get("NEXA_EDGE_REEMBED", "true").lower() == "true"

# Correct misspelt subject words against the curriculum's vocabulary (spelling.py).
SPELLING = os.environ.get("NEXA_SPELLING", "true").lower() == "true"
SPELL_MIN_LEN = int(os.environ.get("NEXA_SPELL_MIN_LEN", "5"))
SPELL_MIN_FREQ = int(os.environ.get("NEXA_SPELL_MIN_FREQ", "2"))

# Answer "what are the topics in Grade 11 Biology?" from the stored syllabus
# structure (outline.py) instead of a few searched passages.
CURRICULUM_OUTLINE = os.environ.get("NEXA_CURRICULUM_OUTLINE", "true").lower() == "true"
# NEXA-M4-004: a question that names a grade is answered only from that grade's material, and a
# question whose assumption the passages contradict is corrected rather than refused.
GRADE_GUARD = os.environ.get("NEXA_GRADE_GUARD", "true").lower() == "true"
PREMISE_CORRECTION = os.environ.get("NEXA_PREMISE_CORRECTION", "true").lower() == "true"
# Science checks on generated answers (v1.shared.science_checks; NEXA-M4-007 root cause): a known base
# listed as an acid, a Punnett square or ratio that does not match its cross. One rewrite, then removal.
SCIENCE_CHECKS = os.environ.get("NEXA_SCIENCE_CHECKS", "on").lower() not in ("0", "off", "false", "no")

# General-knowledge answers when the curriculum has no evidence (general.py):
# off (strict refusal), llm (the general model) or web (web search, then the
# model over the results, falling back to llm). Always labelled as not from the
# approved curriculum, never as grounded.
GENERAL_ANSWERS = os.environ.get("NEXA_GENERAL_ANSWERS", "llm").lower()
if GENERAL_ANSWERS not in ("off", "llm", "web"):
    raise ValueError("NEXA_GENERAL_ANSWERS must be off, llm or web")
# Whether a general answer's text starts with the "Not from your approved
# curriculum materials" label. hidden (owner decision 2026-11-15): the answer
# reads naturally; status 'general', source_kind and general.label in the
# response still mark it, for clients and audit. shown: the label is prefixed.
GENERAL_LABEL = os.environ.get("NEXA_GENERAL_LABEL", "hidden").lower()
if GENERAL_LABEL not in ("hidden", "shown"):
    raise ValueError("NEXA_GENERAL_LABEL must be hidden or shown")
# Roles that may get general answers; "*" = everyone.
GENERAL_ROLES = frozenset(r.strip() for r in os.environ.get("NEXA_GENERAL_ROLES", "*").split(",") if r.strip())
# Model Gateway logical model for general answers; the answer model is the fallback.
GENERAL_MODEL = os.environ.get("NEXA_GENERAL_MODEL", "nexa-general")
GENERAL_TEMPERATURE = float(os.environ.get("NEXA_GENERAL_TEMPERATURE", "0.3"))
# Web search for mode "web": wikipedia (no key), tavily (key) or searxng (self-hosted URL).
WEB_SEARCH_PROVIDER = os.environ.get("NEXA_WEB_SEARCH_PROVIDER", "wikipedia").lower()
WEB_SEARCH_URL = os.environ.get("NEXA_WEB_SEARCH_URL", "")
WEB_SEARCH_API_KEY = os.environ.get("NEXA_WEB_SEARCH_API_KEY", "")
WEB_SEARCH_RESULTS = int(os.environ.get("NEXA_WEB_SEARCH_RESULTS", "4"))
WEB_SEARCH_TIMEOUT = float(os.environ.get("NEXA_WEB_SEARCH_TIMEOUT", "10"))

# ---- M2-007 LMS synchronisation ----

# Events per sync request, and how often failed retryable events are retried
# by the service itself (0 disables; the LMS also resends).
LMS_MAX_BATCH = int(os.environ.get("NEXA_LMS_MAX_BATCH", "100"))
LMS_RETRY_INTERVAL_S = int(os.environ.get("NEXA_LMS_RETRY_INTERVAL", "300"))
LMS_MAX_ATTEMPTS = int(os.environ.get("NEXA_LMS_MAX_ATTEMPTS", "5"))

# ---- M2 ingestion (NEXA-M2-002) ----

# Where the source registry, jobs and chunks are kept. sqlite:///path for DEV
# and single-host QA, memory for tests. PostgreSQL per ADR-0002 uses the DDL in
# v1/knowledge/migrations and lands with the pgvector retrieval step.
REGISTRY_URL = os.environ.get("NEXA_KNOWLEDGE_REGISTRY", "memory")

# Content-addressed store for original files, so a failed job can be retried
# without re-uploading. Empty means keep originals in memory (tests only).
BLOB_DIR = os.environ.get("NEXA_KNOWLEDGE_BLOB_DIR", "")

# Upload limits.
MAX_FILE_BYTES = int(os.environ.get("NEXA_KNOWLEDGE_MAX_FILE_MB", "60")) * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = int(os.environ.get("NEXA_KNOWLEDGE_MAX_UNZIPPED_MB", "400")) * 1024 * 1024
MAX_ZIP_ENTRIES = int(os.environ.get("NEXA_KNOWLEDGE_MAX_ZIP_ENTRIES", "5000"))
MAX_ZIP_RATIO = float(os.environ.get("NEXA_KNOWLEDGE_MAX_ZIP_RATIO", "200"))
MAX_PAGES = int(os.environ.get("NEXA_KNOWLEDGE_MAX_PAGES", "1500"))

# Malware scanning: none or clamav. REQUIRE_AV=true makes a missing or failing
# scanner reject the upload; set it in QA, UAT and PROD.
AV_SCANNER = os.environ.get("NEXA_KNOWLEDGE_AV", "none")
REQUIRE_AV = os.environ.get("NEXA_KNOWLEDGE_REQUIRE_AV", "false").lower() == "true"

# More distinct email addresses than this in one document blocks it as likely
# learner records rather than curriculum content.
MAX_EMAILS_BEFORE_BLOCK = int(os.environ.get("NEXA_KNOWLEDGE_MAX_EMAILS", "10"))

# OCR (tesseract). Pages with fewer native characters than OCR_MIN_CHARS are
# OCRed. Pages below OCR_LOW_CONFIDENCE mean word confidence are flagged.
OCR_ENABLED = os.environ.get("NEXA_KNOWLEDGE_OCR", "true").lower() == "true"
OCR_LANG = os.environ.get("NEXA_KNOWLEDGE_OCR_LANG", "eng")
OCR_DPI = int(os.environ.get("NEXA_KNOWLEDGE_OCR_DPI", "300"))
OCR_MIN_CHARS = int(os.environ.get("NEXA_KNOWLEDGE_OCR_MIN_CHARS", "60"))
OCR_LOW_CONFIDENCE = float(os.environ.get("NEXA_KNOWLEDGE_OCR_LOW_CONF", "70"))
OCR_TIMEOUT_S = int(os.environ.get("NEXA_KNOWLEDGE_OCR_TIMEOUT", "120"))

# Direct image uploads (PNG, JPEG, TIFF) hand untrusted bytes to Pillow's
# decoders. Pillow below 13.0.0 has open decoder advisories and Pillow 13 needs
# Python 3.11+, so image uploads are refused on older Pillow unless this is set
# to "force". PDF pages are rendered by pdfium, not decoded by Pillow, and are
# unaffected.
IMAGE_UPLOADS = os.environ.get("NEXA_KNOWLEDGE_IMAGE_UPLOADS", "auto")

# Re-embed every active, approved source into the active index at startup.
# Needed only with the in-memory store; pgvector keeps vectors across restarts.
REINDEX_ON_START = os.environ.get("NEXA_KNOWLEDGE_REINDEX_ON_START", "false").lower() == "true"

# Retries for a failed job before it is parked for an operator.
MAX_JOB_ATTEMPTS = int(os.environ.get("NEXA_KNOWLEDGE_MAX_ATTEMPTS", "3"))

# Bind address for this service.
BIND_HOST = os.environ.get("NEXA_KNOWLEDGE_HOST", "127.0.0.1")
BIND_PORT = int(os.environ.get("NEXA_KNOWLEDGE_PORT", "8103"))
