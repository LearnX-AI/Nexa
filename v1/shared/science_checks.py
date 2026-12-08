"""Science checks on generated curriculum text (NEXA-M4-007 root-cause fix).

The root-cause analysis of 7 Dec 2026 found that scientific errors enter at
the AI summary step, from correct sources, and that changing the model's
instruction does not stop them reliably (the same question gave the error in
0 of 5 and then 4 of 5 answers). These checks do not depend on the model:

- acids and bases: a known base listed as an acid (or a known acid as a base),
  in a sentence list or in a table about acids (or bases);
- genetic crosses: a Punnett square that does not match the cross it is drawn
  for (recomputed with NEXA's cross calculator), or a ratio stated for a
  cross that is not its result.

The term lists are expert rules, to be validated by the subject teachers and
extended from their verified corrections (version-controlled, item 4).
Shared by the Knowledge Service (every agent's curriculum answers) and the
evaluation tools.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Optional

from . import genetics as G

SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")

# Common acids and bases at secondary level (formula or name). Expert rules: teacher-validated.
BASES = [r"NaOH", r"KOH", r"LiOH", r"Ca\(OH\)2", r"Mg\(OH\)2", r"Ba\(OH\)2", r"Sr\(OH\)2", r"CsOH", r"NH3",
         r"NH4OH", r"Al\(OH\)3", r"sodium hydroxide", r"potassium hydroxide", r"calcium hydroxide",
         r"magnesium hydroxide", r"barium hydroxide", r"ammonia(?! ?gas)", r"lithium hydroxide"]
ACIDS = [r"HCl", r"HNO3", r"H2SO4", r"HBr", r"HI", r"HClO4", r"CH3COOH", r"H2CO3", r"HF", r"H3PO4", r"HCOOH",
         r"hydrochloric acid", r"sulfuric acid", r"sulphuric acid", r"nitric acid", r"ethanoic acid",
         r"acetic acid", r"carbonic acid", r"hydrofluoric acid", r"phosphoric acid", r"citric acid"]
BASE_RE = re.compile(r"(?<![A-Za-z0-9(])(" + "|".join(BASES) + r")(?![A-Za-z0-9])", re.I)
ACID_RE = re.compile(r"(?<![A-Za-z0-9(])(" + "|".join(ACIDS) + r")(?![A-Za-z0-9])")
# " are" introduces a list only when a known acid or base follows at once ("strong acids are HCl, ...");
# " is" never does ("when base is added, H2CO3 neutralizes it": a false alarm on 7 Dec).
_TERMS = "|".join(BASES + ACIDS)
LIST_INTRO = (r"(?:,? such as| include[sd]?| including| like| are(?=\s+(?:" + _TERMS + r"))|:| e\.g\.?,?"
              r"|,? for example,?| examples? (?:are|include)?:?)")


@dataclass
class Issue:
    kind: str           # acid_base | punnett | ratio
    start: int          # span of the block (sentence or table) in the text
    end: int
    why: str


def _norm(text: str) -> str:
    return (text or "").translate(SUB)


def _labelled(cell: str, m: re.Match, word: str) -> bool:
    """The term is labelled with its class right after it, e.g. 'NaOH (base)'."""
    return bool(re.match(r"\s*\(\s*(a\s+)?(strong\s+|weak\s+)?" + word, cell[m.end():], re.I))


# ---------------------------------------------------------------- tables

# Markdown tables, and plain-text grids ("T| TT | Tt", in or out of a code block) with their
# rule lines ("---------"): live 7 Dec, a wrong test cross was rewritten as a plain-text grid.
TABLE = re.compile(r"(?:^(?:[^\n|]*\|[^\n]*|[ \t]*[-=+:|]{3,}[ \t]*)$\n?){2,}", re.M)
RULE = re.compile(r"[\s|:\-=+]+")


def _cells(line: str) -> list[str]:
    s = line.strip()
    s = s[1:] if s.startswith("|") else s
    s = s[:-1] if s.endswith("|") else s
    return [c.strip().strip("*`").strip() for c in s.split("|")]


def _tables(text: str):
    for m in TABLE.finditer(text):
        lines = [x for x in m.group(0).splitlines() if x.strip() and not RULE.fullmatch(x)]
        rows = [_cells(x) for x in lines]
        if len(rows) >= 2 and sum(1 for x in lines if "|" in x) >= 2:
            # a header without its empty corner cell (" | T | t" over "T| TT | Tt")
            width = max(len(r) for r in rows[1:])
            if len(rows[0]) == width - 1:
                rows[0] = [""] + rows[0]
            yield m.start(), m.end(), rows


def _acid_base_tables(t: str) -> list[Issue]:
    out = []
    for s, e, rows in _tables(t):
        before = t[max(0, s - 200):s].lower()
        ctx = before.splitlines()[-3:] if before else []
        ctx = " ".join(ctx)
        head = [h.lower() for h in rows[0]]
        cols = {}
        for i, h in enumerate(head):
            if "acid" in h and not re.search(r"base|alkali", h):
                cols[i] = "acid"
            elif re.search(r"base|alkali", h) and "acid" not in h:
                cols[i] = "base"
        if not cols and "acid" in ctx and not re.search(r"base|alkali", ctx):
            cols = {i: "acid" for i in range(1, len(head))}
        for r in rows[1:]:
            label = r[0].lower() if r else ""
            for i, c in enumerate(r):
                kind = cols.get(i)
                if "acid" in label and not re.search(r"base|alkali", label) and i > 0:
                    kind = kind or "acid"
                if kind == "acid":
                    for m in BASE_RE.finditer(c):
                        if not _labelled(c, m, "(base|alkali)"):
                            out.append(Issue("acid_base", s, e, f"{m.group(0)} is a base, listed in a table of acids"))
                elif kind == "base":
                    for m in ACID_RE.finditer(c):
                        if not _labelled(c, m, "acid"):
                            out.append(Issue("acid_base", s, e, f"{m.group(0)} is an acid, listed in a table of bases"))
    return out


# ---------------------------------------------------------------- sentences

SENT = re.compile(r"[^.\n]+(?:\.(?!\d)|\n|$)")


def _acid_base_sentences(t: str, skip: list[tuple[int, int]]) -> list[Issue]:
    """'strong acids include HCl, H2SO4 and NaOH': a list introduced as acids
    (or bases) running to the next such introduction, 'while' or the end."""
    out = []
    intro = re.compile(r"\b(?:strong |weak )?(?P<w>acids?|bases?|alkalis?)\b" + LIST_INTRO, re.I)
    for sm in SENT.finditer(t):
        if any(a <= sm.start() < b for a, b in skip):
            continue
        s = sm.group(0)
        ms = list(intro.finditer(s))
        for i, m in enumerate(ms):
            end = ms[i + 1].start() if i + 1 < len(ms) else len(s)
            lst = re.split(r"\b(?:while|whereas|but)\b", s[m.end():end], flags=re.I)[0]
            if m.group("w").lower().startswith("acid"):
                for x in BASE_RE.finditer(lst):
                    if not _labelled(lst, x, "(base|alkali)"):
                        out.append(Issue("acid_base", sm.start(), sm.end(), f"{x.group(0)} is a base, listed as an acid"))
            else:
                for x in ACID_RE.finditer(lst):
                    if not _labelled(lst, x, "acid"):
                        out.append(Issue("acid_base", sm.start(), sm.end(), f"{x.group(0)} is an acid, listed as a base"))
    out += _examples_after(t, skip)
    return out


EXAMPLES = re.compile(r"^\s*(?:\*\s*)?(?:for )?examples?\b[^.\n]{0,15}?(?:include[sd]?|are|:)", re.I)


def _examples_after(t: str, skip: list[tuple[int, int]]) -> list[Issue]:
    """'A strong acid dissociates fully in water. Examples include HCl, H2SO4 and NaOH.'
    (8 Dec pack): the list names no acid or base itself; its subject is the sentence
    before, if that sentence is about acids only or bases only."""
    out = []
    sents = [m for m in SENT.finditer(t) if not any(a <= m.start() < b for a, b in skip)]
    for prev, sm in zip(sents, sents[1:]):
        s = sm.group(0)
        m = EXAMPLES.match(s)
        if not m or re.search(r"\b(acids?|bases?|alkalis?)\b", s[:m.end()], re.I):
            continue
        p = prev.group(0)
        acid = re.search(r"\bacids?\b", p, re.I)
        base = re.search(r"\b(bases?|alkalis?)\b", p, re.I)
        if bool(acid) == bool(base):
            continue
        lst = s[m.end():]
        if acid:
            bad = [x.group(0) for x in BASE_RE.finditer(lst) if not _labelled(lst, x, "(base|alkali)")]
            what = "a base, listed as an acid"
        else:
            bad = [x.group(0) for x in ACID_RE.finditer(lst) if not _labelled(lst, x, "acid")]
            what = "an acid, listed as a base"
        out += [Issue("acid_base", sm.start(), sm.end(), f"{x} is {what}") for x in bad]
    return out


# ---------------------------------------------------------------- genetic crosses

GENO = r"[A-Za-z]{2}(?:[A-Za-z]{2})?"
CROSS = re.compile(r"(?<![A-Za-z])(" + GENO + r")\s*(?:[x×X]|and|with)\s*(" + GENO + r")(?![A-Za-z])")
PAREN_CROSS = re.compile(r"cross[^()\n]{0,80}\((" + GENO + r")\)[^()\n]{0,80}\((" + GENO + r")\)", re.I)
RATIO = re.compile(r"\b(\d+)\s*:\s*(\d+)(?:\s*:\s*(\d+))?(?:\s*:\s*(\d+))?")


def _genes(g: str):
    try:
        return G.parse_genotype(g)
    except G.CrossError:
        return None


def _crosses(t: str):
    seen = set()
    for rx in (PAREN_CROSS, CROSS):
        for m in rx.finditer(t):
            a, b = m.group(1), m.group(2)
            ga, gb = _genes(a), _genes(b)
            if not ga or not gb or len(ga) != len(gb) or m.start() in seen:
                continue
            if {x[0].lower() for x in ga} != {x[0].lower() for x in gb}:
                continue
            seen.add(m.start())
            yield m, a, b, ga, gb


def _expected(ga, gb):
    g1, g2 = G.gametes(ga), G.gametes(gb)
    cells = Counter(G.child(x, y) for x in g1 for y in g2)
    return set(g1), set(g2), cells


def _punnett(t: str) -> list[Issue]:
    out = []
    tables = list(_tables(t))
    crosses = list(_crosses(t))
    starts = [c[0].start() for c in crosses]
    used = set()
    for m, a, b, ga, gb in crosses:
        set1, set2, cells = _expected(ga, gb)
        # the first table after the cross, before another cross is named
        nxt = next((x for x in tables if x[0] >= m.end() and x[0] - m.end() < 500 and x[0] not in used), None)
        if nxt and not any(m.end() < c < nxt[0] for c in starts):
            used.add(nxt[0])
            s, e, rows = nxt
            cols = [c for c in rows[0][1:] if c]
            labels = [r[0] for r in rows[1:] if r and r[0]]
            body = [c for r in rows[1:] for c in r[1:] if c]
            if all(re.fullmatch(r"[A-Za-z]{1,2}", x) for x in cols + labels) and body:
                ok_axes = ({*cols} == set1 and {*labels} == set2) or ({*cols} == set2 and {*labels} == set1)
                norm = ["".join("".join(sorted(x[i:i + 2], key=lambda c: (c.islower(), c)))
                                for i in range(0, len(x), 2)) for x in body]
                ok_cells = all(c in cells for c in norm)
                if not ok_axes or not ok_cells:
                    out.append(Issue("punnett", s, e, f"this Punnett square does not match the cross {a} × {b} "
                                     f"(gametes {', '.join(sorted(set1))} and {', '.join(sorted(set2))})"))
        # offspring genotypes given with percentages after the cross ("50% Tt, 25% TT")
        nxt_cross = min([c for c in starts if c > m.start()] + [m.end() + 600])
        seg2 = t[m.end():nxt_cross]
        total = sum(cells.values())
        claims = [(g, int(p)) for p, g in re.findall(r"\b(\d{1,3})\s*%\s*(?:are\s+|is\s+)?\(?(" + GENO + r")\b", seg2)]
        claims += [(g, int(p)) for g, p in re.findall(r"\b(" + GENO + r")\)?\s*(?:[:=(–-]\s*)?(\d{1,3})\s*%", seg2)]
        for g, pct in claims:
            gg = _genes(g)
            if not gg or len(gg) != len(ga):
                continue
            key = "".join("".join(sorted(g[i:i + 2], key=lambda c: (c.islower(), c))) for i in range(0, len(g), 2))
            want = round(100 * cells.get(key, 0) / total)
            if abs(want - pct) > 1:
                out.append(Issue("ratio", m.start(), nxt_cross, f"{g} is {want}% of the offspring of {a} × {b}, "
                                 f"not {pct}%"))
                break
        # a ratio stated for this cross in the same sentence
        sent_end = t.find(".", m.end())
        seg = t[m.start(): sent_end if sent_end != -1 and sent_end - m.end() < 200 else m.end() + 200]
        r = RATIO.search(seg)
        if r and not re.search(r"\b(monohybrid|dihybrid|heterozygous plants are crossed|two heterozygotes)\b",
                               seg[:r.start()], re.I):
            said = [int(x) for x in r.groups() if x]
            pheno, geno = _ratios(ga, gb)
            # order-free: 1:2:1 and 2:1:1 are the same genotype ratio (live 8 Dec: a correct
            # "1:2:1" for Tt x Tt was removed because the expected ratio was kept sorted)
            if sorted(said) not in (sorted(pheno), sorted(geno)):
                out.append(Issue("ratio", m.start(), m.start() + len(seg), f"{':'.join(map(str, said))} is not the "
                                 f"result of {a} × {b} (phenotypes {':'.join(map(str, pheno))}, genotypes "
                                 f"{':'.join(map(str, geno))})"))
    return out


def _ratios(ga, gb):
    from functools import reduce
    from math import gcd
    _, _, cells = _expected(ga, gb)
    geno = sorted(cells.values(), reverse=True)
    ph = Counter("".join("D" if any(c.isupper() for c in g[i:i + 2]) else "r" for i in range(0, len(g), 2))
                 for g in cells.elements())
    pheno = sorted(ph.values(), reverse=True)
    norm = lambda v: [x // reduce(gcd, v) for x in v]  # noqa: E731
    return norm(pheno), norm(geno)


# ---------------------------------------------------------------- fail closed: only what NEXA can verify

ALLELES = re.compile(r"^(?:[A-Za-z]{2}){1,2}$")


def _pair_ok(x: str) -> bool:
    """A genotype written as allele pairs: Tt, TT, RrYy (each pair one letter, any case)."""
    return bool(ALLELES.match(x)) and all(x[i].lower() == x[i + 1].lower() for i in range(0, len(x), 2))


def _genotype_table(rows: list[list[str]]) -> bool:
    """A table that looks like a Punnett square: most body cells are genotype-like (2 or 4 letters)."""
    body = [c for r in rows[1:] for c in r[1:] if c]
    return len(body) >= 2 and sum(1 for c in body if re.fullmatch(r"[A-Za-z]{2}|[A-Za-z]{4}", c)) >= 0.75 * len(body)


def _unverified(t: str, flagged: list[Issue]) -> list[Issue]:
    """Genetics NEXA cannot verify is not shown (7 Dec: the AI kept finding new wrong forms).
    A Punnett-style table must be one _punnett() checked against a cross named before it;
    a ratio labelled with genotypes ('1:1 (TT:Tt)') must be the result of such a cross."""
    out = []
    crosses = list(_crosses(t))
    done = {(i.start, i.end) for i in flagged}
    for s, e, rows in _tables(t):
        if (s, e) in done or not _genotype_table(rows):
            continue
        before = [c for c in crosses if c[0].end() <= s]
        ok = False
        if before:
            m, a, b, ga, gb = before[-1]
            set1, set2, cells = _expected(ga, gb)
            cols = [c for c in rows[0][1:] if c]
            labels = [r[0] for r in rows[1:] if r and r[0]]
            body = [c for r in rows[1:] for c in r[1:] if c]
            norm = ["".join("".join(sorted(x[i:i + 2], key=lambda c: (c.islower(), c))) for i in range(0, len(x), 2))
                    for x in body]
            ok = (({*cols} == set1 and {*labels} == set2) or ({*cols} == set2 and {*labels} == set1)) \
                and all(c in cells for c in norm)
        if not ok:
            out.append(Issue("unverified", s, e, "a Punnett square NEXA could not verify against the cross it is for"))
    # a list of offspring "genotypes" that are not genotypes ("RY, Ry, Rw, and yy")
    item = r"[A-Za-z]{2,4}(?:\s*\([^()\n]{0,40}\))?"
    for m in re.finditer(r"\bgenotypes?\b[^.\n:]{0,60}?(?:\bare\b|:)\s*((?:" + item +
                         r"(?:\s*,\s*|\s*,?\s*and\s+|\s+or\s+)?){2,})", t, re.I):
        toks = re.findall(r"\b([A-Za-z]{2,4})\b", re.sub(r"\([^()]*\)", " ", m.group(1)))
        toks = [x for x in toks if x.lower() not in ("and", "or", "the")]
        if len(toks) < 2 or not any(re.search(r"[A-Z]", x) for x in toks):
            continue
        ls = t.rfind("\n", 0, m.start()) + 1
        le = t.find("\n", m.end())
        le = le if le != -1 else len(t)
        if not all(_pair_ok(x) for x in toks):
            out.append(Issue("unverified", ls, le, f"{', '.join(x for x in toks if not _pair_ok(x))} are not genotypes"))
            continue
        # 'the possible genotypes of the offspring are TT, Tt and tt' for Tt x tt (8 Dec pack)
        if not re.search(r"\b(offspring|progeny|F1|F2)\b", t[ls:m.end()], re.I):
            continue
        before = [c for c in crosses if c[0].end() <= m.start()]
        if not before:
            continue
        _, a, b, ga, gb = before[-1]
        _, _, cells = _expected(ga, gb)
        if re.search(r"\bF2\b", t[ls:m.end()]) and len(cells) == 1:  # F2 of a cross with a uniform F1
            f1 = _genes(next(iter(cells)))
            _, _, cells = _expected(f1, f1) if f1 else (None, None, cells)
        keys = {"".join("".join(sorted(g[i:i + 2], key=lambda c: (c.islower(), c))) for i in range(0, len(g), 2))
                for g in toks}
        if keys - set(cells):
            out.append(Issue("unverified", ls, le, f"{', '.join(sorted(keys - set(cells)))} cannot come from {a} × {b}"))
    lab = re.compile(r"\b(\d+(?:\s*:\s*\d+)+)\s*\(\s*((?:[A-Za-z]{2,4})(?:\s*:\s*[A-Za-z]{2,4})+)\s*\)")
    each = re.compile(r"\b(\d+)\s*\(?\s*([A-Za-z]{2,4})\s*\)?(?:\s*:\s*(\d+)\s*\(?\s*([A-Za-z]{2,4})\s*\)?)+")
    found = [(m, [int(x) for x in re.findall(r"\d+", m.group(1))], [g.strip() for g in m.group(2).split(":")])
             for m in lab.finditer(t)]
    for m in each.finditer(t):
        pairs = re.findall(r"(\d+)\s*\(?\s*([A-Za-z]{2,4})\s*\)?", m.group(0))
        if len(pairs) >= 2:
            found.append((m, [int(a) for a, _ in pairs], [g for _, g in pairs]))
    for m in re.finditer(r"\b(\d+(?:\s*:\s*\d+)+)[^()\n.]{0,40}?\(\s*((?:[A-Za-z]{2,4})(?:\s*(?:,|:|,?\s*and)\s*"
                         r"[A-Za-z]{2,4})+)\s*\)", t):
        nums = re.findall(r"\d+", m.group(1))
        genos = [g for g in re.split(r"\s*(?:,|:|\band\b)\s*", m.group(2)) if g.strip()]
        if all(_pair_ok(g.strip()) for g in genos) and len(nums) != len(genos):
            ls = t.rfind("\n", 0, m.start()) + 1
            le = t.find("\n", m.end())
            out.append(Issue("unverified", ls, le if le != -1 else len(t),
                             f"the ratio {':'.join(nums)} is labelled with {len(genos)} genotypes "
                             f"({', '.join(g.strip() for g in genos)})"))
    for m, nums, genos in found:
        if len(nums) != len(genos) or not all(_pair_ok(g) for g in genos):
            continue
        before = [c for c in crosses if c[0].end() <= m.start()]
        ok = False
        if before:
            _, a, b, ga, gb = before[-1]
            _, _, cells = _expected(ga, gb)
            keys = ["".join("".join(sorted(g[i:i + 2], key=lambda c: (c.islower(), c))) for i in range(0, len(g), 2))
                    for g in genos]
            got = [cells.get(k, 0) for k in keys]
            ok = all(got) and all(x * nums[0] == got[0] * n for x, n in zip(got, nums))
        if not ok:
            ls = t.rfind("\n", 0, m.start()) + 1
            le = t.find("\n", m.end())
            out.append(Issue("unverified", ls, le if le != -1 else len(t),
                             f"the ratio {':'.join(map(str, nums))} ({':'.join(genos)}) is not the result of the "
                             "cross it describes"))
    return out


# ---------------------------------------------------------------- genotype and phenotype

PHENO = re.compile(r"\b(" + GENO + r")\s*\((?!\s*\d)([a-z][a-z ,/-]{2,60})\)")


def _phenotypes(t: str) -> list[Issue]:
    """Genotypes listed with their phenotypes must agree: the same dominance
    pattern (e.g. R_yy) always has the same phenotype, and different patterns
    different ones. Live 7 Dec: 'Rryy (round and yellow)' beside 'RRYY (round
    and yellow)', and 'rRyy (wrinkled and yellow)'."""
    out = []
    by_pattern: dict[tuple, set] = {}
    by_pheno: dict[str, set] = {}
    where: dict[str, tuple[int, int]] = {}
    for m in PHENO.finditer(t):
        g, ph = m.group(1), re.sub(r"\s+", " ", m.group(2).strip().lower())
        gg = _genes(g)
        if not gg or re.fullmatch(r"(homo|hetero)zygous.*|pure.*|parent.*|f\d.*", ph):
            continue
        pat = tuple((len(gg), "".join(sorted({a for a, _ in gg})))) + tuple(any(c.isupper() for c in x) for x in
                                                                          (g[i:i + 2] for i in range(0, len(g), 2)))
        by_pattern.setdefault(pat, set()).add(ph)
        by_pheno.setdefault(ph, set()).add(pat)
        where.setdefault(ph, (m.start(), m.end()))
        line_s = t.rfind("\n", 0, m.start()) + 1
        line_e = t.find("\n", m.end())
        where[g + ph] = (line_s, line_e if line_e != -1 else len(t))
    for pat, phs in by_pattern.items():
        if len(phs) > 1:
            for m in PHENO.finditer(t):
                ph = re.sub(r"\s+", " ", m.group(2).strip().lower())
                if ph in phs and (m.group(1) + ph) in where:
                    s_, e_ = where[m.group(1) + ph]
                    out.append(Issue("phenotype", s_, e_, f"genotypes with the same dominant and recessive alleles "
                                     f"are given different phenotypes ({', '.join(sorted(phs))})"))
    for ph, pats in by_pheno.items():
        if len({p[0] for p in pats}) == 1 and len(pats) > 1:
            for m in PHENO.finditer(t):
                if re.sub(r"\s+", " ", m.group(2).strip().lower()) == ph and (m.group(1) + ph) in where:
                    s_, e_ = where[m.group(1) + ph]
                    out.append(Issue("phenotype", s_, e_, f"'{ph}' is given to genotypes with different dominant and "
                                     "recessive alleles"))
    return out


# ---------------------------------------------------------------- the check

def check(text: str) -> list[Issue]:
    """Every science issue in a generated text, with the block it is in."""
    t = _norm(text)
    out = _acid_base_tables(t)
    tables = [(s, e) for s, e, _ in _tables(t)]
    out += _acid_base_sentences(t, tables)
    out += _punnett(t)
    out += _phenotypes(t)
    out += _unverified(t, out)
    seen, uniq = set(), []
    for i in out:
        k = (i.kind, i.start, i.why)
        if k not in seen:
            seen.add(k)
            uniq.append(i)
    return uniq


def remove(text: str, issues: list[Issue]) -> str:
    """The text without the blocks (sentences or tables) the issues are in.
    Spans are of the normalised text, which has the same length."""
    spans = sorted({(i.start, i.end) for i in issues}, reverse=True)
    out = text
    for s, e in spans:
        out = out[:s] + out[e:]
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def describe(issues: list[Issue]) -> str:
    return "; ".join(sorted({i.why for i in issues}))


def first(text: str, kind: Optional[str] = None) -> Optional[Issue]:
    return next((i for i in check(text) if kind is None or i.kind == kind), None)
