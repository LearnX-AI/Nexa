"""Deterministic diagram renderer of the NEXA Media Service (NEXA-M4-007).

A structured spec (written by the Content & Media agent, normally from the
curriculum text) becomes a labelled SVG. No model draws anything and nothing
is fetched: the same spec always gives the same picture. Every label is
escaped; sizes and counts are bounded; a function graph is evaluated by the
math engine's whitelisted parser. Each SVG carries its title, alt text, the
"generated media" label and a provenance record in <metadata>.

Types: flow, cycle, concept_map, number_line, bar_chart, table, function_graph.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
from typing import Any

W = 720
INK, LINE, FILL, ACCENT, MUTED = "#1f2933", "#52606d", "#eef2f7", "#2f6f9f", "#7b8794"
MAX_LABEL = 80
TYPES = ("flow", "cycle", "concept_map", "number_line", "bar_chart", "table", "function_graph", "genetic_cross")
MARK = re.compile(r"\[\s*(S\d+)\s*\]|\bS(\d+)\b")
ALIASES = {"process": "flow", "flowchart": "flow", "sequence": "flow", "steps": "flow", "timeline": "flow",
           "life_cycle": "cycle", "lifecycle": "cycle", "cycle_diagram": "cycle",
           "mind_map": "concept_map", "concept": "concept_map", "spider": "concept_map", "web": "concept_map",
           "numberline": "number_line", "bar": "bar_chart", "chart": "bar_chart", "column_chart": "bar_chart",
           "graph": "function_graph", "function": "function_graph", "plot": "function_graph", "line_graph":
           "function_graph", "grid": "table",
           "cross": "genetic_cross", "punnett": "genetic_cross", "punnett_square": "genetic_cross",
           "monohybrid_cross": "genetic_cross", "dihybrid_cross": "genetic_cross", "genetics": "genetic_cross"}


class DiagramError(Exception):
    """The spec cannot be drawn; the message says why."""


# ---------------------------------------------------------------- spec

VISIBLE_MARK = re.compile(r"\s*\[\s*S\d+\s*\](?:\s*,\s*\[\s*S\d+\s*\])*")


def _label(v: Any, what: str = "label") -> str:
    """A label as drawn: source markers removed (they belong in the record, not
    on the picture) and never cut: a label too long is refused, so the spec is
    corrected rather than drawn with half a sentence."""
    s = VISIBLE_MARK.sub("", re.sub(r"\s+", " ", str(v if v is not None else ""))).strip()
    if not s:
        raise DiagramError(f"an empty {what}")
    if len(s) > MAX_LABEL:
        raise DiagramError(f"the {what} '{s[:40]}…' is too long ({len(s)} characters, at most {MAX_LABEL}): "
                           "use a few words")
    return s


def _num(v: Any, what: str) -> float:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        raise DiagramError(f"{what} is not a number: {v!r}") from None
    if not math.isfinite(x) or abs(x) > 1e9:
        raise DiagramError(f"{what} is out of range")
    return x


def _list(spec: dict, *keys: str) -> list:
    for k in keys:
        v = spec.get(k)
        if isinstance(v, list) and v:
            return v
    return []


BRACKET = re.compile(r"\[\s*S(\d+)\s*\]")


def _marks(text: Any, bare: bool = True) -> list[str]:
    """Source markers in a value: "[S2]" anywhere; a bare "S2" only in a source field."""
    if isinstance(text, list):
        return [m for x in text for m in _marks(x, bare)]
    rx = MARK if bare else BRACKET
    return ["S" + next(g for g in reversed(m) if g).lstrip("S") if isinstance(m, tuple) else "S" + m
            for m in rx.findall(str(text or ""))]


def _src(x: Any) -> tuple[Any, list[str]]:
    """An element and its source markers: "Label [S2]" or {"label": .., "source": "S2"}."""
    if isinstance(x, dict):
        marks = _marks(x.get("source") or x.get("sources") or x.get("ref") or "")
        lab = x.get("label") or x.get("name") or x.get("text") or x.get("value")
        if isinstance(lab, str):
            marks += _marks(lab, bare=False)
            lab = re.sub(r"\s*\[\s*S\d+\s*\]", "", lab)
        return ({**x, "label": lab} if "value" in x and not isinstance(lab, str) else lab), marks
    if isinstance(x, str):
        return re.sub(r"\s*\[\s*S\d+\s*\]", "", x).strip(), _marks(x, bare=False)
    return x, []


def _filled(x: Any) -> bool:
    """A label (or a table row) with some text besides source markers."""
    if isinstance(x, dict):
        x = x.get("label") or x.get("name") or x.get("text") or x.get("value") or [v for k, v in x.items() if k != "source"]
    if isinstance(x, list):
        return any(_filled(c) for c in x)
    return bool(re.sub(r"\[\s*S\d+\s*\]|\s", "", str(x if x is not None else "")))


def spec_from_text(text: str) -> dict:
    """The agent's reply as a spec: the FIRST JSON object in it (a corrected
    spec, when there is one, comes before the original)."""
    if isinstance(text, dict):
        return text
    i = (text or "").find("{")
    if i < 0:
        raise DiagramError("the reply has no diagram spec (a JSON object)")
    try:
        d, _ = json.JSONDecoder().raw_decode(text[i:])
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text[i:], re.S)
        try:
            d = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            d = None
        if d is None:
            raise DiagramError("the diagram spec is not valid JSON") from None
    if not isinstance(d, dict):
        raise DiagramError("the diagram spec is not an object")
    return d


def normalise(spec: dict) -> dict:
    """The variants a model writes, as the renderer's spec."""
    s = {str(k).lower().strip(): v for k, v in spec.items()}
    t = str(s.get("type") or s.get("kind") or s.get("diagram") or "").lower().strip().replace(" ", "_").replace("-", "_")
    t = ALIASES.get(t, t)
    if t not in TYPES:
        raise DiagramError(f"NEXA does not draw '{t or 'that'}' diagrams; it draws: {', '.join(TYPES)}")
    out: dict[str, Any] = {"type": t, "title": _label(s.get("title") or s.get("centre") or s.get("center")
                                                      or s.get("topic") or "Diagram", "title"),
                           "caption": re.sub(r"\s*\[\s*S\d+\s*\]", "", str(s.get("caption") or "")).strip()[:300],
                           "alt_text": str(s.get("alt_text") or s.get("alt") or s.get("description") or "").strip()[:500],
                           "concept": re.sub(r"\s*\[\s*S\d+\s*\]", "", str(s.get("concept") or "")).strip()[:120],
                           "source": sorted(set(_marks(s.get("source") or s.get("sources") or ""))),
                           "element_sources": []}
    if t in ("flow", "cycle"):
        items = [x for x in (_src(x) for x in _list(s, "steps", "stages", "items", "nodes", "events", "labels"))
                 if _filled(x[0])]      # an empty box (only a marker) is dropped, not drawn
        out["element_sources"] = [m for _, m in items]
        items = [_label(x) for x, _ in items]
        if not 2 <= len(items) <= 10:
            raise DiagramError(f"a {t} diagram has 2 to 10 steps, not {len(items)}")
        out["steps"] = items
    elif t == "concept_map":
        out["centre"] = _label(_src(s.get("centre") or s.get("center") or s.get("central") or s.get("topic")
                                    or s.get("title"))[0], "centre")
        br = [x for x in (_src(x) for x in _list(s, "branches", "ideas", "nodes", "items", "labels")) if _filled(x[0])]
        out["element_sources"] = [m for _, m in br]
        br = [_label(x) for x, _ in br]
        if not 2 <= len(br) <= 8:
            raise DiagramError(f"a concept map has 2 to 8 branches, not {len(br)}")
        out["branches"] = br
    elif t == "number_line":
        lo, hi = _num(s.get("min", s.get("start", 0)), "min"), _num(s.get("max", s.get("end", 10)), "max")
        step = _num(s.get("step", s.get("interval", 1)), "step")
        if hi <= lo or step <= 0 or (hi - lo) / step > 30:
            raise DiagramError("a number line needs min < max and at most 30 steps")
        pts = []
        for p in _list(s, "points", "marks", "values"):
            if isinstance(p, dict):
                v = _num(p.get("value", p.get("x")), "point")
                lab, mk = _src({"label": str(p.get("label") or ""), "source": p.get("source")})
                out["element_sources"].append(mk)
                lab = str(lab or "").strip()[:30]
            else:
                v, lab = _num(p, "point"), ""
            if not lo <= v <= hi:
                raise DiagramError(f"the point {v:g} is off the line")
            pts.append({"value": v, "label": lab})
        out.update({"min": lo, "max": hi, "step": step, "points": pts[:12]})
    elif t == "bar_chart":
        labels, values = _list(s, "labels", "categories", "x"), _list(s, "values", "data", "y")
        data = s.get("data")
        if isinstance(data, dict):
            labels, values = list(data.keys()), list(data.values())
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            labels = [d.get("label") or d.get("name") for d in data]
            values = [d.get("value") for d in data]
        if not labels or len(labels) != len(values) or not 2 <= len(labels) <= 12:
            raise DiagramError("a bar chart needs 2 to 12 labels, each with a value")
        srcs = s.get("label_sources") or [None] * len(labels)
        labels = [_src(x) for x in labels]
        out["element_sources"] = [m + _marks(srcs[i] if i < len(srcs) else "") for i, (_, m) in enumerate(labels)]
        labels = [x for x, _ in labels]
        vals = [_num(v, "value") for v in values]
        if min(vals) < 0:
            raise DiagramError("bar values are not negative")
        out.update({"labels": [_label(x) for x in labels], "values": vals,
                    "x_label": str(s.get("x_label") or "").strip()[:40], "y_label": str(s.get("y_label") or "").strip()[:40]})
    elif t == "table":
        cols = _list(s, "columns", "headers", "header")
        rows = _list(s, "rows", "data")
        if not 1 <= len(cols) <= 5 or not 1 <= len(rows) <= 10:
            raise DiagramError("a table has 1 to 5 columns and 1 to 10 rows")
        rs, row_src = [], []
        rows = [r for r in rows if _filled(r)]
        for r in rows:
            extra = _marks(r.get("source") or "") if isinstance(r, dict) else []
            cells = r if isinstance(r, list) else ([v for k, v in r.items() if k != "source"] if isinstance(r, dict) else [r])
            cells = [_src(str(c)) for c in cells]
            row_src.append(extra + [m for _, ms in cells for m in ms])
            long = [str(c) for c, _ in cells if len(str(c)) > 120]
            if long:
                raise DiagramError(f"a table cell is too long ('{long[0][:40]}…', over 120 characters): shorten it")
            rs.append([str(c).strip() for c, _ in cells])
        rows, out["element_sources"] = rs, row_src
        if any(len(r) != len(cols) for r in rows):
            raise DiagramError("every table row has one cell per column")
        cols = [str(c if c is not None else "").strip() for c in cols]
        if any(len(c) > 60 for c in cols):
            raise DiagramError("a column heading is over 60 characters: shorten it")
        if not any(cols):
            raise DiagramError("a table needs column headings")
        out.update({"columns": cols, "rows": rows})
    elif t == "function_graph":
        e = str(s.get("expression") or s.get("function") or s.get("equation") or "").strip()
        e = re.sub(r"^\s*(y|f\s*\(\s*x\s*\))\s*=\s*", "", e)
        if not e:
            raise DiagramError("a function graph needs an expression in x")
        lo, hi = _num(s.get("x_min", -5), "x_min"), _num(s.get("x_max", 5), "x_max")
        if hi <= lo or hi - lo > 1000:
            raise DiagramError("a function graph needs x_min < x_max")
        out.update({"expression": e[:80], "x_min": lo, "x_max": hi,
                    "x_label": str(s.get("x_label") or "x")[:20], "y_label": str(s.get("y_label") or "y")[:20]})
    elif t == "genetic_cross":
        from .genetics import CrossError, compute
        try:
            c = compute(s)
        except CrossError as exc:
            raise DiagramError(str(exc)) from None
        out.update({"cross": c})
    if not out["alt_text"]:
        out["alt_text"] = _alt(out)
    return out


def _alt(s: dict) -> str:
    t = s["type"]
    if t == "genetic_cross":
        from .genetics import summary
        return f"A genetic cross computed by NEXA, {s['title']}: " + "; ".join(summary(s["cross"])) + "."
    if t in ("flow", "cycle"):
        return f"A {'cycle' if t == 'cycle' else 'flow'} diagram, {s['title']}: " + " → ".join(s["steps"]) + (
            " → back to the start." if t == "cycle" else ".")
    if t == "concept_map":
        return f"A concept map of {s['centre']}, linked to: " + "; ".join(s["branches"]) + "."
    if t == "number_line":
        return (f"A number line from {s['min']:g} to {s['max']:g}" +
                (", marking " + ", ".join(f"{p['value']:g}" + (f" ({p['label']})" if p["label"] else "")
                                          for p in s["points"]) if s["points"] else "") + ".")
    if t == "bar_chart":
        return f"A bar chart, {s['title']}: " + "; ".join(f"{a} {b:g}" for a, b in zip(s["labels"], s["values"])) + "."
    if t == "table":
        return f"A table, {s['title']}, with columns {', '.join(s['columns'])} and {len(s['rows'])} rows."
    return f"The graph of y = {s['expression']} for x from {s['x_min']:g} to {s['x_max']:g}."


# ---------------------------------------------------------------- drawing helpers

def _e(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _wrap(text: str, width: int = 18, lines: int = 3) -> list[str]:
    words, out, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    if len(out) > lines or any(len(x) > width + 2 for x in out):
        # Never cut text: a label that does not fit is refused, so it is shortened at the source.
        raise DiagramError(f"the text '{text[:40]}' does not fit in the diagram: shorten it")
    return out


def _text(x: float, y: float, s: str, size: int = 14, anchor: str = "middle", weight: str = "normal",
          color: str = INK, width: int = 18, lines: int = 3) -> str:
    parts = _wrap(s, width, lines)
    y0 = y - (len(parts) - 1) * size * 0.6
    if len(parts) == 1:
        spans = _e(parts[0])
        pos = f" x='{x:.0f}' y='{y:.0f}'"
    else:
        spans = "".join(f"<tspan x='{x:.0f}' y='{y0 + i * size * 1.2:.0f}'>{_e(p)}</tspan>" for i, p in enumerate(parts))
        pos = ""
    cls = "t" + {"middle": " m", "end": " e", "start": ""}[anchor] + (" w" if weight == "bold" else "")
    fill = "" if color == INK else f" fill='{color}'"
    return f"<text class='{cls}' font-size='{size}'{pos}{fill}>{spans}</text>"


BOX_LINES = 5


def _box_h(w: float, labels: list[str], least: float) -> float:
    """The box height that fits the longest of these labels (all boxes of a
    diagram share it), up to BOX_LINES lines."""
    need = max((len(_wrap(x, int(w / 8), 99)) for x in labels), default=1)
    if need > BOX_LINES:
        long = max(labels, key=lambda x: len(_wrap(x, int(w / 8), 99)))
        raise DiagramError(f"the text '{long[:40]}' does not fit in its box: shorten it")
    return max(least, 22 + 17 * need)


def _box(cx: float, cy: float, w: float, h: float, label: str, fill: str = FILL) -> str:
    f = "" if fill == FILL else f" style='fill:{fill}'"
    return (f"<rect class='b' x='{cx - w / 2:.0f}' y='{cy - h / 2:.0f}' width='{w:.0f}' height='{h:.0f}' rx='10'{f}/>"
            + _text(cx, cy, label, 14, width=int(w / 8), lines=BOX_LINES))


def _arrow(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"<line class='a' x1='{x1:.0f}' y1='{y1:.0f}' x2='{x2:.0f}' y2='{y2:.0f}'/>"


# ---------------------------------------------------------------- the types

def _flow(s: dict) -> tuple[str, int]:
    n, per = len(s["steps"]), 4
    rows = math.ceil(n / per)
    bw, gx, gy = (200, 40, 50) if n <= 3 else (150, 30, 50)
    bh = _box_h(bw, [f"{i + 1}. {x}" for i, x in enumerate(s["steps"])], 70)
    top = 80
    out = []
    pos = []
    for i, label in enumerate(s["steps"]):
        r, c = divmod(i, per)
        c = c if r % 2 == 0 else per - 1 - c     # snake, so arrows stay short
        cols = min(per, n)
        x0 = (W - (cols * bw + (cols - 1) * gx)) / 2
        cx, cy = x0 + c * (bw + gx) + bw / 2, top + r * (bh + gy) + bh / 2
        pos.append((cx, cy))
        out.append(_box(cx, cy, bw, bh, f"{i + 1}. {label}"))
    for (x1, y1), (x2, y2) in zip(pos, pos[1:]):
        if abs(y1 - y2) < 1:
            d = bw / 2 + 4
            out.append(_arrow(x1 + (d if x2 > x1 else -d), y1, x2 - (d if x2 > x1 else -d), y2))
        else:
            out.append(_arrow(x1, y1 + bh / 2 + 4, x2, y2 - bh / 2 - 4))
    return "".join(out), top + rows * (bh + gy) + 10


def _cycle(s: dict) -> tuple[str, int]:
    n = len(s["steps"])
    cx, cy, r = W / 2, 290, 190 if n > 5 else 160
    bw = 140
    bh = _box_h(bw, [f"{i + 1}. {x}" for i, x in enumerate(s["steps"])], 64)
    pts = [(cx + r * math.cos(-math.pi / 2 + 2 * math.pi * i / n), cy + r * math.sin(-math.pi / 2 + 2 * math.pi * i / n))
           for i in range(n)]
    out = []
    for i in range(n):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        d = math.hypot(dx, dy) or 1
        k = min(0.45, (bw / 2 + 8) / d)
        out.append(_arrow(x1 + dx * k, y1 + dy * k, x2 - dx * k, y2 - dy * k))
    for i, (x, y) in enumerate(pts):
        out.append(_box(x, y, bw, bh, f"{i + 1}. {s['steps'][i]}"))
    return "".join(out), int(cy + r + bh / 2 + 30)



def _concept(s: dict) -> tuple[str, int]:
    n = len(s["branches"])
    cx, cy, r = W / 2, 280, 200
    out = []
    pts = [(cx + r * 1.25 * math.cos(-math.pi / 2 + 2 * math.pi * i / n), cy + r * 0.85 * math.sin(-math.pi / 2 + 2 * math.pi * i / n))
           for i in range(n)]
    for x, y in pts:
        out.append(f"<line x1='{cx:.1f}' y1='{cy:.1f}' x2='{x:.1f}' y2='{y:.1f}' stroke='{LINE}' stroke-width='2'/>")
    out.append(_box(cx, cy, 170, _box_h(170, [s["centre"]], 76), s["centre"], fill="#d9e8f5"))
    bh = _box_h(150, s["branches"], 62)
    for (x, y), b in zip(pts, s["branches"]):
        out.append(_box(x, y, 150, bh, b))
    return "".join(out), int(cy + r * 0.85 + 70)


def _number_line(s: dict) -> tuple[str, int]:
    lo, hi, step = s["min"], s["max"], s["step"]
    x0, x1, y = 60, W - 60, 150
    X = lambda v: x0 + (v - lo) / (hi - lo) * (x1 - x0)  # noqa: E731
    out = [f"<line x1='{x0 - 20}' y1='{y}' x2='{x1 + 20}' y2='{y}' stroke='{INK}' stroke-width='2' "
           f"marker-end='url(#arrow)' marker-start='url(#arrow)'/>"]
    k, v, ticks = 0, lo, []
    while v <= hi + 1e-9 and k <= 30:
        ticks.append(f"M{X(v):.0f} {y - 8}v16")
        out.append(_text(X(v), y + 26, f"{round(v, 6):g}", 13))
        k += 1
        v = lo + k * step
    out.append(f"<path d='{''.join(ticks)}' stroke='{INK}' stroke-width='1.5'/>")
    for i, p in enumerate(s["points"]):
        out.append(f"<circle cx='{X(p['value']):.1f}' cy='{y}' r='7' fill='{ACCENT}'/>")
        if p["label"]:
            out.append(_text(X(p["value"]), y - 30 - (i % 2) * 22, p["label"], 13, color=ACCENT, width=18, lines=1))
    return "".join(out), 220


def _bar(s: dict) -> tuple[str, int]:
    labels, vals = s["labels"], s["values"]
    top, bottom, left, right = 70, 380, 90, W - 30
    vmax = max(vals) or 1
    mag = 10 ** math.floor(math.log10(vmax))
    nice = next(m * mag for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if m * mag >= vmax)
    Y = lambda v: bottom - v / nice * (bottom - top)  # noqa: E731
    out = [f"<line x1='{left}' y1='{bottom}' x2='{right}' y2='{bottom}' stroke='{INK}' stroke-width='1.5'/>",
           f"<line x1='{left}' y1='{top}' x2='{left}' y2='{bottom}' stroke='{INK}' stroke-width='1.5'/>"]
    for v in _ticks(0, nice, 5):
        out.append(f"<line x1='{left}' y1='{Y(v):.1f}' x2='{right}' y2='{Y(v):.1f}' stroke='#d3dae3' stroke-width='1'/>")
        out.append(_text(left - 10, Y(v), f"{v:g}", 12, anchor="end"))
    slot = (right - left) / len(vals)
    for i, (lab, v) in enumerate(zip(labels, vals)):
        x = left + slot * i + slot * 0.18
        out.append(f"<rect x='{x:.1f}' y='{Y(v):.1f}' width='{slot * 0.64:.1f}' height='{bottom - Y(v):.1f}' fill='{ACCENT}'/>")
        out.append(_text(x + slot * 0.32, Y(v) - 12, f"{v:g}", 12))
        out.append(_text(x + slot * 0.32, bottom + 24, lab, 12, width=max(6, int(slot / 7)), lines=2))
    if s["x_label"]:
        out.append(_text((left + right) / 2, bottom + 62, s["x_label"], 13, weight="bold", width=60, lines=1))
    if s["y_label"]:
        out.append(f"<text class='t m w' font-size='13' transform='translate(24 {(top + bottom) / 2:.0f}) rotate(-90)'>"
                   f"{_e(s['y_label'])}</text>")
    return "".join(out), bottom + 80


def _table(s: dict) -> tuple[str, int]:
    cols, rows = s["columns"], s["rows"]
    left, top = 30, 70
    cw = (W - 2 * left) / len(cols)
    per_line = max(6, int(cw / 7.5))
    for cell in [*cols, *(c for r in rows for c in r)]:
        if len(_wrap(cell, per_line, 99)) > 4:
            raise DiagramError(f"the text '{cell[:40]}' does not fit its table cell: shorten it or use fewer columns")
    most = max(len(_wrap(c, per_line, 99)) for c in [*cols, *(c for r in rows for c in r)] if c) if rows else 1
    rh = 22 + 16 * max(1, most)
    out = []
    for r in range(len(rows) + 1):
        y = top + r * rh
        fill = "#d9e8f5" if r == 0 else ("#ffffff" if r % 2 else FILL)
        out.append(f"<rect x='{left}' y='{y}' width='{W - 2 * left}' height='{rh}' fill='{fill}' stroke='{LINE}' stroke-width='1'/>")
        cells = cols if r == 0 else rows[r - 1]
        for c, val in enumerate(cells):
            out.append(_text(left + c * cw + cw / 2, y + rh / 2, val, 13, weight="bold" if r == 0 else "normal",
                             width=per_line, lines=4))
    for c in range(1, len(cols)):
        x = left + c * cw
        out.append(f"<line x1='{x:.1f}' y1='{top}' x2='{x:.1f}' y2='{top + (len(rows) + 1) * rh}' stroke='{LINE}' stroke-width='1'/>")
    return "".join(out), top + (len(rows) + 1) * rh + 30


def _title(t: str) -> str:
    """The title on one line: smaller type for a longer title; never cut."""
    for size, width in ((20, 60), (17, 72), (15, 82)):
        if len(_wrap(t, width, 99)) == 1:
            return _text(W / 2, 34, t, size, weight="bold", width=width, lines=1)
    raise DiagramError(f"the title '{t[:40]}…' is too long for one line: shorten it")


def _ticks(lo: float, hi: float, n: int = 8) -> list[float]:
    """Round tick values covering [lo, hi]."""
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step - 1e-9) * step
    return [round(first + i * step, 10) for i in range(int((hi - first) / step + 1e-9) + 1)]


def _graph(s: dict) -> tuple[str, int]:
    from v1.tool_gateway.mathengine.engine import MathError, parse
    try:
        expr = parse(s["expression"], {"x"})
    except MathError as exc:
        raise DiagramError(f"the function cannot be read: {exc}") from None
    free = {str(v) for v in expr.free_symbols}
    if free - {"x"}:
        raise DiagramError(f"the function may only use x, not {', '.join(sorted(free - {'x'}))}")
    import sympy as sp
    f = sp.lambdify(sp.Symbol("x"), expr, modules="math")
    lo, hi, n = s["x_min"], s["x_max"], 120
    pts = []
    for i in range(n + 1):
        xv = lo + (hi - lo) * i / n
        try:
            yv = float(f(xv))
        except (ValueError, ZeroDivisionError, OverflowError, TypeError):
            yv = None
        pts.append((xv, yv if yv is not None and math.isfinite(yv) and abs(yv) < 1e6 else None))
    ys = [y for _, y in pts if y is not None]
    if len(ys) < 2:
        raise DiagramError("the function has no real values in that range")
    ylo, yhi = min(ys + [0.0]), max(ys + [0.0])
    if yhi - ylo < 1e-9:
        ylo, yhi = ylo - 1, yhi + 1
    pad = (yhi - ylo) * 0.08
    ylo, yhi = ylo - pad, yhi + pad
    left, right, top, bottom = 70, W - 40, 60, 420
    X = lambda v: left + (v - lo) / (hi - lo) * (right - left)  # noqa: E731
    Y = lambda v: bottom - (v - ylo) / (yhi - ylo) * (bottom - top)  # noqa: E731
    out = [f"<rect x='{left}' y='{top}' width='{right - left}' height='{bottom - top}' fill='#ffffff' stroke='#d3dae3'/>"]
    for xv in _ticks(lo, hi):
        out.append(f"<line class='g' x1='{X(xv):.0f}' y1='{top}' x2='{X(xv):.0f}' y2='{bottom}'/>")
        out.append(_text(X(xv), bottom + 18, f"{xv:g}", 11))
    for yv in _ticks(ylo, yhi):
        out.append(f"<line class='g' x1='{left}' y1='{Y(yv):.0f}' x2='{right}' y2='{Y(yv):.0f}'/>")
        out.append(_text(left - 8, Y(yv), f"{yv:g}", 11, anchor="end"))
    if lo <= 0 <= hi:
        out.append(f"<line x1='{X(0):.1f}' y1='{top}' x2='{X(0):.1f}' y2='{bottom}' stroke='{INK}' stroke-width='1.5'/>")
    out.append(f"<line x1='{left}' y1='{Y(0):.1f}' x2='{right}' y2='{Y(0):.1f}' stroke='{INK}' stroke-width='1.5'/>")
    seg, path = [], []
    for xv, yv in pts:
        if yv is None:
            if len(seg) > 1:
                path.append("M" + " ".join(f"{X(a):.0f},{Y(b):.0f}" for a, b in seg))
            seg = []
        else:
            seg.append((xv, yv))
    if len(seg) > 1:
        path.append("M" + " ".join(f"{X(a):.0f},{Y(b):.0f}" for a, b in seg))
    out.append(f"<path d='{' '.join(path)}' fill='none' stroke='{ACCENT}' stroke-width='2.5'/>")
    out.append(_text((left + right) / 2, bottom + 44, s["x_label"], 13, weight="bold", width=30, lines=1))
    out.append(f"<text class='t m w' font-size='13' transform='translate(22 {(top + bottom) / 2:.0f}) rotate(-90)'>"
               f"{_e(s['y_label'])}</text>")
    out.append(_text(right - 8, top + 16, f"y = {s['expression']}", 13, anchor="end", color=ACCENT, width=40, lines=1))
    return "".join(out), bottom + 70


def _cross(s: dict) -> tuple[str, int]:
    from .genetics import ratio_text
    out, y = [], 76
    names = ["P", "F1"]
    for i, x in enumerate(s["cross"]["crosses"]):
        gen = names[i] if i < 2 else f"F{i}"
        off = "F1" if gen == "P" else "F2"
        head = "P" if gen == "P" else "F1 self-cross"
        out.append(_text(W / 2, y, f"{head}: {x['parents'][0]} ({x['parent_phenotypes'][0]}) × {x['parents'][1]} "
                                   f"({x['parent_phenotypes'][1]})", 15, weight="bold", width=90, lines=1))
        y += 26
        out.append(_text(W / 2, y, f"Gametes: {', '.join(x['gametes'][0])}  and  {', '.join(x['gametes'][1])}", 13,
                         width=90, lines=1))
        y += 22
        rows, cols = x["gametes"][0], x["gametes"][1]
        cw, ch = (72 if len(cols) > 2 else 90), 30
        gx = (W - cw * (len(cols) + 1)) / 2
        for r in range(len(rows) + 1):
            for c in range(len(cols) + 1):
                if r == 0 and c == 0:
                    continue
                fill = "#d9e8f5" if r == 0 or c == 0 else "#ffffff"
                out.append(f"<rect x='{gx + c * cw:.0f}' y='{y + r * ch:.0f}' width='{cw}' height='{ch}' "
                           f"style='fill:{fill};stroke:{LINE}'/>")
                val = cols[c - 1] if r == 0 else rows[r - 1] if c == 0 else x["grid"][r - 1][c - 1]
                out.append(_text(gx + c * cw + cw / 2, y + r * ch + ch / 2, val, 13,
                                 weight="bold" if r == 0 or c == 0 else "normal", width=12, lines=1))
        y += (len(rows) + 1) * ch + 22
        if x["uniform"]:
            out.append(_text(W / 2, y, f"{off}: all {x['genotypes'][0][0]} ({x['phenotypes'][0][0]})", 14,
                             color=ACCENT, weight="bold", width=90, lines=1))
            y += 30
        else:
            out.append(_text(W / 2, y, f"{off} genotypes: {ratio_text(x['genotypes'])}", 13, color=ACCENT,
                             width=110, lines=2))
            y += 24 if len(x["genotypes"]) <= 4 else 40
            out.append(_text(W / 2, y, f"{off} phenotypes: {ratio_text(x['phenotypes'])}", 14, color=ACCENT,
                             weight="bold", width=90, lines=2))
            y += 32
    out.append(_text(W / 2, y + 4, "Computed by NEXA from the parents' genotypes (complete dominance; "
                                   "genes on different chromosomes).", 11, color=MUTED, width=110, lines=1))
    return "".join(out), y + 24


DRAW = {"flow": _flow, "cycle": _cycle, "concept_map": _concept, "number_line": _number_line, "bar_chart": _bar,
        "table": _table, "function_graph": _graph, "genetic_cross": _cross}


MAX_SVG = 7000      # a run keeps each value under 8,000 characters


# Elements must each cite a source; computed types may cite one source for the whole diagram.
PER_ELEMENT = ("flow", "cycle", "concept_map", "table")
WHOLE_OK = ("bar_chart", "number_line", "function_graph", "genetic_cross")


def check_sources(s: dict, allowed: set[str]) -> list[tuple[str, list[str]]]:
    """Every element names the curriculum passage it comes from, and only
    passages the curriculum answer has; the diagram names its one concept.
    Returns (element, markers) rows."""
    elements = {"flow": s.get("steps"), "cycle": s.get("steps"), "concept_map": s.get("branches"),
                "table": [" | ".join(r) for r in s.get("rows", [])], "bar_chart": s.get("labels"),
                "number_line": [f"{p['value']:g}" + (f" ({p['label']})" if p["label"] else "") for p in s.get("points", [])],
                "function_graph": [f"y = {s.get('expression')}"],
                "genetic_cross": ["the traits and their dominance"]}[s["type"]] or []
    srcs = list(s.get("element_sources") or []) + [[]] * len(elements)
    rows = []
    for i, el in enumerate(elements):
        mk = sorted(set(srcs[i])) if i < len(srcs) else []
        if not mk and s["type"] in WHOLE_OK:
            mk = s["source"]
        if not mk:
            raise DiagramError(f"'{el}' does not say which curriculum passage it comes from: every "
                               f"{'step' if s['type'] in ('flow', 'cycle') else 'element'} needs a source marker")
        bad = [m for m in mk if m not in allowed]
        if bad:
            raise DiagramError(f"'{el}' cites {', '.join('[' + b + ']' for b in bad)}, which the curriculum answer "
                               f"does not have (it has {', '.join('[' + a + ']' for a in sorted(allowed)) or 'none'})")
        rows.append((el, mk))
    if not s.get("concept"):
        raise DiagramError("the diagram does not name the one concept it shows")
    return rows


def render(spec: Any, *, label: str, provenance: dict[str, Any], allowed: set[str] | None = None) -> dict[str, Any]:
    """{"spec", "svg", "digest", "alt_text", "title", "caption", "sourced"}. Raises DiagramError.

    allowed: the source markers the curriculum answer has; when given, every
    element must cite one of them (check_sources)."""
    s = normalise(spec_from_text(spec) if not isinstance(spec, dict) else spec)
    sourced = check_sources(s, allowed) if allowed is not None else []
    body, h = DRAW[s["type"]](s)
    h = max(h, 160) + 40
    spec_digest = "sha256:" + hashlib.sha256(json.dumps(s, sort_keys=True).encode()).hexdigest()
    meta = {**provenance, "type": s["type"], "spec_digest": spec_digest, "label": label}
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {W} {h}' width='{W}' height='{h}' role='img' "
           f"aria-labelledby='t d'><title id='t'>{_e(s['title'])}</title><desc id='d'>{_e(s['alt_text'])}</desc>"
           f"<metadata>{_e(json.dumps(meta, sort_keys=True))}</metadata>"
           f"<defs><marker id='arrow' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' "
           f"orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='{LINE}'/></marker></defs>"
           f"<style>.t{{font-family:Arial,Helvetica,sans-serif;fill:{INK};dominant-baseline:middle}}.m{{text-anchor:middle}}"
           f".e{{text-anchor:end}}.w{{font-weight:bold}}.b{{fill:{FILL};stroke:{LINE};stroke-width:1.5}}"
           f".a{{stroke:{LINE};stroke-width:2;marker-end:url(#arrow)}}.g{{stroke:#eef2f7}}</style>"
           f"<rect width='{W}' height='{h}' fill='#ffffff'/>"
           + _title(s["title"])
           + body
           + f"<line x1='20' y1='{h - 30}' x2='{W - 20}' y2='{h - 30}' stroke='#d3dae3'/>"
           + _text(W / 2, h - 14, label, 11, color=MUTED, width=110, lines=1)
           + "</svg>")
    if len(svg) > MAX_SVG:
        raise DiagramError("the diagram is too detailed to draw clearly; use fewer steps, rows or labels")
    return {"spec": s, "svg": svg, "digest": "sha256:" + hashlib.sha256(svg.encode()).hexdigest(),
            "spec_digest": spec_digest, "alt_text": s["alt_text"], "title": s["title"], "caption": s["caption"],
            "sourced": sourced}
