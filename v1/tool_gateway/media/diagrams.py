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
TYPES = ("flow", "cycle", "concept_map", "number_line", "bar_chart", "table", "function_graph")
ALIASES = {"process": "flow", "flowchart": "flow", "sequence": "flow", "steps": "flow", "timeline": "flow",
           "life_cycle": "cycle", "lifecycle": "cycle", "cycle_diagram": "cycle",
           "mind_map": "concept_map", "concept": "concept_map", "spider": "concept_map", "web": "concept_map",
           "numberline": "number_line", "bar": "bar_chart", "chart": "bar_chart", "column_chart": "bar_chart",
           "graph": "function_graph", "function": "function_graph", "plot": "function_graph", "line_graph":
           "function_graph", "grid": "table"}


class DiagramError(Exception):
    """The spec cannot be drawn; the message says why."""


# ---------------------------------------------------------------- spec

def _label(v: Any, what: str = "label") -> str:
    s = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    if not s:
        raise DiagramError(f"an empty {what}")
    return s[:MAX_LABEL]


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


def spec_from_text(text: str) -> dict:
    """The agent's reply as a spec: the first JSON object in it."""
    if isinstance(text, dict):
        return text
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise DiagramError("the reply has no diagram spec (a JSON object)")
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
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
                           "caption": str(s.get("caption") or "").strip()[:300],
                           "alt_text": str(s.get("alt_text") or s.get("alt") or s.get("description") or "").strip()[:500]}
    if t in ("flow", "cycle"):
        items = _list(s, "steps", "stages", "items", "nodes", "events", "labels")
        items = [_label(x.get("label") or x.get("name") or x.get("text")) if isinstance(x, dict) else _label(x)
                 for x in items]
        if not 2 <= len(items) <= 10:
            raise DiagramError(f"a {t} diagram has 2 to 10 steps, not {len(items)}")
        out["steps"] = items
    elif t == "concept_map":
        out["centre"] = _label(s.get("centre") or s.get("center") or s.get("central") or s.get("topic")
                               or s.get("title"), "centre")
        br = _list(s, "branches", "ideas", "nodes", "items", "labels")
        br = [_label(x.get("label") or x.get("name")) if isinstance(x, dict) else _label(x) for x in br]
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
                lab = str(p.get("label") or "").strip()[:30]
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
        rows = [[str(c)[:40] for c in (r if isinstance(r, list) else list(r.values()) if isinstance(r, dict) else [r])]
                for r in rows]
        if any(len(r) != len(cols) for r in rows):
            raise DiagramError("every table row has one cell per column")
        cols = [str(c if c is not None else "").strip()[:40] for c in cols]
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
    if not out["alt_text"]:
        out["alt_text"] = _alt(out)
    return out


def _alt(s: dict) -> str:
    t = s["type"]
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
    if len(out) > lines:
        out = out[:lines]
        out[-1] = out[-1][: max(0, width - 1)] + "…"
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


def _box(cx: float, cy: float, w: float, h: float, label: str, fill: str = FILL) -> str:
    f = "" if fill == FILL else f" style='fill:{fill}'"
    return (f"<rect class='b' x='{cx - w / 2:.0f}' y='{cy - h / 2:.0f}' width='{w:.0f}' height='{h:.0f}' rx='10'{f}/>"
            + _text(cx, cy, label, 14, width=int(w / 8)))


def _arrow(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"<line class='a' x1='{x1:.0f}' y1='{y1:.0f}' x2='{x2:.0f}' y2='{y2:.0f}'/>"


# ---------------------------------------------------------------- the types

def _flow(s: dict) -> tuple[str, int]:
    n, per = len(s["steps"]), 4
    rows = math.ceil(n / per)
    bw, bh, gx, gy = 140, 70, 40, 50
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
    bw, bh = 140, 64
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
    out.append(_box(cx, cy, 170, 76, s["centre"], fill="#d9e8f5"))
    for (x, y), b in zip(pts, s["branches"]):
        out.append(_box(x, y, 150, 62, b))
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
            out.append(_text(X(p["value"]), y - 30 - (i % 2) * 22, p["label"], 13, color=ACCENT, width=14, lines=1))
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
    left, top, rh = 30, 70, 40
    cw = (W - 2 * left) / len(cols)
    out = []
    for r in range(len(rows) + 1):
        y = top + r * rh
        fill = "#d9e8f5" if r == 0 else ("#ffffff" if r % 2 else FILL)
        out.append(f"<rect x='{left}' y='{y}' width='{W - 2 * left}' height='{rh}' fill='{fill}' stroke='{LINE}' stroke-width='1'/>")
        cells = cols if r == 0 else rows[r - 1]
        for c, val in enumerate(cells):
            out.append(_text(left + c * cw + cw / 2, y + rh / 2, val, 13, weight="bold" if r == 0 else "normal",
                             width=max(6, int(cw / 7.5)), lines=1))
    for c in range(1, len(cols)):
        x = left + c * cw
        out.append(f"<line x1='{x:.1f}' y1='{top}' x2='{x:.1f}' y2='{top + (len(rows) + 1) * rh}' stroke='{LINE}' stroke-width='1'/>")
    return "".join(out), top + (len(rows) + 1) * rh + 30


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


DRAW = {"flow": _flow, "cycle": _cycle, "concept_map": _concept, "number_line": _number_line, "bar_chart": _bar,
        "table": _table, "function_graph": _graph}


MAX_SVG = 7000      # a run keeps each value under 8,000 characters


def render(spec: Any, *, label: str, provenance: dict[str, Any]) -> dict[str, Any]:
    """{"spec", "svg", "digest", "alt_text", "title", "caption"}. Raises DiagramError."""
    s = normalise(spec_from_text(spec) if not isinstance(spec, dict) else spec)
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
           + _text(W / 2, 34, s["title"], 20, weight="bold", width=60, lines=1)
           + body
           + f"<line x1='20' y1='{h - 30}' x2='{W - 20}' y2='{h - 30}' stroke='#d3dae3'/>"
           + _text(W / 2, h - 14, label, 11, color=MUTED, width=110, lines=1)
           + "</svg>")
    if len(svg) > MAX_SVG:
        raise DiagramError("the diagram is too detailed to draw clearly; use fewer steps, rows or labels")
    return {"spec": s, "svg": svg, "digest": "sha256:" + hashlib.sha256(svg.encode()).hexdigest(),
            "spec_digest": spec_digest, "alt_text": s["alt_text"], "title": s["title"], "caption": s["caption"]}
