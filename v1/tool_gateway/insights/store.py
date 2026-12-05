"""The governed insights store (NEXA-M4-008).

Holds only what a data steward has loaded and named an approver for:

- datasets:  approved aggregate datasets, validated against rules.json on load
             (no learner-level fields, no personal data, aggregates only);
- query_log: every query: who, which school, the datasets (with digests) it
             read, the transformations applied and a digest of the output.

A report for national reporting is a leader-approved workflow run, kept by
the Agent Runtime with its findings, data sources and approver.

SQLite at NEXA_INSIGHTS_DB (default ~/.nexa/insights.sqlite).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Optional

from . import InsightsError, rules

PERIOD = re.compile(r"^\d{4}(-(T|S|Q)[1-4])?$")
DATASET_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{2,79}$")
REQUIRED_META = ("id", "school_id", "kind", "period", "source", "approved_by", "approved_at")

_lock = threading.Lock()
_conn: dict[str, sqlite3.Connection] = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
  id TEXT PRIMARY KEY, school_id TEXT NOT NULL, kind TEXT NOT NULL, period TEXT NOT NULL,
  title TEXT, source TEXT NOT NULL, approved_by TEXT NOT NULL, approved_at TEXT NOT NULL,
  synthetic INTEGER NOT NULL DEFAULT 0, notes TEXT, loaded_by TEXT NOT NULL, loaded_at REAL NOT NULL,
  digest TEXT NOT NULL, rows TEXT NOT NULL, n_rows INTEGER NOT NULL, small_cells INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS datasets_school ON datasets (school_id, kind, period);
CREATE TABLE IF NOT EXISTS query_log (
  id TEXT PRIMARY KEY, at REAL NOT NULL, principal TEXT NOT NULL, roles TEXT NOT NULL, school_id TEXT,
  analysis TEXT NOT NULL, filters TEXT NOT NULL, decision TEXT NOT NULL, reason TEXT,
  datasets TEXT NOT NULL, rules_version TEXT NOT NULL, transformations TEXT NOT NULL,
  output_digest TEXT, run_id TEXT);
"""


def db_path() -> str:
    return os.environ.get("NEXA_INSIGHTS_DB") or os.path.expanduser("~/.nexa/insights.sqlite")


def db() -> sqlite3.Connection:
    path = db_path()
    with _lock:
        c = _conn.get(path)
        if c is None:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.executescript(SCHEMA)
            _conn[path] = c
        return c


def reset_cache() -> None:
    """Forget open connections (tests point NEXA_INSIGHTS_DB elsewhere)."""
    with _lock:
        for c in _conn.values():
            c.close()
        _conn.clear()


def digest(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ---------------------------------------------------------------- validation

def _personal(value: str) -> Optional[str]:
    for p in rules()["personal_data_patterns"]:
        if re.search(p, value):
            return p
    return None


def _learner_field(name: str) -> bool:
    n = name.lower()
    return any(f in n for f in rules()["learner_level_fields"])


def validate(doc: Any) -> dict[str, Any]:
    """A dataset document checked against the rules, or InsightsError listing
    every reason it is refused. Small cells are kept (totals stay correct) but
    counted: they are never shown on their own."""
    r = rules()
    problems: list[str] = []
    if not isinstance(doc, dict) or set(doc) - {"dataset", "rows"} or "dataset" not in doc or "rows" not in doc:
        raise InsightsError("a dataset file is a JSON object with exactly two keys: dataset and rows")
    meta, rows = doc["dataset"], doc["rows"]
    if not isinstance(meta, dict):
        raise InsightsError("dataset is an object of descriptive fields")
    extra = set(meta) - set(r["dataset_fields"])
    if extra:
        problems.append(f"unknown dataset fields {sorted(extra)} (allowed: {', '.join(r['dataset_fields'])})")
    for f in REQUIRED_META:
        if not str(meta.get(f) or "").strip():
            problems.append(f"dataset.{f} is required" + (" (who approved this dataset for NEXA)" if f == "approved_by" else ""))
    kind = meta.get("kind")
    spec = r["kinds"].get(kind)
    if kind and not spec:
        problems.append(f"dataset.kind {kind!r} is not one of {', '.join(r['kinds'])}")
    if meta.get("id") and not DATASET_ID.match(str(meta["id"])):
        problems.append("dataset.id is lower case letters, digits, '.', '_' or '-' (3 to 80)")
    if meta.get("period") and not PERIOD.match(str(meta["period"])):
        problems.append("dataset.period is a year, or a year and term: 2026, 2026-T3, 2026-S1")
    for k, v in meta.items():
        if isinstance(v, str) and _personal(v) and k != "approved_at":
            problems.append(f"dataset.{k} contains contact details or an identifier")
    if not isinstance(rows, list) or not rows:
        problems.append("rows is a non-empty list of aggregate rows")
        rows = []
    if len(rows) > 5000:
        problems.append("at most 5000 rows per dataset")
    clean: list[dict[str, Any]] = []
    seen: set = set()
    small = 0
    if spec:
        allowed = set(spec["keys"]) | set(spec["measures"])
        group = spec.get("group_measure", "learners")
        for i, row in enumerate(rows[:5000]):
            where = f"row {i + 1}"
            if not isinstance(row, dict):
                problems.append(f"{where} is not an object")
                continue
            for k in row:
                if _learner_field(k) and k not in allowed:
                    problems.append(f"{where}: field {k!r} is learner- or staff-level data: NEXA takes aggregates only")
                elif k not in allowed:
                    problems.append(f"{where}: unknown field {k!r} (allowed for {kind}: {', '.join(sorted(allowed))})")
            for k in spec["required"]:
                if row.get(k) in (None, ""):
                    problems.append(f"{where}: {k} is required")
            out: dict[str, Any] = {}
            for k in spec["keys"]:
                v = row.get(k)
                if v is None:
                    continue
                if k == "grade":
                    if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 12:
                        problems.append(f"{where}: grade is a whole number from 1 to 12")
                        continue
                else:
                    v = re.sub(r"\s+", " ", str(v)).strip()
                    if not v or len(v) > 60:
                        problems.append(f"{where}: {k} is 1 to 60 characters")
                        continue
                    if _personal(v):
                        problems.append(f"{where}: {k} contains contact details or an identifier")
                        continue
                out[k] = v
            for k, how in spec["measures"].items():
                v = row.get(k)
                if v is None:
                    continue
                if how == "count":
                    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                        problems.append(f"{where}: {k} is a whole number of 0 or more")
                        continue
                elif how == "mean":
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
                        problems.append(f"{where}: {k} is a mean score from 0 to 100")
                        continue
                    v = float(v)
                elif how == "flag":
                    if not isinstance(v, bool):
                        problems.append(f"{where}: {k} is true or false")
                        continue
                out[k] = v
            if kind == "outcome_results" and isinstance(out.get("met"), int) and isinstance(out.get("learners"), int) \
                    and out["met"] > out["learners"]:
                problems.append(f"{where}: met ({out['met']}) is more than learners ({out['learners']})")
            key = tuple(out.get(k) for k in spec["keys"])
            if key in seen:
                problems.append(f"{where}: a second row for {dict(zip(spec['keys'], key))}")
            seen.add(key)
            if isinstance(out.get(group), int) and out[group] < r["min_group"]:
                small += 1
            clean.append(out)
    if problems:
        more = f" (and {len(problems) - 12} more)" if len(problems) > 12 else ""
        raise InsightsError("dataset refused: " + "; ".join(problems[:12]) + more)
    m = {k: (str(meta[k]).strip() if k != "synthetic" else bool(meta[k])) for k in meta}
    return {"meta": m, "rows": clean, "small_cells": small}


# ---------------------------------------------------------------- datasets

def load(doc: Any, loaded_by: str, replace: bool = False) -> dict[str, Any]:
    v = validate(doc)
    m, rows = v["meta"], v["rows"]
    d = digest({"dataset": m, "rows": rows})
    c = db()
    if c.execute("SELECT 1 FROM datasets WHERE id = ?", (m["id"],)).fetchone() and not replace:
        raise InsightsError(f"dataset {m['id']} is already loaded (use replace to load a corrected version)")
    c.execute("INSERT OR REPLACE INTO datasets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (m["id"], m["school_id"], m["kind"], m["period"], m.get("title"), m["source"], m["approved_by"],
               m["approved_at"], 1 if m.get("synthetic") else 0, m.get("notes"), loaded_by, time.time(), d,
               json.dumps(rows), len(rows), v["small_cells"]))
    log(principal=loaded_by, roles=["data_steward"], school_id=m["school_id"], analysis="load",
        filters={"dataset": m["id"], "replace": replace}, decision="allow", reason=None,
        datasets=[{"id": m["id"], "digest": d}],
        transformations=[f"validated {len(rows)} rows against rules {rules()['rules_version']}",
                         f"{v['small_cells']} small cells kept for totals, never shown alone"], output=None)
    return {"id": m["id"], "digest": d, "rows": len(rows), "small_cells": v["small_cells"]}


def remove(dataset_id: str, by: str) -> bool:
    row = db().execute("SELECT school_id, digest FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
    if not row:
        return False
    db().execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
    log(principal=by, roles=["data_steward"], school_id=row["school_id"], analysis="remove",
        filters={"dataset": dataset_id}, decision="allow", reason=None,
        datasets=[{"id": dataset_id, "digest": row["digest"]}], transformations=["removed"], output=None)
    return True


def datasets_for(school_id: str, kinds: tuple[str, ...]) -> list[dict[str, Any]]:
    """The approved datasets of one school (never another school's)."""
    q = ",".join("?" * len(kinds))
    out = []
    for r in db().execute(f"SELECT * FROM datasets WHERE school_id = ? AND kind IN ({q}) ORDER BY period, id",
                          (school_id, *kinds)):
        d = dict(r)
        d["rows"] = json.loads(d["rows"])
        out.append(d)
    return out


def list_datasets(school_id: Optional[str] = None) -> list[dict[str, Any]]:
    sql = "SELECT id, school_id, kind, period, title, source, approved_by, approved_at, synthetic, " \
          "loaded_by, loaded_at, digest, n_rows, small_cells FROM datasets"
    args: tuple = ()
    if school_id:
        sql, args = sql + " WHERE school_id = ?", (school_id,)
    return [dict(r) for r in db().execute(sql + " ORDER BY school_id, period, id", args)]


# ---------------------------------------------------------------- log and exports

def log(*, principal: str, roles, school_id: Optional[str], analysis: str, filters: dict, decision: str,
        reason: Optional[str], datasets: list, transformations: list, output: Any, run_id: Optional[str] = None) -> str:
    lid = "iq_" + uuid.uuid4().hex[:16]
    db().execute("INSERT INTO query_log VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (lid, time.time(), principal, json.dumps(list(roles)), school_id, analysis,
                  json.dumps(filters, sort_keys=True), decision, reason, json.dumps(datasets),
                  rules()["rules_version"], json.dumps(transformations),
                  digest(output) if output is not None else None, run_id))
    return lid


def read_log(school_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    sql, args = "SELECT * FROM query_log", ()
    if school_id:
        sql, args = sql + " WHERE school_id = ?", (school_id,)
    rows = db().execute(sql + " ORDER BY at DESC LIMIT ?", (*args, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("roles", "filters", "datasets", "transformations"):
            d[k] = json.loads(d[k])
        out.append(d)
    return out
