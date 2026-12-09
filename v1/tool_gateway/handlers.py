"""Tool implementations behind the contracts (NEXA-M3-004).

builtin handlers run inside the gateway; http handlers use a connector. A
handler receives the validated arguments and a Call (the user, the scopes
granted, a connection), and returns a JSON-safe result with a short "text".
MCP tools need no handler: the gateway calls the bound MCP tool.
"""
from __future__ import annotations

import ast
import collections
import json
import math
import operator
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, getcontext
from fractions import Fraction
from typing import Any, Awaitable, Callable, Optional

from v1.identity.principal import Principal

from .connectors import Connection, ConnectorError


@dataclass
class Call:
    principal: Principal
    scopes: list[str]
    connection: Optional[Connection]
    trace_id: Optional[str]


class HandlerError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code, self.detail = status_code, detail
        super().__init__(detail)


Handler = Callable[[dict[str, Any], Call], Awaitable[dict[str, Any]]]
HANDLERS: dict[str, Handler] = {}


def handler(name: str):
    def deco(fn):
        HANDLERS[name] = fn
        return fn
    return deco


# ---------------------------------------------------------------- calculator

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod}
_FUN = {"sqrt", "abs", "round"}
MAX_EXPONENT = 200
MAX_DIGITS = 400


def evaluate(expr: str) -> Fraction | float:
    """Exact arithmetic on rationals: + - * / ^ (or **) % ( ), sqrt, abs, round.
    A percentage like 15% means 15/100. Nothing else is evaluated."""
    text = expr.replace("×", "*").replace("÷", "/").replace("^", "**").replace(",", "")
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", text)
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        raise HandlerError(422, "not an arithmetic expression") from None

    def ev(n) -> Fraction | float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return Fraction(str(n.value))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow):
                if not (isinstance(b, Fraction) and b.denominator == 1) or abs(b) > MAX_EXPONENT:
                    raise HandlerError(422, f"exponents must be whole numbers up to {MAX_EXPONENT}")
            if isinstance(n.op, (ast.Div, ast.Mod)) and b == 0:
                raise HandlerError(422, "division by zero")
            out = _BIN[type(n.op)](a, b)
            if isinstance(out, Fraction) and max(len(str(out.numerator)), len(str(out.denominator))) > MAX_DIGITS:
                raise HandlerError(422, "the result is too large")
            return out
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUN and len(n.args) == 1 \
                and not n.keywords:
            v = ev(n.args[0])
            if n.func.id == "abs":
                return abs(v)
            if n.func.id == "round":
                return Fraction(round(v))
            if v < 0:
                raise HandlerError(422, "square root of a negative number")
            r = math.isqrt(int(v)) if isinstance(v, Fraction) and v.denominator == 1 else None
            if r is not None and r * r == v:
                return Fraction(r)
            return math.sqrt(float(v))
        raise HandlerError(422, "only numbers, + - * / ^ % ( ), sqrt, abs and round are allowed")
    return ev(tree)


def _fmt(v: Fraction | float) -> dict[str, Any]:
    getcontext().prec = 28
    if isinstance(v, float):
        return {"exact": None, "decimal": repr(round(v, 12)), "is_exact": False}
    dec = Decimal(v.numerator) / Decimal(v.denominator)
    dec_s = format(dec.normalize(), "f") if dec == dec.to_integral() else str(round(dec, 12)).rstrip("0").rstrip(".")
    exact = str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"
    return {"exact": exact, "decimal": dec_s, "is_exact": True}


@handler("calculator")
async def calculator(args: dict[str, Any], call: Call) -> dict[str, Any]:
    out = _fmt(evaluate(args["expression"]))
    if not out["is_exact"]:
        text = f"{args['expression']} ≈ {out['decimal']}"
    elif out["exact"] == out["decimal"]:
        text = f"{args['expression']} = {out['exact']}"
    else:
        text = f"{args['expression']} = {out['exact']} = {out['decimal']}"
    return {"expression": args["expression"], **out, "text": text}


@handler("current_time")
async def current_time(args: dict[str, Any], call: Call) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {"utc": now, "text": now}


# ---------------------------------------------------------------- Knowledge Service

def _citations(body: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for c in (body.get("citations") or [])[:12]:
        if isinstance(c, dict):
            p = c.get("provenance") or {}
            out.append({"marker": c.get("marker"), "used": c.get("used"), "title": p.get("title"),
                        "page": p.get("page_label") or p.get("page_start"), "chunk_id": p.get("chunk_id")})
    return out


async def _answer(call: Call, body: dict[str, Any]) -> dict[str, Any]:
    try:
        status, data = await call.connection.request("POST", "/v1/knowledge/answer", json_body=body)
    except ConnectorError:
        raise
    if status != 200:
        raise HandlerError(502 if status >= 500 else status,
                           f"knowledge service answered {status}: {str(data.get('detail', ''))[:200]}")
    return {"status": data.get("status"), "answer": data.get("answer", ""), "confidence": data.get("confidence"),
            "citations": _citations(data), "evidence": (data.get("evidence") or {}).get("level"),
            "text": data.get("answer", "")}


@handler("knowledge_answer")
async def knowledge_answer(args: dict[str, Any], call: Call) -> dict[str, Any]:
    audience = args.get("audience")
    if audience == "teacher" and "curriculum.teacher" not in call.scopes:
        raise HandlerError(403, "teacher material needs the curriculum.teacher scope")
    body = {"question": args["question"], "general": bool(args.get("general", False))}
    if audience:
        body["audience"] = audience
    return await _answer(call, body)


@handler("course_outline")
async def course_outline(args: dict[str, Any], call: Call) -> dict[str, Any]:
    grade = f"Grade {args['grade']} " if args.get("grade") else ""
    term = f" for Term {args['term']}" if args.get("term") else ""
    q = f"What are the topics in {grade}{args['subject']}{term}?"
    body = {"question": q, "general": False}
    if "curriculum.teacher" in call.scopes:
        body["audience"] = "teacher"
    return await _answer(call, body) | {"asked": q}


# ---------------------------------------------------------------- teaching documents (NEXA-M4-003)

_KINDS = {"lesson_plan": "Lesson plan", "differentiation": "Differentiated lesson", "quiz": "Quiz with answer key",
          "rubric": "Assessment rubric", "resources": "Teaching resources", "alignment": "Curriculum alignment check",
          "student_support": "Student support suggestions",
          # NEXA-M4-005 Assessment & Feedback
          "questions": "Formative questions with answer guide", "assessment": "Formative assessment draft",
          "answer_guide": "Answer guide and rubric suggestions", "feedback": "Feedback explanation",
          "align": "Assessment alignment to curriculum outcomes",
          # NEXA-M4-007 Content & Media
          "lesson_text": "Lesson-support text", "diagram": "Diagram with teacher notes",
          "image": "Image request with teacher notes", "brief": "Curriculum content brief"}
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])(?:\+?675[ -]?)?7\d{3}[ -]?\d{4}(?![\w])")
# Public service numbers the Teaching Intelligence Policy names (a test keeps
# this equal to the policy's public_contacts): not personal data.
PUBLIC_NUMBERS = {"71508000"}


_OUTCOME_TAG = re.compile(r"\(Outcome:\s*([^)]*)\)", re.I)
_TAG_CODE = re.compile(r"\b\d+\.\d+\.\d+[a-z]?\b")
_TAG_MARK = re.compile(r"\[S\d+\]")


def check_outcome_tags(body: str, outcomes: str) -> tuple[str, int]:
    """Every (Outcome: …) tag in a draft holds only codes the curriculum mapping
    offered (NEXA-M4-005). Source markers written inside a tag move after it; a
    tag with no such code becomes (Outcome: for teacher review). Returns the
    body and the number of tags changed."""
    allowed = set(_TAG_CODE.findall(outcomes or ""))
    changed = 0

    def fix(m: re.Match) -> str:
        nonlocal changed
        inner = m.group(1)
        marks = _TAG_MARK.findall(inner)
        codes = [c for c in dict.fromkeys(_TAG_CODE.findall(inner)) if c in allowed]
        if "review" in inner.lower() and not _TAG_CODE.findall(inner):
            new = "(Outcome: for teacher review)"
        elif codes:
            new = f"(Outcome: {', '.join(codes)})"
        else:
            new = "(Outcome: for teacher review)"
        new += "".join(f" {x}" for x in marks)
        if new != m.group(0):
            changed += 1
        return new
    return _OUTCOME_TAG.sub(fix, body), changed


UNCITED_FLAG = "_No curriculum source is cited in this section: check it against the sources before use._"
# (an official outcome code from the curriculum mapping also links a section to the curriculum)
_SECTION_END = ("## Generated media", "## Curriculum mapping")


_STOP = set("""about above after again also among an and any are because been before being between both but can
cannot could does doing down during each from further have having here how into its itself just more most
must not now only other ought our out over own same should some such than that the their them then there
these they this those through under until very was were what when where which while who whom why will with
would your you yours what students student grade lesson section question questions answer answers teacher
teachers example examples explain describe using used use make made show shows each one two three""".split())


def _words(t: str) -> set[str]:
    ws = re.findall(r"[a-z0-9]+", re.sub(r"\[S\d+\]", " ", (t or "").lower()))
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in ws if len(w) > 3 and w not in _STOP}


def _match_source(text: str, sources: str, outcomes: str) -> str | None:
    """A curriculum passage or official outcome this section's wording clearly
    comes from: at least five shared content words, and at least a quarter of the
    section's own. Returns the visible line naming it, or None."""
    sec = _words(text)
    if len(sec) < 4:
        return None
    best, line = 0, None
    for cand in (sources or "").splitlines():
        marks = list(dict.fromkeys(re.findall(r"\[(S\d+)\]", cand)))
        n = len(sec & _words(cand))
        if marks and n > best:
            best, line = n, ("Source matched by NEXA: " + ", ".join(f"[{m}]" for m in marks)
                             + ". The wording of this section matches this curriculum passage: check it.")
    for cand in (outcomes or "").splitlines():
        code = _TAG_CODE.search(cand)
        n = len(sec & _words(cand))
        if code and n > best:
            best, line = n, (f"Official outcome matched by NEXA: {code.group(0)}. The wording of this section "
                             "matches this outcome: check it.")
    strong = (best >= 5 and best >= len(sec) / 4) or (best >= 4 and best >= len(sec) / 2)
    return f"_{line}_" if line and strong else None


def match_and_flag_sections(body: str, codes: frozenset = frozenset(), sources: str = "",
                            outcomes: str = "") -> tuple[str, list[str], list[str]]:
    """Every ## section of the generated part without a source marker or an
    official outcome code: NEXA first looks for the curriculum passage or
    outcome its wording clearly comes from, and names it in a visible line
    ("matched by NEXA"); a section with no clear match is flagged for the
    teacher. Returns the body, the flagged headings and the matched headings."""
    cut = min([i for i in (body.find("\n" + e) for e in _SECTION_END) if i >= 0] or [len(body)])
    head, tail = body[:cut], body[cut:]
    flagged, matched, out = [], [], []
    for part in re.split(r"(?m)^(?=## )", head):
        m = re.match(r"## (.+)", part)
        text = part[m.end():] if m else ""
        linked = _TAG_MARK.search(part) or (codes and set(_TAG_CODE.findall(part)) & codes)
        if m and re.search(r"\w", re.sub(r"(?m)^#+ .*$", "", text)) and not linked:
            found = _match_source(text, sources, outcomes)
            if found:
                matched.append(m.group(1).strip())
                part = part.rstrip("\n") + "\n\n" + found + "\n\n"
            else:
                flagged.append(m.group(1).strip())
                part = part.rstrip("\n") + "\n\n" + UNCITED_FLAG + "\n\n"
        out.append(part)
    return "".join(out) + tail, flagged, matched


def flag_uncited_sections(body: str, codes: frozenset = frozenset()) -> tuple[str, list[str]]:
    """Every ## section of the generated part (### subsections belong to their
    section) linked to the curriculum by neither a [S…] source marker nor one
    of the mapping's official outcome codes gets a visible flag for the teacher.
    The media record and the curriculum mapping that follow are not generated
    text and are left alone. Returns the body and the flagged headings."""
    cut = min([i for i in (body.find("\n" + e) for e in _SECTION_END) if i >= 0] or [len(body)])
    head, tail = body[:cut], body[cut:]
    parts = re.split(r"(?m)^(?=## )", head)
    flagged, out = [], []
    for part in parts:
        m = re.match(r"## (.+)", part)
        text = part[m.end():] if m else ""
        linked = _TAG_MARK.search(part) or (codes and set(_TAG_CODE.findall(part)) & codes)
        if m and re.search(r"\w", re.sub(r"(?m)^#+ .*$", "", text)) and not linked:
            flagged.append(m.group(1).strip())
            part = part.rstrip("\n") + "\n\n" + UNCITED_FLAG + "\n\n"
        out.append(part)
    return "".join(out) + tail, flagged


# A run keeps each value under 8,000 characters, and the delivered material adds
# an approval note to the document: the document stays under this.
DOC_LIMIT = 7000
_SOURCES_NOTE = "_(Curriculum sources shortened to fit: the full curriculum answer is in this run's lookup step.)_"


def _fit_sources(sources: str, body: str, room: int) -> str:
    """The Curriculum sources section within its room: whole lines, the ones
    carrying a marker the document cites first, in their original order. The
    generated content itself is never cut."""
    if len(sources) <= room:
        return sources
    cited = set(re.findall(r"\[(S\d+)\]", body))
    lines = sources.splitlines()
    rank = sorted(range(len(lines)), key=lambda i: (not set(re.findall(r"\[(S\d+)\]", lines[i])) & cited, i))
    keep, used = set(), len(_SOURCES_NOTE) + 2
    for i in rank:
        if used + len(lines[i]) + 1 > room:
            continue
        keep.add(i)
        used += len(lines[i]) + 1
    return "\n".join([lines[i] for i in sorted(keep)] + ["", _SOURCES_NOTE]).strip()


@handler("teaching_document")
async def teaching_document(args: dict[str, Any], call: Call) -> dict[str, Any]:
    """A teacher-approved draft as a document with its sources and provenance.
    Personal contact details are refused: documents describe students, never
    identify them. Nothing is stored; the caller keeps the document."""
    import hashlib
    body, sources = args["body"].strip(), (args.get("sources") or "").strip()
    phones = [m.group(0) for m in _PHONE.finditer(body)
              if not any(re.sub(r"\D", "", m.group(0)).endswith(n) for n in PUBLIC_NUMBERS)]
    if _EMAIL.search(body) or phones:
        raise HandlerError(422, "the document contains personal contact details; remove them and try again")
    corrected = 0
    if args.get("outcomes") is not None:
        body, corrected = check_outcome_tags(body, args.get("outcomes") or "")
    uncited: list[str] = []
    matched: list[str] = []
    if args.get("cite_sections") == "flag":
        body, uncited, matched = match_and_flag_sections(
            body, frozenset(_TAG_CODE.findall(args.get("outcomes") or "")), sources, args.get("outcomes") or "")
    digest = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    kind = _KINDS[args["kind"]]
    reviewed = (args.get("reviewed_by") or "").strip()
    status = f"reviewed and approved by {reviewed}" if reviewed else "draft for teacher review"
    head = [f"# {args['title'].strip()}", "", f"{kind} · Grade {args['grade'].strip()} · {status}", "", body, ""]
    tail = ["## Provenance", "",
              f"- Drafted by {args.get('agent') or 'NEXA Teacher Assistant'} under "
              f"{args.get('policy') or 'the NEXA Teaching Intelligence Policy'}; AI-assisted.",
              *([f"- Reviewed and approved by: {reviewed}."] if reviewed else []),
              *([f"- Outcome tags checked against the curriculum mapping: {corrected} corrected to "
                 "'for teacher review' or tidied."] if args.get("outcomes") is not None else []),
              *(["- Sections citing the curriculum: every generated section was checked; "
                 + (f"{len(matched)} without a citation matched by NEXA to a curriculum passage or outcome "
                    f"({'; '.join(matched)}); " if matched else "")
                 + (f"{len(uncited)} without a source flagged for the teacher ({'; '.join(uncited)})."
                    if uncited else "all cite a source or an official outcome.")] if args.get("cite_sections") == "flag" else []),
              f"- NEXA run: {args['run_id'].strip()}.",
              f"- Content digest: {digest}.",
              "- The teacher decides how this material is used. NEXA does not mark, rank or make decisions about "
              "students."]
    room = DOC_LIMIT - len("\n".join(head + tail)) - 40
    sources = _fit_sources(sources, body, room) if sources else ""
    lines = head + (["## Curriculum sources", "", sources, ""] if sources else []) + tail
    doc = "\n".join(lines) + "\n"
    return {"document": doc, "digest": digest, "kind": args["kind"], "chars": len(doc), "uncited_sections": uncited,
            "matched_sections": matched,
            "text": f"{kind}, {len(doc)} characters, {digest[:19]}"}


# ---------------------------------------------------------------- curriculum mapping (NEXA-M4-004)

# The Tool Gateway does not import the Knowledge Service; these mirror its
# grade guard (v1/knowledge/curriculum.py) and outcome-code pattern.
_GRADE_NAMED = re.compile(r"\b(?:grade|gr\.?|year|yr\.?)\s*(1[0-2]|[1-9])(?!\d)", re.I)
_OUTCOME = re.compile(r"\b(1[0-2]|[7-9])\.\d{1,2}\.\d{1,2}(?:\.\d{1,2})?[a-z]?\b")
OFFICIAL = ("official_syllabus",)
MAP_TOP_K = 8


def _grades_of(md: dict[str, Any]) -> list[int]:
    g = md.get("grade_levels")
    if isinstance(g, str):
        g = [x for x in re.split(r"[,\s\[\]]+", g) if x]
    out = []
    for x in g or []:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            pass
    return out


def _codes(md: dict[str, Any], text: str) -> list[str]:
    raw = md.get("outcome_codes") or ""
    codes = [c for c in (raw.split(",") if isinstance(raw, str) else raw) if c]
    for m in _OUTCOME.finditer(text or ""):
        if m.group(0) not in codes:
            codes.append(m.group(0))
    return codes


async def _query(call: Call, text: str, filters: dict[str, Any], top_k: int = MAP_TOP_K) -> list[dict[str, Any]]:
    body: dict[str, Any] = {"query": text[:2000], "top_k": top_k}
    if filters:
        body["filters"] = filters
    status, data = await call.connection.request("POST", "/v1/knowledge/query", json_body=body)
    if status != 200:
        raise HandlerError(502 if status >= 500 else status,
                           f"knowledge service answered {status}: {str(data.get('detail', ''))[:200]}")
    return [r for r in (data.get("results") or []) if isinstance(r, dict)]


def _src(r: dict[str, Any]) -> dict[str, Any]:
    md, p = r.get("metadata") or {}, r.get("provenance") or {}
    return {"title": p.get("title") or md.get("title"), "source_type": md.get("source_type"),
            "subject": md.get("subject"), "grades": _grades_of(md), "version_id": p.get("version_id"),
            "citation": r.get("citation") or p.get("citation"), "score": round(float(r.get("score") or 0), 3)}


_GENERIC_HEADING = re.compile(
    r"^(check yourself|activity|activities|summary|review|exercises?|questions?|introduction|key (terms|ideas|points)"
    r"|learning (outcomes?|objectives?)|answers?|glossary|notes?|contents|references|assessment|lesson \d+|page \d+)\b",
    re.I)
_TITLE_NOISE = re.compile(r"[_\s-]*(lesson[_ ]?notes?|lecture[_ ]?notes?|teacher[_ ]?notes?|student[_ ]?notes?|ppt|"
                          r"presentation|slides?|notes?)\s*$", re.I)
_STOP = set("""about above after again against also among another based because been before being below between
both cannot could does doing down during each from further have having here into itself just like many more most
much must only other over same should some such than that their them then there these they this those through under
until very what when where which while will with within without would your what's explain describe state list
identify discuss students learners able know understand learn learning outcome outcomes grade unit topic""".split())
# Source types that speak for the curriculum carry more weight in a vote than lesson material.
_WEIGHT = {"official_syllabus": 1.6, "teacher_guide": 1.4, "student_guide": 1.4}


def _clean_title(t: Optional[str]) -> Optional[str]:
    if not t:
        return None
    t = re.sub(r"\.(docx?|pptx?|pdf|html?)$", "", t, flags=re.I)
    t = re.sub(r"^s\d+_cm\d+_", "", t)
    t = re.sub(r"^\d+(\.\d+)*[_\s]+", "", t)
    for _ in range(2):
        t = _TITLE_NOISE.sub("", t)
    t = re.sub(r"[_]+", " ", t).strip(" -_")
    return t or None


def _topic(md: dict[str, Any]) -> Optional[str]:
    """The topic a passage belongs to: its curriculum position, else its
    lesson's title, else a section heading that is not a generic one."""
    if md.get("topic_title"):
        return md["topic_title"]
    if md.get("source_type") in ("lms_content", "lesson_notes", "teacher_material"):
        t = _clean_title(md.get("title"))
        if t and not _GENERIC_HEADING.match(t):
            return t
    for sp in reversed([x.strip() for x in str(md.get("section_path") or "").split(">") if x.strip()]):
        h = re.sub(r"^\d+[.)]\s*", "", sp)
        if h and not _GENERIC_HEADING.match(h) and len(h) <= 80:
            return h
    return None


def _unit(md: dict[str, Any]) -> Optional[str]:
    return " ".join(x for x in (md.get("module_code"), md.get("module_title")) if x) or md.get("thema") or None


def _stems(text: str) -> set:
    return {w[:5] for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOP}


def _weighted(hits: list[dict[str, Any]], key) -> list[tuple[Any, float]]:
    """(value, share of the vote) best first: each passage votes with its score,
    discounted by rank and weighted by authority."""
    w: dict[Any, float] = collections.defaultdict(float)
    for i, h in enumerate(hits):
        md = h.get("metadata") or {}
        v = key(md)
        if v in (None, ""):
            continue
        w[v] += max(float(h.get("score") or 0), 0.01) / (1 + 0.35 * i) * _WEIGHT.get(md.get("source_type"), 1.0)
    total = sum(w.values()) or 1.0
    return sorted(((v, x / total) for v, x in w.items()), key=lambda kv: -kv[1])


def _statement(text: str, code: str) -> str:
    i = (text or "").find(code)
    if i < 0:
        return ""
    rest = text[i + len(code):].lstrip(" :.-–\t)")
    end = min([p for p in (rest.find("\n"), rest.find(". ")) if p >= 0] or [len(rest)])
    return re.sub(r"\s+", " ", rest[:end]).strip()[:240]


@handler("curriculum_map")
async def curriculum_map(args: dict[str, Any], call: Call) -> dict[str, Any]:
    """Where a question or a piece of teaching content sits in the curriculum:
    grade, subject, unit, topic and official learning outcomes, with the
    sources and a confidence. Never maps to another grade than the one asked
    for or named; takes outcomes only from the official syllabus, only of the
    mapped grade, and only those whose statement matches the text."""
    text = args["text"]
    g = str(args.get("grade") or "").strip()
    asked_grade = int(g) if g.isdigit() else None
    named = [int(x) for x in _GRADE_NAMED.findall(text)]
    grade = asked_grade or (named[0] if named else None)
    subject = str(args.get("subject") or "").strip()
    subject = None if subject.lower() in ("", "any") else subject
    filters: dict[str, Any] = {}
    if grade:
        filters["grades"] = [grade]
    if subject:
        filters["subjects"] = [subject]
    hits = await _query(call, text, filters)
    where = (f"Grade {grade} " if grade else "") + (subject or "")
    if not hits:
        msg = (f"NEXA holds no approved {where.strip() or 'curriculum'} material that matches this. "
               "It is not mapped to another grade or subject.")
        return {"status": "not_covered", "grade": grade, "subject": subject, "unit": None, "topic": None,
                "outcomes": [], "also_grades": [], "confidence": "none", "agreement": 0.0, "sources": [],
                "note": msg, "text": msg}
    top = hits[:6]
    if subject:
        subj, s_agree = subject, 1.0
    else:
        votes = _weighted(top, lambda md: md.get("subject"))
        subj, s_agree = votes[0] if votes else (None, 0.0)
        if s_agree < 0.55:
            cands = [v for v, _ in votes[:3]]
            msg = ("This could belong to more than one subject (" + ", ".join(cands) + "). Say which subject "
                   "and grade it is for.")
            return {"status": "ambiguous", "grade": grade, "subject": None, "candidates": cands, "unit": None,
                    "topic": None, "outcomes": [], "also_grades": [], "confidence": "low",
                    "agreement": round(s_agree, 2), "sources": [_src(h) for h in top], "note": msg, "text": msg}
    in_subj = [h for h in hits if (h.get("metadata") or {}).get("subject") == subj] or top
    also: list[int] = []
    if grade is None:
        gv = _weighted(in_subj[:6], lambda md: (_grades_of(md) or [None])[0])
        grade, g_agree = gv[0] if gv else (None, 0.0)
        also = sorted(v for v, share in gv[1:] if share >= 0.25)
    else:
        g_agree = 1.0
    same = [h for h in in_subj if grade is None or grade in _grades_of(h.get("metadata") or {})] or in_subj
    topic = (_weighted(same[:5], _topic) or [(None, 0)])[0][0]
    unit = (_weighted(same[:5], _unit) or [(None, 0)])[0][0]
    # Outcomes come only from the official syllabus (authority rule R3), of the
    # mapped grade, and only those whose own statement shares words with the
    # text or its topic: a syllabus passage lists many outcomes.
    off_filters = {"source_types": list(OFFICIAL), "subjects": [subj]} | ({"grades": [grade]} if grade else {})
    official = await _query(call, text + (f" {topic}" if topic else ""), off_filters, top_k=5)
    want = _stems(text) | _stems(topic or "")
    found: dict[str, dict[str, Any]] = {}
    listed: list[str] = []
    for h in official:
        body = h.get("text") or ""
        for code in _codes(h.get("metadata") or {}, body):
            if grade and not code.startswith(f"{grade}."):
                continue
            if code not in listed:
                listed.append(code)
            st = _statement(body, code)
            overlap = len(_stems(st) & want)
            if st and overlap and (code not in found or overlap > found[code]["overlap"]):
                found[code] = {"code": code, "statement": st, "overlap": overlap, "source": _src(h)["title"],
                               "citation": _src(h)["citation"]}
    outcomes = sorted(found.values(), key=lambda o: -o["overlap"])[:4]
    for o in outcomes:
        o.pop("overlap", None)
    agreement = round(min(s_agree, g_agree), 2)
    notes = []
    if also:
        notes.append("This topic is also taught in Grade " + ", ".join(str(x) for x in also) + "; give the grade "
                     "to map it to one.")
    if not outcomes:
        notes.append(("The official syllabus passages found list " + ", ".join(listed[:6]) + ", but none of these "
                      "outcome statements matches this text; a curriculum reviewer should choose the outcome.")
                     if listed else
                     "No official syllabus outcome was found for this; the mapping rests on lesson material and "
                     "needs a curriculum reviewer's check.")
    if agreement < 0.6:
        notes.append("The sources found do not all agree on the subject or grade; check the mapping.")
    confidence = "high" if outcomes and agreement >= 0.6 and not also else "low"
    lines = [f"Curriculum mapping ({confidence} confidence)",
             f"- Grade: {grade if grade is not None else 'not determined'}",
             f"- Subject: {subj}",
             f"- Unit: {unit or 'not determined'}",
             f"- Topic: {topic or 'not determined'}",
             "- Official learning outcomes: " + (", ".join(o["code"] for o in outcomes) if outcomes else "none found")]
    if also:
        lines.append("- Also covered in: " + ", ".join(f"Grade {x}" for x in also))
    lines += [f"  - {o['code']}: {o['statement']} ({o['source']})" for o in outcomes]
    lines.append("- Sources: " + "; ".join(f"{s['title']} ({s['source_type']})" for s in
                                           (_src(h) for h in same[:3])))
    lines += [f"- Note: {n}" for n in notes]
    outcomes_text = "\n".join(f"{o['code']}: {o['statement']}" for o in outcomes) or "none found"
    return {"status": "mapped", "grade": grade, "subject": subj, "unit": unit, "topic": topic,
            "outcomes": outcomes, "outcomes_text": outcomes_text, "also_grades": also, "confidence": confidence, "agreement": agreement,
            "sources": [_src(h) for h in same[:5]], "official_sources": [_src(h) for h in official[:3]],
            "note": " ".join(notes) or None, "text": "\n".join(lines)}


# ---------------------------------------------------------------- mathematics (NEXA-M4-006)

@handler("math_engine")
async def math_engine(args: dict[str, Any], call: Call) -> dict[str, Any]:
    """The deterministic math engine on a structured problem the agent wrote.
    The computation runs in a separate process with a time limit."""
    import asyncio

    from .mathengine import engine
    spec = engine.spec_from_text(args["spec"])
    out = await asyncio.to_thread(engine.solve, spec, args.get("problem") or "", args.get("answer") or "",
                                  leak_text=args.get("leak_text") or "")
    out.pop("_raw", None)
    if out["status"] != "solved":
        why = out.get("reason") or "not supported"
        out["text"] = ("NEXA could not compute this: " if out["status"] == "unsupported" else
                       "The problem is not clear: ") + why
    out["spec"] = spec
    return out


# ---------------------------------------------------------------- content and media (NEXA-M4-007)

_MEDIA_TYPE = {"genetic_cross": "genetic cross (Punnett square)", "flow": "flow diagram", "cycle": "cycle diagram", "concept_map": "concept map",
               "number_line": "number line", "bar_chart": "bar chart", "table": "table",
               "function_graph": "function graph"}


def _cross_lines(s: dict[str, Any]) -> list[str]:
    from .media.genetics import summary
    return summary(s["cross"])


def _cross_shown(s: dict[str, Any]) -> list[str]:
    """What a computed cross shows, for the completeness check: every line, with
    the computed ratios replaced by "shown" (they are correct by calculation and
    not for the checker to judge), so it can see that, say, the F2 is drawn."""
    rows = [x.split(":", 1)[0] + ": shown (computed by NEXA)" if ("genotypes" in x or "phenotypes" in x) else x
            for x in _cross_lines(s)]
    # The checker sees text, not the drawing: say that the Punnett square itself is drawn
    # (live 7 Dec: a correct dihybrid cross was refused as "missing a Punnett square").
    return rows + ["Punnett square: drawn by NEXA, with each parent's gametes along its sides and every "
                   "offspring genotype in its cells; the parents' genotypes and phenotypes are shown above it"]


def _diagram_labels(s: dict[str, Any]) -> list[str]:
    t = s["type"]
    if t == "genetic_cross":
        return [f"{x['name'] or 'trait'}: {x['dominant']} (dominant), {x['recessive']} (recessive)"
                for x in s["cross"]["traits"]]
    if t in ("flow", "cycle"):
        return s["steps"]
    if t == "concept_map":
        return [s["centre"], *s["branches"]]
    if t == "bar_chart":
        return [f"{a}: {b:g}" for a, b in zip(s["labels"], s["values"])] + [x for x in (s["x_label"], s["y_label"]) if x]
    if t == "table":
        return [c for c in s["columns"] if c] + [" | ".join(r) for r in s["rows"]]
    if t == "number_line":
        return [f"{p['value']:g}" + (f" ({p['label']})" if p["label"] else "") for p in s["points"]] or [
            f"{s['min']:g} to {s['max']:g}"]
    return [f"y = {s['expression']}", f"x from {s['x_min']:g} to {s['x_max']:g}"]


_SENT = re.compile(r"(?<=[.!?\]])\s+(?=[A-Z0-9\"'(])")


def _passages(answer: str) -> dict[str, str]:
    """marker -> the curriculum line(s) that carry it, whole (a bullet, or a
    sentence of a paragraph), for the checker and the teacher. Never cut mid-
    sentence: a cut passage made the checker call correct elements wrong."""
    out: dict[str, list[str]] = {}
    for line in (answer or "").splitlines():
        for part in (_SENT.split(line) if len(line) > 300 else [line]):
            for m in dict.fromkeys(re.findall(r"\[(S\d+)\]", part)):
                txt = re.sub(r"\s*\[S\d+\]", "", part).strip(" *-\t")
                if txt and txt not in out.setdefault(m, []) and len(out[m]) < 4:
                    out[m].append(txt[:500])
    return {m: " / ".join(v) for m, v in out.items()}


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def _quote_found(quote: str, answer: str) -> bool:
    """The checker's quote really is in the curriculum text (wording normalised)."""
    q = _norm(re.sub(r"\[S\d+\]", "", quote or ""))
    return len(q) >= 8 and q in _norm(re.sub(r"\[S\d+\]", "", answer or ""))


def _check_items(s: dict[str, Any], sourced: list, answer: str) -> tuple[list[str], str]:
    """What the independent checker judges: each element with the passage it
    cites (computed results are not sent: they are correct by calculation)."""
    ps = _passages(answer)
    if s["type"] == "genetic_cross":
        mk = s.get("source") or []
        items = [f"In {t['name'] or 'this trait'}, the form '{t['dominant']}' is dominant over '{t['recessive']}'"
                 for t in s["cross"]["traits"]]
        srcs = [mk] * len(items)
    else:
        items = [str(el) for el, _ in sourced]
        srcs = [mk for _, mk in sourced]
    lines = [f"Concept: {s.get('concept') or s['title']}",
             f"Step order matters: {'yes' if s['type'] in ('flow', 'cycle') else 'no'}",
             f"Title: {s['title']}",
             f"Everything written on the diagram: {'; '.join(_diagram_labels(s))}"
             # what a cross shows (parents, generations), not its computed ratios: those are correct by calculation
             + (f"; {'; '.join(_cross_shown(s))}" if s["type"] == "genetic_cross" else ""), ""]
    for i, (it, mk) in enumerate(zip(items, srcs), 1):
        ev = " ".join(f"[{m}] \u201c{ps.get(m, '(not found)')}\u201d" for m in mk) or "(no passage cited)"
        lines += [f"{i}. {it}", f"   Its passage: {ev}"]
    return items, "\n".join(lines)


def _flags(check: str, items: list[str], answer: str | None = None) -> list[str]:
    """Elements shown to the teacher to check (not blocked; they may be
    correct): those the checker could not find in their passage, and, given the
    curriculum text, those it called consistent with a quote that is not in it
    (a live checker once 'found' NaOH listed as a strong acid)."""
    i = (check or "").find("{")
    try:
        d, _ = json.JSONDecoder().raw_decode(check[i:]) if i >= 0 else ({}, 0)
    except json.JSONDecodeError:
        return []
    out = []
    for e in d.get("elements") or []:
        v = str(e.get("verdict", "")).replace(" ", "_") if isinstance(e, dict) else ""
        unverified = v == "consistent" and answer is not None and not _quote_found(str(e.get("quote") or ""), answer)
        if v == "not_in_passage" or unverified:
            try:
                n = int(e.get("n"))
            except (TypeError, ValueError):
                continue
            if 1 <= n <= len(items):
                out.append(f"{n} ('{items[n - 1][:80]}')")
    return out


# A request for a genetic cross: "Punnett square", "monohybrid cross", or two genotypes crossed ("Tt x Tt").
CROSS_REQUEST = re.compile(r"\b(punnett|genetic cross|monohybrid|dihybrid|test ?cross)\b|"
                           r"(?<![A-Za-z])(?:[A-Za-z]{2}){1,2}\s*[x×]\s*(?:[A-Za-z]{2}){1,2}(?![A-Za-z])", re.I)


@handler("content_media")
async def content_media(args: dict[str, Any], call: Call) -> dict[str, Any]:
    """The NEXA Media Service: screen a request or a generated text, render a
    diagram, or request an image from an approved image service. Stores
    nothing; every asset is labelled as generated media with its provenance."""
    from . import media
    from .media import images
    kind, grade, topic = args["kind"], args.get("grade") or "", (args.get("topic") or "").strip()
    run_id = (args.get("run_id") or "").strip()
    if kind == "screen":
        r = media.screen(args.get("text") or "", grade=grade or None, image=args.get("task") == "image")
        return {**r, "text": "suitable for school use" if r["status"] == "ok" else f"refused: {r['reason']}"}
    prov = {"generator": media.SERVICE, "version": media.VERSION, "run_id": run_id, "grade": grade, "topic": topic[:120]}
    markers = args.get("markers")
    allowed = set(re.findall(r"\[(S\d+)\]", markers)) if markers is not None else None
    evaluating = not media.AI_DIAGRAMS and media.EVALUATION_ROLE in (call.principal.roles if call else ())
    if kind == "diagram":
        if not media.AI_DIAGRAMS and not evaluating:
            from .media.diagrams import ALIASES, spec_from_text
            try:
                raw = spec_from_text(args.get("spec") or "")
                t = str(raw.get("type") or raw.get("kind") or raw.get("diagram") or "").lower().strip()
                t = ALIASES.get(t.replace(" ", "_").replace("-", "_"), t.replace(" ", "_").replace("-", "_"))
            except media.DiagramError:
                t = ""
            if t not in media.ALWAYS_ON and CROSS_REQUEST.search(topic):
                # The teacher asked for a cross, which NEXA computes even now; the AI designed something else.
                # One corrected attempt, told what to do (NEXA-M4-009 D-08, live 9 Dec).
                return {"status": "invalid", "text": "the request is a genetic cross, but the design was not",
                        "reason": "AI-designed diagrams are switched off, but genetic crosses are computed by NEXA and "
                                  "the request names a cross: design it as type genetic_cross, with the two parents' "
                                  "full genotypes from the request and the traits from the curriculum text.",
                        "record": "", "asset_block": "", "check_text": ""}
            if t not in media.ALWAYS_ON:
                return {"status": "disabled", "reason": "AI-designed diagrams are switched off",
                        "text": "AI-designed diagrams are switched off; only computed genetic crosses are drawn",
                        "record": "", "asset_block": "", "check_text": ""}
        try:
            d = media.render(args.get("spec") or "", label=media.LABEL, provenance={**prov, "service": "nexa-diagram"},
                             allowed=allowed)
        except media.DiagramError as exc:
            return {"status": "invalid", "reason": str(exc), "text": f"the diagram could not be drawn: {exc}",
                    "record": "", "asset_block": ""}
        s = d["spec"]
        items, check_text = _check_items(s, d.get("sourced") or [], markers or "")
        flagged = _flags(args.get("check") or "", items, markers or "") if args.get("verified") == "yes" else []
        words = " ".join([s["title"], s["caption"], s["alt_text"], json.dumps(s, ensure_ascii=False)])
        chk = media.screen(words, grade=grade or None)
        if chk["status"] != "ok":
            return {**chk, "text": f"refused: {chk['reason']}", "record": "", "asset_block": ""}
        record = "\n".join([
            "## Generated media (not curriculum content)", "",
            f"- Type: {_MEDIA_TYPE[s['type']]}, drawn by NEXA's Media Service (nexa-diagram {media.VERSION}) from a "
            "structured spec. No image model was used.",
            f"- Title: {s['title']}",
            *([f"- Concept: {s['concept']}"] if s.get("concept") else []),
            f"- Labels: {'; '.join(_diagram_labels(s))}",
            *(["- Each element and the curriculum passage it comes from:",
               *[f"  {i}. {el} [{'], ['.join(mk)}]" for i, (el, mk) in enumerate(d["sourced"], 1)]]
              if d.get("sourced") else []),
            *(["- Computed by NEXA from the parents' genotypes (not written by the AI):",
               *[f"  - {x}" for x in _cross_lines(s)]] if s["type"] == "genetic_cross" else []),
            *([f"- Caption: {s['caption']}"] if s["caption"] else []),
            f"- Alt text: {s['alt_text']}",
            f"- Label on the asset: \"{media.LABEL}\"",
            *(["- Made in evaluation mode: AI-designed diagrams are switched off for teachers; this one was made for "
               "NEXA's accuracy evaluation and teacher validation."]
              if evaluating and s["type"] not in media.ALWAYS_ON else []),
            *(["- Independent check: passed. A separate AI step compared every element with the passage it cites: "
               "none contradicts the curriculum or belongs to another concept"
               + (", and the steps are in order." if s["type"] in ("flow", "cycle") else ".")]
              if args.get("verified") == "yes" else []),
            *([f"- \u26a0 For you to check: the checker could not confirm these elements with words from the "
               f"curriculum text (they may still be correct): {'; '.join(flagged)}."] if flagged else []),
            f"- Asset digest: {d['digest']}; spec digest: {d['spec_digest']}.",
            "- The labels were written by the AI from the curriculum sources of this document: check every label "
            "against them before use.", ""])
        return {"status": "rendered", "service": "nexa-diagram", "service_version": media.VERSION, "label": media.LABEL,
                "type": s["type"], "title": s["title"], "caption": s["caption"], "alt_text": s["alt_text"],
                "digest": d["digest"], "spec_digest": d["spec_digest"], "record": record, "check_text": check_text,
                "flagged": flagged,
                "asset_block": f"## Generated media asset\n\n{d['svg']}\n\n*{media.LABEL}*\n",
                "review_note": (f"Review the diagram itself before approving: it is the media step's asset in this run "
                                f"(asset digest {d['digest'][:23]}…). It is attached to the material only if you approve."),
                "text": f"{_MEDIA_TYPE[s['type']]} '{s['title']}' rendered, {len(d['svg'])} bytes, {d['digest'][:19]}"}
    # image
    try:
        desc = images.describe(args.get("spec") or "")
    except ValueError as exc:
        return {"status": "invalid", "reason": str(exc), "text": f"the image request is incomplete: {exc}",
                "record": "", "asset_block": ""}
    chk = media.screen(" ".join([topic, desc["subject"], desc["scene"], " ".join(desc["labels"]), desc["alt_text"]]),
                       grade=grade or None, image=True)
    if chk["status"] != "ok":
        return {**chk, "text": f"refused: {chk['reason']}", "record": "", "asset_block": ""}
    from .gateway import CONNECTORS
    items = [f"What the image shows: {desc['subject']}"] + ([f"Details: {desc['scene']}"] if desc["scene"] else []) \
        + [f"Label: {x}" for x in desc["labels"]]
    check_text = "\n".join([f"Concept: {topic}", "Step order matters: no", ""]
                           + [f"{i}. {it}\n   Its passage: (the curriculum text above)" for i, it in enumerate(items, 1)])
    flagged = _flags(args.get("check") or "", items) if args.get("verified") == "yes" else []
    if args.get("preview") == "yes":     # checked before anything is sent to an image service
        r = {"status": "preview", "prompt": images.prompt_for(desc, grade, topic),
             "reason": "a preview for the independent check; nothing was sent"}
    else:
        r = await images.request(desc, grade=grade, topic=topic, run_id=run_id, trace_id=call.trace_id,
                                 connectors=CONNECTORS)
    if r["status"] == "refused":
        return {**r, "text": f"refused: {r['reason']}", "record": "", "asset_block": ""}
    c = CONNECTORS.get(images.CONNECTOR)
    who = f"{images.CONNECTOR}, approved by {c.approved_by}" if c is not None and c.approved else "none approved"
    status = {"generated": "generated by the approved image service; check it before use",
              "queued": "accepted by the approved image service; the image will follow",
              "not_configured": "not sent: no approved image service is configured. This is a complete media "
                                "request for an illustrator or the teacher to fulfil",
              "unavailable": f"not made: {r.get('reason')}. Kept as a media request",
              "preview": "a preview for the independent check; nothing was sent"}[r["status"]]
    record = "\n".join([
        "## Generated media (not curriculum content)", "",
        "- Type: image request, prepared by NEXA's Media Service.",
        f"- Image service: {who}.",
        f"- Status: {status}.",
        *([f"- Image: {r['url']}"] if r.get("url") else []),
        *([f"- Service request id: {r['id']}"] if r.get("id") else []),
        *(["- Independent check: passed. A separate AI step compared the description with the curriculum text: "
           "nothing in it contradicts the curriculum or belongs to another topic."] if args.get("verified") == "yes" else []),
        *([f"- \u26a0 For you to check: the checker could not find these in the curriculum text (they may still be "
           f"correct): {'; '.join(flagged)}."] if flagged else []),
        f"- What to draw: {r['prompt']}",
        f"- It must not contain: {images.NEGATIVE}.",
        f"- Alt text: {desc['alt_text']}",
        f"- Label to show with the image: \"{media.LABEL}\"",
        "- The description was written by the AI from the curriculum sources of this document: check it against "
        "them before use.", ""])
    asset = (f"## Generated media asset\n\n![{desc['alt_text']}]({r['url']})\n\n*{media.LABEL}*\n"
             if r.get("url") else "")
    note = (f"Review the image before approving: {r['url']}. It is attached to the material only if you approve."
            if r.get("url") else "Check the image request (what to draw, and what it must not contain) before approving.")
    return {"status": r["status"], "service": images.CONNECTOR, "label": media.LABEL, "prompt": r["prompt"],
            "review_note": note,
            "negative_prompt": images.NEGATIVE, "alt_text": desc["alt_text"], "url": r.get("url"),
            "reason": r.get("reason"), "record": record, "asset_block": asset, "check_text": check_text,
            "flagged": flagged,
            "text": f"image request: {r['status']}"}


# ---------------------------------------------------------------- school insights (NEXA-M4-008)

@handler("school_insights")
async def school_insights(args: dict[str, Any], call: Call) -> dict[str, Any]:
    """Deterministic insights over approved aggregate datasets of the user's own
    school (no model, no learner records). analysis: summary, gaps, trends,
    support, usage (school leaders), or check (a written summary against the
    computed findings, of: the analysis). Every call, allowed or refused, is
    logged with its data sources, transformations and an output digest."""
    from .insights import InsightsError, analytics, store
    p = call.principal if call else Principal("anonymous")
    school = p.school_id
    mode = str(args.get("analysis") or "").strip().lower()
    what = str(args.get("of") or "").strip().lower() if mode == "check" else mode
    filters = {k: analytics._arg(args, k) for k in ("subject", "grade", "period") if analytics._arg(args, k)}
    run_id = args.get("run_id") or None
    try:
        res = analytics.query(school, what, args, usage_allowed="school_admin" in p.roles)
    except InsightsError as exc:
        store.log(principal=p.subject, roles=p.roles, school_id=school, analysis=mode or "?", filters=filters,
                  decision="deny", reason=str(exc), datasets=[], transformations=[], output=None, run_id=run_id)
        return {"status": "refused", "reason": str(exc), "ok": False, "text": f"NEXA did not run this analysis: {exc}.",
                "explain": "", "findings": [], "findings_ids": "none", "problems": "", "digest": ""}
    out: dict[str, Any] = dict(res)
    if mode == "check":
        problems = analytics.check_text(str(args.get("text") or ""), res)
        out.update(ok=not problems, problems="; ".join(problems))
    store.log(principal=p.subject, roles=p.roles, school_id=school, analysis=mode, filters=res["filters"],
              decision="allow", reason=None, datasets=[{"id": d["id"], "digest": d["digest"]} for d in res["datasets"]],
              transformations=res["transformations"], output={"digest": res["digest"], "mode": mode}, run_id=run_id)
    return out
