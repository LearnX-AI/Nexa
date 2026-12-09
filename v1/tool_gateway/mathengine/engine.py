"""The deterministic math engine (NEXA-M4-006).

solve(spec, problem) takes the structured problem the agent wrote (the
"spec", see SPEC_DOC) and returns the computed result with:

- what NEXA understood the problem to be, in mathematics;
- deterministic working steps;
- an independent verification by a second method (substitution, numeric
  differentiation or integration, random-point comparison, reverse unit
  conversion), and whether it passed;
- a confidence: high only when the result is verified and every number in
  the spec appears in the problem; medium when a formula was chosen for a word
  problem; low when unverified;
- the student's answer checked against the result, when one is given.

Input is parsed with SymPy from a whitelist of characters and names only, and
every computation runs in a separate process with a time limit, so no input
can run code or hang the gateway. Nothing here calls a model.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import random
import re
from fractions import Fraction
from typing import Optional

import sympy as sp
from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                        standard_transformations)

from . import formulas as fm
from . import units as un

KINDS = ("arithmetic", "equation", "simplify", "expand", "factor", "derivative", "integral", "convert", "formula",
         "unsupported", "ambiguous")
SPEC_DOC = """{"kind": one of arithmetic | equation | simplify | expand | factor | derivative | integral | convert |
 formula | unsupported | ambiguous,
 "expression": the expression or equation, e.g. "3/4 + 2/5", "2x + 5 = 17", "x + y = 10; x - y = 2", "x^2 - 5x + 6",
 "variable": the variable to solve, differentiate or integrate for (e.g. "x"),
 "lower", "upper": limits of a definite integral,
 "value", "from_unit", "to_unit": for a unit conversion,
 "formula_id": the id of one formula from the list, "known": {"variable": "value unit", ...}, "unknown": the variable
 to find, "answer_unit": the unit wanted,
 "reason": why the problem is unsupported or ambiguous}"""
TIMEOUT_S = 8
MAX_LEN = 300
_ALLOWED_CHARS = re.compile(r"^[0-9A-Za-z_+\-*/^().,=;\s√πθλ]*$")
_FUNCS = {"sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "asin": sp.asin, "acos": sp.acos,
          "atan": sp.atan, "log": sp.log, "ln": sp.log, "exp": sp.exp, "abs": sp.Abs, "Abs": sp.Abs, "pi": sp.pi,
          "e": sp.E}
_GLOBALS = {"Integer": sp.Integer, "Float": sp.Float, "Rational": sp.Rational, "Symbol": sp.Symbol,
            "Function": sp.Function}
_TRANS = standard_transformations + (implicit_multiplication_application, convert_xor)
_NUM = re.compile(r"(?<![A-Za-z_])\d+(?:\.\d+)?")


class MathError(ValueError):
    """A problem the engine cannot or must not compute; the message says why."""


# ---------------------------------------------------------------- parsing

def _names(text: str) -> list[str]:
    return re.findall(r"[A-Za-z_]+", text)


def parse(text: str, variables: Optional[set] = None):
    """A SymPy expression from a whitelisted string. Names are single letters,
    the variables given, or the known functions and constants."""
    t = (text or "").strip().replace("√", "sqrt").replace("π", "pi").replace("×", "*").replace("÷", "/")
    t = t.replace("−", "-").replace("θ", "theta").replace("λ", "lam")
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", t)
    if not t:
        raise MathError("empty expression")
    if len(t) > MAX_LEN or not _ALLOWED_CHARS.match(t):
        raise MathError("the expression has characters NEXA does not accept")
    if "__" in t or re.search(r"[A-Za-z_]\s*\.", t):
        raise MathError("the expression has characters NEXA does not accept")
    allowed = set(_FUNCS) | (variables or set()) | {"theta", "lam"}
    for n in _names(t):
        if n not in allowed and len(n) > 1:
            raise MathError(f"unknown name in the expression: {n}")
    for m in re.finditer(r"(\^|\*\*)\s*\(?\s*(\d+)", t):
        if int(m.group(2)) > 100:
            raise MathError("exponents above 100 are not computed")
    local = dict(_FUNCS)
    for n in set(_names(t)) - set(_FUNCS):
        local[n] = sp.Symbol(n)
    try:
        return parse_expr(t, local_dict=local, global_dict=dict(_GLOBALS), transformations=_TRANS, evaluate=True)
    except Exception as exc:  # noqa: BLE001 - any parse failure is the user's expression
        raise MathError(f"NEXA could not read the expression: {text}") from exc


def _equation(text: str, variables: Optional[set] = None):
    if text.count("=") != 1:
        raise MathError("an equation needs exactly one '='")
    lhs, rhs = text.split("=")
    return sp.Eq(parse(lhs, variables), parse(rhs, variables))


def fmt(v) -> str:
    return sp.sstr(v).replace("**", "^")


def decimal(v) -> Optional[str]:
    try:
        f = sp.N(v, 15)
        return f"{float(f):.10g}" if f.is_real else None
    except Exception:  # noqa: BLE001
        return None


def _numbers(text: str) -> list[str]:
    return _NUM.findall(text or "")


def transcribed(spec: dict, problem: str) -> bool:
    """Every number in the spec appears in the problem (so the model copied,
    not invented, the numbers). Unit names (m^3, m/s^2) are not numbers."""
    probs = {str(Fraction(x)) for x in _numbers(problem)}
    parts = [str(spec.get(k) or "") for k in ("expression", "value", "lower", "upper")]
    parts += [re.match(r"\s*(-?\d+(?:\.\d+)?)", str(v)).group(1) for v in (spec.get("known") or {}).values()
              if re.match(r"\s*-?\d", str(v))]
    nums = {str(Fraction(x)) for x in _numbers(" ".join(parts))}
    trivial = {"0", "1", "2"}  # structural, e.g. the 2 in "x^2"
    return (nums - trivial) <= probs


def _terminating(v) -> bool:
    if not isinstance(v, sp.Rational) or v.q == 1:
        return False
    q = int(v.q)
    for f in (2, 5):
        while q % f == 0:
            q //= f
    return q == 1


def _rand_points(syms, n=6):
    rnd = random.Random(20261201)
    return [{s: sp.Rational(rnd.randint(-90, 90), rnd.randint(7, 13)) for s in syms} for _ in range(n)]


def _same(a, b, syms) -> bool:
    try:
        if sp.simplify(a - b) == 0:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        for p in _rand_points(syms):
            x, y = complex(sp.N(a.subs(p))), complex(sp.N(b.subs(p)))
            if abs(x - y) > 1e-8 * max(1, abs(x)):
                return False
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- operations

def _arithmetic(spec):
    e = parse(spec["expression"])
    if e.free_symbols:
        raise MathError("this has letters in it; say what to do with them (solve, simplify, …)")
    if e.has(sp.zoo, sp.oo, sp.nan) or e == sp.zoo:
        raise MathError("the expression is undefined (division by zero)")
    r = sp.nsimplify(e) if e.is_Float else sp.simplify(e)
    hi = sp.N(e, 40)
    ok = abs(sp.N(r, 40) - hi) < sp.Float("1e-25") * max(1, abs(hi))
    return {"result": r, "steps": [f"Evaluate {fmt(e)} exactly: {fmt(r)}"],
            "understood": f"{spec['expression']}", "verified": bool(ok),
            "verification": "exact value agrees with a 40-digit numerical evaluation"}


def _equation_op(spec):
    texts = [x for x in re.split(r";|\n", spec["expression"]) if x.strip()]
    eqs = [_equation(x) for x in texts]
    if any(q in (sp.true, sp.false) for q in eqs):
        raise MathError("this has no unknown: it is a statement that is " +
                        ("true" if all(q == sp.true for q in eqs) else "false"))
    syms = sorted(set().union(*[q.free_symbols for q in eqs]), key=lambda s: s.name)
    if not syms:
        raise MathError("there is nothing to solve for")
    want = [s for s in syms if s.name == spec.get("variable")] or syms
    if len(eqs) == 1 and len(want) > 1:
        raise MathError("one equation with several unknowns: say which to solve for, or give more equations")
    sols = sp.solve(eqs, want, dict=True)
    if not sols:
        return {"result": None, "no_solution": True, "steps": [f"Solve {'; '.join(texts)}: no solution"],
                "understood": "; ".join(texts), "verified": True,
                "verification": "SymPy finds no value that satisfies the equation(s)"}
    real = [s for s in sols if all(sp.im(v) == 0 for v in s.values())]
    if not real:
        return {"result": None, "no_solution": True, "steps": [f"Solve {'; '.join(texts)}: no real solution"],
                "understood": "; ".join(texts), "verified": True, "verification": "the only solutions are complex"}
    checks = []
    for s in real:
        for q in eqs:
            res = sp.simplify((q.lhs - q.rhs).subs(s))
            checks.append(res == 0 or (res.free_symbols == set() and abs(complex(sp.N(res))) < 1e-9))
    if any(v.free_symbols for s in real for v in s.values()):
        raise MathError("the solution still depends on another unknown: give more information")
    shown = [", ".join(f"{k} = {fmt(v)}" for k, v in s.items()) for s in real]
    steps = [f"Write as {'; '.join(fmt(q.lhs - q.rhs) + ' = 0' for q in eqs)}",
             f"Solve for {', '.join(s.name for s in want)}: " + " or ".join(shown)]
    steps += [f"Check: substitute {x} into the equation{'s' if len(eqs) > 1 else ''}: both sides are equal"
              for x in shown]
    return {"result": real, "steps": steps, "understood": "; ".join(texts), "verified": all(checks),
            "verification": "every solution substituted back into every equation"}


def _transform(spec, how):
    e = parse(spec["expression"])
    r = {"simplify": sp.simplify, "expand": sp.expand, "factor": sp.factor}[how](e)
    ok = _same(e, r, e.free_symbols)
    return {"result": r, "steps": [f"{how.capitalize()} {fmt(e)}: {fmt(r)}"], "understood": f"{how} {spec['expression']}",
            "verified": ok, "verification": "the result equals the original at six random points and symbolically"}


def _var(spec, e):
    v = spec.get("variable")
    syms = sorted(e.free_symbols, key=lambda s: s.name)
    if v:
        m = [s for s in syms if s.name == v]
        return m[0] if m else sp.Symbol(v)
    if len(syms) == 1:
        return syms[0]
    raise MathError("say which variable to use")


def _derivative(spec):
    e = parse(spec["expression"])
    x = _var(spec, e)
    d = sp.simplify(sp.diff(e, x))
    ok = True
    for p in _rand_points([x], 4):
        x0 = p[x]
        h = sp.Rational(1, 10**6)
        num = (e.subs(x, x0 + h) - e.subs(x, x0 - h)) / (2 * h)
        a, b = complex(sp.N(num, 30)), complex(sp.N(d.subs(x, x0), 30))
        if not (abs(a - b) < 1e-5 * max(1, abs(b))):
            ok = False
    return {"result": d, "steps": [f"Differentiate {fmt(e)} with respect to {x}: {fmt(d)}"],
            "understood": f"d/d{x} ({spec['expression']})", "verified": ok,
            "verification": "agrees with a numerical derivative at four random points"}


def _integral(spec):
    e = parse(spec["expression"])
    x = _var(spec, e)
    if spec.get("lower") not in (None, "") and spec.get("upper") not in (None, ""):
        lo, hi = parse(str(spec["lower"])), parse(str(spec["upper"]))
        v = sp.simplify(sp.integrate(e, (x, lo, hi)))
        if v.has(sp.Integral):
            raise MathError("NEXA cannot compute this integral exactly")
        import mpmath
        f = sp.lambdify(x, e, "mpmath")
        q = mpmath.quad(f, [float(lo), float(hi)])
        ok = abs(complex(sp.N(v)) - complex(q)) < 1e-8 * max(1, abs(complex(q)))
        return {"result": v, "steps": [f"Integrate {fmt(e)} from {fmt(lo)} to {fmt(hi)}: {fmt(v)}"],
                "understood": f"∫ {spec['expression']} d{x} from {spec['lower']} to {spec['upper']}", "verified": ok,
                "verification": "agrees with numerical integration"}
    F = sp.integrate(e, x)
    if F.has(sp.Integral):
        raise MathError("NEXA cannot integrate this exactly")
    ok = _same(sp.diff(F, x), e, {x})
    return {"result": F, "plus_c": True, "steps": [f"Integrate {fmt(e)} with respect to {x}: {fmt(F)} + C",
                                                    f"Check: d/d{x} of {fmt(F)} is {fmt(sp.simplify(sp.diff(F, x)))}"],
            "understood": f"∫ {spec['expression']} d{x}", "verified": ok,
            "verification": "differentiating the result gives back the integrand"}


def _quantity(text: str) -> tuple[Fraction, str]:
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(.*?)\s*", str(text))
    if not m:
        raise MathError(f"not a quantity with a number: {text}")
    return Fraction(m.group(1)), m.group(2)


def _convert(spec):
    val = Fraction(str(spec["value"]).strip())
    src, dst = spec["from_unit"], spec["to_unit"]
    try:
        r = un.convert(val, src, dst)
        back = un.convert(r, dst, src)
    except un.UnitError as exc:
        raise MathError(str(exc)) from exc
    rv = sp.Rational(r.numerator, r.denominator)
    return {"result": rv, "unit": dst, "steps": [f"{fmt(sp.Rational(val.numerator, val.denominator))} {src} = {fmt(rv)} {dst}"],
            "understood": f"convert {spec['value']} {src} to {dst}", "verified": back == val,
            "verification": "converting the result back gives the original value exactly"}


# Answers in the units of the question (NEXA-M4-009 D-06, live 9 Dec): a triangle given in cm has its area in
# cm^2 (30 cm^2, not 0.003 m^2), 120 km in 2 h is 60 km/h (not 16.7 m/s). Only for lengths, areas, volumes,
# times, speeds, accelerations and masses, and only when the question uses one unit for each of length, time
# and mass; derived units (N, J, W, Pa ...) stay as the formula gives them.
_BASE = {0: "m", 1: "kg", 2: "s"}


_SPOKEN = {"m^2": r"m\^?2|m²|square met", "cm^2": r"cm\^?2|cm²|square cent", "m^3": r"m\^?3|m³|cubic met",
           "km/h": r"km/h|kph|kilomet\w* per hour", "m/s": r"m/s|met\w* per second", "J": r"\bj\b|joule",
           "N": r"\bn\b|newton", "W": r"\bw\b|watt", "kg": r"\bkg\b|kilogram", "s": r"\bs\b|second",
           "min": r"\bmin|minute", "h": r"\bh\b|hour"}


def _mentions(problem: str, unit: str) -> bool:
    """Does the problem ask for (or name) this unit? Without the problem text, trust the spec."""
    if not problem:
        return True
    u = unit.replace(" ", "")
    spaced = r"\s*".join(re.escape(c) for c in u)          # "g/cm^3" also matches "g / cm^3"
    if re.search(r"(?<![A-Za-z])" + spaced + r"(?![A-Za-z])", problem, re.I):
        return True
    return bool(re.search(_SPOKEN.get(u, r"(?!x)x"), problem, re.I))


def _natural_unit(out_unit: str, known: dict) -> Optional[str]:
    if not out_unit:
        return None
    try:
        _, dim = un.parse(out_unit)
    except un.UnitError:
        return None
    if any(dim[3:]) or out_unit not in ("m", "m^2", "m^3", "s", "m/s", "m/s^2", "kg"):
        return None
    chosen: dict[int, str] = {}
    for text in known.values():
        try:
            _, unit = _quantity(text)
            f, d = un.parse(unit)
        except (MathError, un.UnitError):
            continue
        name = un.ALIASES.get(unit.strip()) or unit.strip()
        if name not in un.UNITS or "/" in name:
            if "/" in unit:                      # a rate given as km/h: use its parts
                a, _, b = unit.partition("/")
                for part in (a, b):
                    n = un.ALIASES.get(part.strip()) or part.strip()
                    if n in un.UNITS:
                        nd = un.UNITS[n][1]
                        idx = [i for i, x in enumerate(nd) if x]
                        if len(idx) == 1 and nd[idx[0]] == 1 and idx[0] in _BASE:
                            if chosen.get(idx[0], n) != n:
                                return None
                            chosen[idx[0]] = n
            continue
        idx = [i for i, x in enumerate(d) if x]
        if len(idx) == 1 and d[idx[0]] in (1, 2, 3) and idx[0] in _BASE:
            if chosen.get(idx[0], name) != name:
                return None                      # two units for one quantity: keep SI
            chosen[idx[0]] = name
    num, den = [], []
    for i, p in enumerate(dim[:3]):
        if not p:
            continue
        u = chosen.get(i, _BASE[i])
        (num if p > 0 else den).append(u + (f"^{abs(p)}" if abs(p) != 1 else ""))
    if not num:
        return None
    unit = "*".join(num) + ("/" + "*".join(den) if den else "")
    if den and unit not in ("km/h", "m/s", "cm/s", "km/h^2", "cm/s^2"):
        return None                              # an unusual rate (km/min): keep SI
    return unit if unit != out_unit else None


def _formula(spec):
    f = fm.FORMULAS.get(str(spec.get("formula_id") or ""))
    if f is None:
        raise MathError("this needs a formula NEXA has not verified; ask your teacher which formula to use")
    syms = {k: sp.Symbol(k) for k in f.variables}
    lhs, rhs = f.equation.split("=")
    eq = sp.Eq(parse(lhs, set(syms)), parse(rhs, set(syms)))

    def var(name: str) -> str:
        n = str(name or "").strip()
        if n in f.variables:
            return n
        low = {k.lower(): k for k in f.variables}
        if n.lower() in low:
            return low[n.lower()]
        for k, (meaning, _) in f.variables.items():
            if n and (n.lower() == meaning.lower() or n.lower().replace("_", " ") in meaning.lower()):
                return k
        return n
    unknown = var(spec.get("unknown"))
    if unknown not in f.variables:
        raise MathError(f"'{unknown}' is not a variable of {f.name} ({', '.join(f.variables)})")
    known = {var(k): v for k, v in (spec.get("known") or {}).items()}
    missing = [k for k in f.variables if k != unknown and k not in known]
    if missing:
        raise MathError(f"{f.name} needs {', '.join(f'{k} ({f.variables[k][0]})' for k in missing)}, which the problem does not give")
    values, shown = {}, []
    for k, text in known.items():
        if k not in f.variables:
            raise MathError(f"'{k}' is not a variable of {f.name}")
        q, unit = _quantity(text)
        want_unit = f.variables[k][1]
        if want_unit:
            if not unit:
                raise MathError(f"give a unit for {f.variables[k][0]} ({k})")
            try:
                if want_unit == "K" and "change" in f.variables[k][0] and unit in ("°C", "degC", "C°"):
                    si = q  # a temperature change in °C is the same size in K
                else:
                    si = un.convert(q, unit, want_unit)
            except un.UnitError as exc:
                raise MathError(f"{f.variables[k][0]}: {exc}") from exc
        else:
            si = q
        values[syms[k]] = sp.Rational(si.numerator, si.denominator)
        shown.append(f"{k} = {text}" + (f" = {fmt(values[syms[k]])} {want_unit}" if want_unit and unit != want_unit else ""))
    sols = sp.solve(eq, syms[unknown], dict=True)
    if not sols:
        raise MathError(f"{f.name} cannot be rearranged for {unknown}")
    vals = [sp.nsimplify(sp.simplify(s[syms[unknown]].subs(values))) for s in sols]
    vals = [v for v in vals if v.is_real and (len(vals) == 1 or v >= 0)] or vals
    v = vals[0]
    out_unit = f.variables[unknown][1]
    # An answer unit the problem does not ask for (the model copies "answer_unit" from its examples:
    # "m^2" for a triangle in cm, live 9 Dec) does not override the question's own units.
    asked = str(spec.get("answer_unit") or "").strip()
    if asked and asked.replace(" ", "") == (out_unit or "").replace(" ", "") and \
            not _mentions(spec.get("_problem") or "", asked):
        asked = ""                               # only the formula's SI default, not asked for
    natural = None if asked else _natural_unit(out_unit, known)
    ans_unit = (asked or natural or out_unit or "").strip()
    if out_unit and ans_unit and ans_unit != out_unit:
        try:
            fs, ds = un.parse(out_unit)
            fd, dd = un.parse(ans_unit)
        except un.UnitError as exc:
            raise MathError(f"the answer cannot be given in {ans_unit}: {exc}") from exc
        if ds != dd:
            raise MathError(f"{f.variables[unknown][0]} cannot be given in {ans_unit} ({un.describe(dd)}): "
                            f"it is measured in {out_unit} ({un.describe(ds)})")
        k = fs / fd
        final = sp.nsimplify(v * sp.Rational(k.numerator, k.denominator))
    else:
        final, ans_unit = v, out_unit
    residual = sp.simplify((eq.lhs - eq.rhs).subs(values).subs(syms[unknown], v))
    ok = residual == 0 or abs(complex(sp.N(residual))) < 1e-9
    rearranged = sp.Eq(syms[unknown], sols[0][syms[unknown]])
    steps = [f"Formula ({f.name}): {f.equation.replace('**', '^')}",
             f"Rearrange for {unknown}: {fmt(rearranged.lhs)} = {fmt(rearranged.rhs)}",
             "Substitute: " + "; ".join(shown),
             f"{unknown} = {fmt(v)} {out_unit}".rstrip()]
    if natural:
        # Worked in the question's own units: no detour through SI for the learner.
        steps[2:] = ["Substitute: " + "; ".join(f"{k} = {t}" for k, t in known.items()),
                     f"{unknown} = {fmt(final)} {ans_unit}"]
    elif ans_unit != out_unit:
        steps.append(f"Convert: {fmt(v)} {out_unit} = {fmt(final)} {ans_unit}")
    return {"result": final, "unit": ans_unit, "formula": f.id, "steps": steps,
            "understood": f"{f.name}: {f.equation.replace('**', '^')}, find {unknown} ({f.variables[unknown][0]}) "
                          f"given " + ", ".join(f"{k} = {t}" for k, t in known.items()),
            "verified": bool(ok), "verification": "the answer and the given values satisfy the formula"}


OPS = {"arithmetic": _arithmetic, "equation": _equation_op, "derivative": _derivative, "integral": _integral,
       "convert": _convert, "formula": _formula,
       "simplify": lambda s: _transform(s, "simplify"), "expand": lambda s: _transform(s, "expand"),
       "factor": lambda s: _transform(s, "factor")}



# ---------------------------------------------------------------- the model's spec, normalised

_KIND_ALIASES = {"calculate": "arithmetic", "compute": "arithmetic", "evaluate": "arithmetic", "calculation": "arithmetic",
                 "solve": "equation", "equations": "equation", "simultaneous": "equation", "system": "equation",
                 "simplification": "simplify", "expansion": "expand", "factorise": "factor", "factorize": "factor",
                 "factorisation": "factor", "factorization": "factor", "differentiate": "derivative",
                 "differentiation": "derivative", "integrate": "integral", "integration": "integral",
                 "conversion": "convert", "unit_conversion": "convert", "units": "convert", "unit": "convert"}


def _formula_id(name: str) -> Optional[str]:
    """A formula id the model wrote, matched to the table: exactly, by a close
    spelling, or by the formula's name ("percentage_yield" -> percent_yield)."""
    import difflib
    n = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    if not n:
        return None
    if n in fm.FORMULAS:
        return n
    names = {re.sub(r"[^a-z0-9]+", "_", f.name.lower()).strip("_"): f.id for f in fm.FORMULAS.values()}
    if n in names:
        return names[n]
    close = difflib.get_close_matches(n, list(fm.FORMULAS) + list(names), n=1, cutoff=0.75)
    return (names.get(close[0]) or close[0]) if close else None


def normalise(spec: dict) -> dict:
    """The structured problem as the engine needs it, from what the model
    wrote: kind synonyms, a formula id used as the kind, field aliases, a
    conversion written as one phrase, "dx" in an integral. Nothing is added
    that the model did not write."""
    s = {k: v for k, v in spec.items()}
    kind = str(s.get("kind") or "").strip().lower()
    kind = _KIND_ALIASES.get(kind, kind)
    if kind not in KINDS and _formula_id(kind):
        s.setdefault("formula_id", kind)
        kind = "formula"
    s["kind"] = kind
    if kind == "formula" and s.get("formula_id"):
        s["formula_id"] = _formula_id(str(s["formula_id"])) or s["formula_id"]
    for a, b in (("from", "from_unit"), ("unit_from", "from_unit"), ("from_units", "from_unit"), ("to", "to_unit"),
                 ("unit_to", "to_unit"), ("to_units", "to_unit"), ("target_unit", "to_unit"), ("unit", "from_unit"),
                 ("given", "known"), ("knowns", "known"), ("values", "known"), ("find", "unknown"),
                 ("target", "unknown"), ("unit_answer", "answer_unit"), ("answer_units", "answer_unit"),
                 ("formula", "formula_id"), ("id", "formula_id"), ("var", "variable"), ("respect_to", "variable"),
                 ("from_value", "value"), ("quantity", "value")):
        if a in s and b not in s:
            s[b] = s.pop(a)
    if kind == "convert":
        text = " ".join(str(s.get(k) or "") for k in ("value", "expression")).strip()
        m = re.match(r"\s*(-?\d+(?:\.\d+)?)\s*([^\d].*?)?\s*(?:\b(?:to|in|into|as)\b\s*(.+))?\s*$", text)
        if m:
            s["value"] = m.group(1)
            if m.group(2) and not s.get("from_unit"):
                s["from_unit"] = m.group(2).strip()
            if m.group(3) and not s.get("to_unit"):
                s["to_unit"] = m.group(3).strip()
    if kind == "integral" and s.get("expression"):
        e = str(s["expression"]).replace("∫", "")
        s["expression"] = re.sub(r"\s*\*?\s*d\s*([a-z])\s*$", "", e).strip() or e
    if isinstance(s.get("known"), dict):
        s["known"] = {str(k): (f"{v}" if not isinstance(v, str) else v) for k, v in s["known"].items()}
    return s


def _numbers_in_spec(spec: dict) -> set:
    parts = [str(spec.get(k) or "") for k in ("expression", "value", "lower", "upper")]
    parts += [re.match(r"\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", str(v)).group(1)
              for v in (spec.get("known") or {}).values() if re.match(r"\s*-?\d", str(v))]
    return {Fraction(x) for x in _NUM.findall(" ".join(parts))}


def invented_numbers(spec: dict, problem: str) -> list[str]:
    """Numbers in the structured problem that the problem does not give (and
    that are not a percentage, a power of ten of one it gives, or a small
    structural number like the 2 in x^2)."""
    have = {Fraction(x) for x in _NUM.findall(problem.replace(",", "") or "")}
    ok = set(have) | {n / 100 for n in have} | {n * 100 for n in have} | {Fraction(k) for k in range(0, 5)}
    return sorted(str(n) for n in _numbers_in_spec(spec) - ok)

# ---------------------------------------------------------------- the student's answer

def _check_answer(out: dict, answer: str) -> dict:
    """Is the student's answer equal to the computed result? Numbers within
    0.5% (rounding) count as equal; expressions must be equal symbolically."""
    a = (answer or "").strip()
    if not a or a.lower() in ("none", "-"):
        return {}
    res = out.get("_raw")
    if out.get("no_solution"):
        return {"correct": bool(re.search(r"\bno\b.*\bsolution|\bnone\b|\bno real\b", a, re.I)), "student_answer": a}
    try:
        if isinstance(res, list):  # equation solutions
            given = {}
            def num_or_expr(v: str):
                m = re.fullmatch(r"\s*([-+]?\d+(?:\.\d+)?(?:/\d+)?)\s*[A-Za-z°/^0-9]*\s*", v)
                return sp.nsimplify(m.group(1)) if m else parse(v)
            for part in re.split(r",|\band\b|;|\bor\b", a):
                if "=" in part:
                    k, v = part.split("=", 1)
                    given[k.strip()] = num_or_expr(v)
                elif part.strip():
                    given["_"] = num_or_expr(part)
            def close(g, v):
                # equal, or within rounding (0.5%) when the student wrote a decimal
                if _same(g, v, set()):
                    return True
                try:
                    x, y = complex(sp.N(g)), complex(sp.N(v))
                    return abs(x - y) <= max(5e-3 * abs(y), 1e-9)
                except Exception:  # noqa: BLE001
                    return False
            for s in res:
                if all(given.get(k.name, given.get("_")) is not None and close(given.get(k.name, given.get("_")), v)
                       for k, v in s.items()):
                    return {"correct": True, "student_answer": a}
            return {"correct": False, "student_answer": a}
        q = a.split("=")[-1].strip() if "=" in a else a
        if out.get("unit"):
            m = re.match(r"\s*([-+]?\d+(?:\.\d+)?(?:/\d+)?)", q.replace(",", ""))
            if not m:
                return {"correct": None, "student_answer": a, "note": "no number in the answer"}
            given = sp.nsimplify(m.group(1))
        else:
            given = parse(q, set())
        if res is None:
            return {"correct": False, "student_answer": a}
        if getattr(res, "free_symbols", set()):
            syms = res.free_symbols | given.free_symbols
            ok = _same(given, res, syms)
            if not ok and out.get("plus_c"):
                # an antiderivative: equal up to a constant when the derivatives agree
                x = sorted(res.free_symbols, key=lambda v: v.name)
                ok = bool(x) and _same(sp.diff(given, x[0]), sp.diff(res, x[0]), syms)
            return {"correct": bool(ok), "student_answer": a}
        g, r = complex(sp.N(given)), complex(sp.N(res))
        return {"correct": abs(g - r) <= max(5e-3 * abs(r), 1e-9), "student_answer": a}
    except Exception:  # noqa: BLE001
        return {"correct": None, "student_answer": a, "note": "NEXA could not read the answer as a number or expression"}


# ---------------------------------------------------------------- entry points

def _run(spec: dict, problem: str, answer: str, leak_text: str = "") -> dict:
    spec = normalise(spec)
    kind = spec.get("kind")
    if kind in ("unsupported", "ambiguous"):
        return {"status": kind, "kind": kind, "reason": spec.get("reason") or "", "confidence": "none"}
    if kind not in OPS:
        return {"status": "unsupported", "kind": str(kind), "reason": f"unknown kind {kind!r}", "confidence": "none"}
    if problem:
        extra = invented_numbers(spec, problem)
        if extra:
            # No fabricated values: the model would have to add numbers the problem does not give.
            return {"status": "ambiguous", "kind": kind, "confidence": "none",
                    "reason": f"solving it would need values the problem does not give ({', '.join(extra)}); "
                              "give every value needed"}
    try:
        out = OPS[kind]({**spec, "_problem": problem} if kind == "formula" else spec)
    except MathError as exc:
        return {"status": "unsupported", "kind": kind, "reason": str(exc), "confidence": "none"}
    except (ZeroDivisionError, ValueError, TypeError, NotImplementedError) as exc:
        return {"status": "unsupported", "kind": kind, "reason": f"NEXA cannot compute this: {type(exc).__name__}",
                "confidence": "none"}
    res = out["result"]
    out["_raw"] = res
    if out.get("no_solution") and problem and not re.search(r"=|\bsolve\b|\bequation", problem, re.I):
        # A word problem whose translation has no solution was probably misread or lacks information.
        return {"status": "ambiguous", "kind": kind, "confidence": "none",
                "reason": "NEXA's reading of the problem has no solution, so some information is probably missing"}
    if out.get("no_solution"):
        text = "No real solution." if "real" in out["steps"][0] else "No solution."
        exact, dec = text, None
    elif isinstance(res, list):
        exact = " or ".join(", ".join(f"{k} = {fmt(v)}" for k, v in s.items()) for s in res)
        dec = " or ".join(", ".join(f"{k} = {decimal(v)}" for k, v in s.items()) for s in res)
        dec = None if dec == exact or "None" in dec else dec.replace(" = ", " ≈ ")
    elif kind in ("convert", "formula") and _terminating(res):
        exact, dec = decimal(res), None  # 373.15 K reads better than 7463/20 K; it is exact
    else:
        exact = fmt(res) + (" + C" if out.get("plus_c") else "")
        dec = decimal(res) if not res.free_symbols else None
        dec = None if dec is not None and dec == exact else dec
    unit = out.get("unit") or ""
    copied = transcribed(spec, problem) if problem else True
    if not out["verified"]:
        conf = "low"
    elif kind == "formula":
        conf = "medium" if copied else "low"
    else:
        conf = "high" if copied else "medium"
    check = _check_answer(out, answer)
    show = f"{exact} {unit}".strip()
    if dec and dec.replace("≈", "=") != exact and not out.get("no_solution"):
        show += f" (≈ {dec}{' ' + unit if unit else ''})"
    text = (f"Result: {show}\nUnderstood as: {out['understood']}\nVerified: "
            f"{'yes' if out['verified'] else 'NO'} ({out['verification']})\nConfidence: {conf}"
            + (f"\nYour answer {check['student_answer']}: " + ("correct" if check.get("correct") else
               ("not correct" if check.get("correct") is False else "could not be read")) if check else ""))
    leaked = None
    if leak_text:
        # Does a hint or feedback give the result away? Numbers of the result that the problem and the student's
        # answer do not contain must not appear in it.
        given = set(_NUM.findall((problem or "") + " " + (answer or "")))
        key = set(_NUM.findall(exact if not out.get("no_solution") else "")) - given - {"0", "1", "2"}
        if dec:
            key |= {d for d in _NUM.findall(dec) if len(d) > 2} - given
        leaked = bool(key & set(_NUM.findall(leak_text)))
    return {"status": "solved", "kind": kind, "result": show, "leaked": leaked, "exact": exact, "decimal": dec, "unit": unit,
            "understood": out["understood"], "steps": out["steps"], "steps_text": "\n".join(f"{i}. {s}" for i, s in
                                                                                          enumerate(out["steps"], 1)),
            "first_step": out["steps"][0] if len(out["steps"]) > 1 else f"Start from: {out['understood']}",
            "verified": bool(out["verified"]), "verification": out["verification"], "confidence": conf,
            "numbers_from_problem": copied, "formula": out.get("formula"), "answer_check": check,
            "answer_correct": check.get("correct") if check else None, "text": text}


def _child(conn, spec, problem, answer, leak_text=""):
    try:
        conn.send(_run(spec, problem, answer, leak_text))
    except Exception as exc:  # noqa: BLE001
        conn.send({"status": "unsupported", "kind": spec.get("kind"), "reason": f"NEXA cannot compute this: "
                   f"{type(exc).__name__}", "confidence": "none"})
    finally:
        conn.close()


def solve(spec: dict, problem: str = "", answer: str = "", timeout_s: float = TIMEOUT_S, isolate: bool = True,
          leak_text: str = "") -> dict:
    """The engine's entry point. isolate=True runs the computation in a child
    process that is killed after timeout_s."""
    if not isinstance(spec, dict):
        return {"status": "unsupported", "kind": None, "reason": "no structured problem", "confidence": "none"}
    if not isolate:
        return _run(spec, problem, answer, leak_text)
    ctx = mp.get_context("fork")
    parent, child = ctx.Pipe(duplex=False)
    p = ctx.Process(target=_child, args=(child, spec, problem, answer, leak_text), daemon=True)
    p.start()
    child.close()
    try:
        if parent.poll(timeout_s):
            return parent.recv()
        return {"status": "unsupported", "kind": spec.get("kind"), "reason": f"the computation took longer than "
                f"{timeout_s:g} s and was stopped", "confidence": "none"}
    finally:
        if p.is_alive():
            p.kill()
        p.join(1)
        parent.close()


def spec_from_text(text: str) -> dict:
    """The agent's reply as a spec: the first JSON object in it."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {"kind": "unsupported", "reason": "the problem could not be put into mathematics"}
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"kind": "unsupported", "reason": "the problem could not be put into mathematics"}
    return d if isinstance(d, dict) else {"kind": "unsupported", "reason": "no structured problem"}
