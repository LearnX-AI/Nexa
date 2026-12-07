"""Genetic crosses computed by NEXA (NEXA-M4-007, diagram accuracy).

A cross is not drawn from what a model says the result is: NEXA computes it.
Given the parents' genotypes (one or two genes, written as allele letters,
for example "Tt" or "TtRr") and what each allele means, it works out each
parent's gametes (the alleles of a gene segregate; genes on different
chromosomes assort independently, as Mendel's laws state), the Punnett
square, and the genotype and phenotype ratios. With generations=2 and a
uniform F1, it also self-crosses the F1. Complete dominance is assumed;
anything else (incomplete dominance, codominance, linkage, sex linkage) is
refused rather than drawn wrongly.
"""
from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from functools import reduce
from typing import Any


class CrossError(ValueError):
    pass


def parse_genotype(g: str) -> list[tuple[str, str]]:
    """'TtRr' -> [('T', 't'), ('R', 'r')], each gene's alleles dominant first."""
    g = re.sub(r"[\s,]", "", str(g or ""))
    if not re.fullmatch(r"[A-Za-z]{2}|[A-Za-z]{4}", g):
        raise CrossError(f"'{g}' is not a genotype of one or two genes (for example Tt or TtRr)")
    genes = []
    for a, b in zip(g[0::2], g[1::2]):
        if a.lower() != b.lower():
            raise CrossError(f"'{a}{b}' in {g} is not two alleles of one gene")
        genes.append(tuple(sorted((a, b), key=lambda x: (x.islower(), x))))
    if len({x[0].lower() for x in genes}) != len(genes):
        raise CrossError(f"{g} names the same gene twice")
    return genes


def gametes(genes: list[tuple[str, str]]) -> list[str]:
    """Each gene's alleles segregate; different genes assort independently."""
    return ["".join(c) for c in itertools.product(*genes)]


def child(g1: str, g2: str) -> str:
    """Two gametes -> a genotype written per gene, dominant allele first."""
    return "".join("".join(sorted((a, b), key=lambda x: (x.islower(), x))) for a, b in zip(g1, g2))


def _ratio(c: Counter, order: list) -> tuple[list, list[int]]:
    keys = [k for k in order if c[k]]
    g = reduce(math.gcd, [c[k] for k in keys])
    return keys, [c[k] // g for k in keys]


def _phenotype(genotype: str, traits: list[dict]) -> str:
    out = []
    for i, t in enumerate(traits):
        pair = genotype[2 * i: 2 * i + 2]
        out.append(t["dominant"] if any(x.isupper() for x in pair) else t["recessive"])
    return ", ".join(out)


def cross(p1: str, p2: str, traits: list[dict]) -> dict[str, Any]:
    a, b = parse_genotype(p1), parse_genotype(p2)
    if [x[0].upper() for x in a] != [x[0].upper() for x in b]:
        raise CrossError(f"{p1} and {p2} do not have the same genes in the same order: give each parent's FULL "
                         f"genotype with every gene, for example [\"RrYy\", \"RrYy\"] for two genes")
    if len(traits) != len(a):
        raise CrossError(f"give one trait (with its dominant and recessive forms) for each gene: {len(a)} needed")
    ga, gb = sorted(set(gametes(a))), sorted(set(gametes(b)))
    ga_all, gb_all = gametes(a), gametes(b)
    grid = [[child(x, y) for y in gb] for x in ga]
    counts = Counter(child(x, y) for x in ga_all for y in gb_all)
    order = sorted(counts, key=lambda k: tuple(sum(ch.islower() for ch in k[2 * i: 2 * i + 2]) for i in range(len(a))))
    gk, gr = _ratio(counts, order)
    ph = Counter()
    for k, n in counts.items():
        ph[_phenotype(k, traits)] += n
    porder = sorted(ph, key=lambda k: -ph[k])
    pk, pr = _ratio(ph, porder)
    return {"parents": ["".join("".join(x) for x in a), "".join("".join(x) for x in b)],
            "parent_phenotypes": [_phenotype("".join("".join(x) for x in a), traits),
                                  _phenotype("".join("".join(x) for x in b), traits)],
            "gametes": [ga, gb], "grid": grid,
            "genotypes": list(zip(gk, gr)), "phenotypes": list(zip(pk, pr)),
            "uniform": len(counts) == 1}


def ratio_text(pairs: list[tuple[str, int]]) -> str:
    return " : ".join(f"{n} {k}" for k, n in pairs)


def compute(spec: dict) -> dict[str, Any]:
    """The cross (and, with generations=2 and a uniform F1, the F1 self-cross)."""
    parents = spec.get("parents") or []
    if isinstance(parents, str):
        parents = re.split(r"\s*(?:x|×|\*)\s*", parents.strip())
    if len(parents) != 2:
        raise CrossError("a genetic cross needs two parents' genotypes, for example [\"TT\", \"tt\"]")
    traits = spec.get("traits") or []
    if isinstance(traits, dict):
        traits = [traits]
    clean = []
    for t in traits:
        if not isinstance(t, dict) or not t.get("dominant") or not t.get("recessive"):
            raise CrossError("each trait needs its dominant and recessive forms, for example "
                             "{\"name\": \"plant height\", \"dominant\": \"tall\", \"recessive\": \"short\"}")
        clean.append({"name": str(t.get("name") or "").strip()[:40], "dominant": str(t["dominant"]).strip()[:30],
                      "recessive": str(t["recessive"]).strip()[:30]})
    first = cross(str(parents[0]), str(parents[1]), clean)
    out = {"traits": clean, "crosses": [{"label": "P", **first}]}
    gens = int(spec.get("generations") or 1)
    if gens >= 2:
        if first["uniform"]:
            f1 = first["genotypes"][0][0]
            out["crosses"].append({"label": "F1", **cross(f1, f1, clean)})
        else:
            # The cross asked for is computed; a "second generation" from offspring that differ is not one
            # cross, so none is invented (live run 7: RrYy x RrYy with generations=2).
            out["note"] = "only this cross is shown: its offspring differ, so there is no single F1 to self-cross"
    return out


def summary(c: dict) -> list[str]:
    """The computed results, as lines for the record and the alt text."""
    lines = [f"Note: {c['note']}"] if c.get("note") else []
    names = ["P", "F1"]
    for i, x in enumerate(c["crosses"]):
        gen = names[i] if i < 2 else f"F{i}"
        off = "F1" if gen == "P" else "F2"
        lines.append(f"{'P' if gen == 'P' else 'F1 self-cross'}: {x['parents'][0]} ({x['parent_phenotypes'][0]}) × {x['parents'][1]} "
                     f"({x['parent_phenotypes'][1]})")
        lines.append(f"{gen} gametes: {', '.join(x['gametes'][0])} and {', '.join(x['gametes'][1])}")
        if x["uniform"]:
            lines.append(f"{off}: all {x['genotypes'][0][0]} ({x['phenotypes'][0][0]})")
        else:
            lines.append(f"{off} genotypes: {ratio_text(x['genotypes'])}")
            lines.append(f"{off} phenotypes: {ratio_text(x['phenotypes'])}")
    return lines
