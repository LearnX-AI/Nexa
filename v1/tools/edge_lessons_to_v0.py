"""Load the LMS lessons of a school's approved edge package into the school's
v0 chat, so the LMS widget's chat cites the school's lessons as the core does.

The school chat (v0) keeps its own index: the national curriculum PDFs only.
The edge package on the same node (NEXA-M5-003) already holds the school's
approved content, built and signed by the core: national material and that
school's own lessons, never another school's or restricted material. This
tool takes the lessons from the installed package, never from the internet or
the LMS, and gives each one to v0's own /ingest-material endpoint, so v0
writes its index itself.

- Only LMS lessons (source_type lms_content by default).
- Only learner material: v0 does not separate student and teacher content, so
  a teacher-only lesson is not loaded unless --include-teacher-only.
- Each lesson is loaded once: what was loaded is recorded in --state, and a
  second run loads only lessons that are new or changed.

Dry run by default: it lists what it would load. Run on the school node:

    sudo python3 /opt/nexa-edge/app/v1/tools/edge_lessons_to_v0.py            # list
    sudo python3 /opt/nexa-edge/app/v1/tools/edge_lessons_to_v0.py --apply    # load

Standard library only, so it runs with the system python.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sqlite3
import sys
import urllib.request
import uuid
import zipfile
from typing import Any, Optional
from xml.sax.saxutils import escape

SKIP_ACCESS = {"teacher_only", "restricted"}


def read_env(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip().removeprefix("export ").strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def package_db(home: str) -> str:
    with open(os.path.join(home, "current")) as fh:
        v = fh.read().strip()
    return os.path.join(home, "packages", f"v{v}", "knowledge.sqlite")


def _order(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reading order: follow next_chunk_id links where the package has them,
    otherwise by page, then by id."""
    by_id = {c["chunk_id"]: c for c in chunks}
    nxt = {c["chunk_id"]: c["md"].get("next_chunk_id") for c in chunks}
    has_prev = {n for n in nxt.values() if n in by_id}
    heads = [c for c in chunks if c["chunk_id"] not in has_prev]
    if len(heads) == 1:
        out, seen, cur = [], set(), heads[0]["chunk_id"]
        while cur in by_id and cur not in seen:
            seen.add(cur)
            out.append(by_id[cur])
            cur = nxt.get(cur)
        if len(out) == len(chunks):
            return out

    def key(c):
        p = c["md"].get("page_start") or c["md"].get("page") or 0
        try:
            p = int(p)
        except (TypeError, ValueError):
            p = 0
        return (p, c["chunk_id"])
    return sorted(chunks, key=key)


def _grade(md: dict[str, Any]) -> str:
    g = md.get("grade_levels")
    vals = g if isinstance(g, (list, tuple)) else str(g or "").split(",")
    for v in vals:
        m = re.search(r"\d{1,2}", str(v))
        if m:
            return m.group(0)
    return ""


def lessons(db: str, source_types: set[str], include_teacher_only: bool) -> tuple[list[dict[str, Any]], dict[str, int]]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT chunk_id, version_id, text, metadata FROM chunks").fetchall()
    finally:
        con.close()
    groups: dict[str, list[dict[str, Any]]] = {}
    for cid, vid, text, md in rows:
        groups.setdefault(vid, []).append({"chunk_id": cid, "text": text, "md": json.loads(md)})
    out, skipped = [], {}
    for vid, chunks in groups.items():
        md = chunks[0]["md"]
        if md.get("source_type") not in source_types:
            skipped["not a lesson"] = skipped.get("not a lesson", 0) + 1
            continue
        access = {c["md"].get("access_classification", "learner") for c in chunks}
        if access & SKIP_ACCESS and not (include_teacher_only and not access & {"restricted"}):
            skipped["teacher-only or restricted"] = skipped.get("teacher-only or restricted", 0) + 1
            continue
        ordered = _order(chunks)
        out.append({"version_id": vid, "title": md.get("title") or vid, "subject": md.get("subject") or "",
                    "grade": _grade(md), "chunks": len(chunks),
                    "text": "\n\n".join(c["text"].strip() for c in ordered if c["text"].strip())})
    out.sort(key=lambda x: (x["subject"], x["grade"], x["title"]))
    return out, skipped


def docx_bytes(title: str, text: str) -> bytes:
    """A minimal Word file: v0 reads .docx, .pdf and .pptx uploads."""
    paras = [title] + [p for p in re.split(r"\n+", text) if p.strip()]
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(p)}</w:t></w:r></w:p>' for p in paras)
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/'
             'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def safe_name(title: str) -> str:
    return (re.sub(r"[^A-Za-z0-9 ._()-]+", " ", title).strip()[:120] or "lesson") + ".docx"


def ingest(v0: str, token: str, lesson: dict[str, Any], timeout: float = 300) -> dict[str, Any]:
    b = uuid.uuid4().hex
    parts = []
    for k, v in (("course", lesson["title"]), ("subject", lesson["subject"]),
                 ("grade", lesson["grade"]), ("token", token)):
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append((f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{safe_name(lesson["title"])}"\r\n'
                  "Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n").encode()
                 + docx_bytes(lesson["title"], lesson["text"]) + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    req = urllib.request.Request(f"{v0.rstrip('/')}/ingest-material", data=b"".join(parts), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def fingerprint(lesson: dict[str, Any]) -> str:
    import hashlib
    return hashlib.sha256(lesson["text"].encode()).hexdigest()[:16]


def load_state(path: str) -> dict[str, Any]:
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--home", default="/var/lib/nexa-edge")
    ap.add_argument("--v0", default="http://127.0.0.1:8000")
    ap.add_argument("--env", default="/etc/nexa-v0/v0.env")
    ap.add_argument("--state", default="/var/lib/nexa-v0/edge-lessons-loaded.json")
    ap.add_argument("--source-type", action="append", default=None)
    ap.add_argument("--include-teacher-only", action="store_true")
    ap.add_argument("--apply", action="store_true", help="load (default: only list)")
    a = ap.parse_args(argv)

    found, skipped = lessons(package_db(a.home), set(a.source_type or ["lms_content"]), a.include_teacher_only)
    state = load_state(a.state)
    todo = [x for x in found if state.get(x["version_id"], {}).get("fingerprint") != fingerprint(x)]
    print(f"package lessons: {len(found)} to consider, {len(todo)} new or changed, "
          f"{len(found) - len(todo)} already loaded; skipped sources: {skipped or 'none'}")
    for x in found:
        mark = "load" if x in todo else "done"
        print(f"  [{mark}] {x['subject'] or '-':10} G{x['grade'] or '?':3} {x['chunks']:3} chunks  {x['title']}")
    if not a.apply:
        print("dry run: nothing loaded. Add --apply to load.")
        return 0
    token = read_env(a.env).get("NEXA_INGEST_TOKEN", "")
    failed = 0
    for x in todo:
        try:
            r = ingest(a.v0, token, x)
            ok = r.get("status") == "ok"
        except Exception as exc:  # report and continue with the next lesson
            r, ok = {"error": f"{type(exc).__name__}: {exc}"}, False
        print(f"  {'OK ' if ok else 'ERR'} {x['title']}: {r.get('chunks', r)}")
        if ok:
            state[x["version_id"]] = {"title": x["title"], "fingerprint": fingerprint(x), "chunks": r.get("chunks")}
            tmp = a.state + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(state, fh, indent=1, sort_keys=True)
            os.replace(tmp, a.state)
        else:
            failed += 1
    print(f"loaded {len(todo) - failed}, failed {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
