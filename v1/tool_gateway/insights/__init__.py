"""School Insights & Learning Analytics (NEXA-M4-008).

Deterministic analytics over approved, aggregated school datasets. No model
runs here and no learner-level record is accepted, stored or returned:

- rules.json   the aggregation and minimisation rules (NEXA-GOV-001 defaults,
               provisional until confirmed);
- store.py     the governed store: approved aggregate datasets, the query log
               (data sources, transformations, outputs) and approved exports;
- analytics.py summaries, gaps, trends, support and usage insights, each
               finding with its method, its datasets and any suppression.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

SERVICE = "nexa-insights"
VERSION = "1.0.0"
RULES_PATH = os.path.join(os.path.dirname(__file__), "rules.json")


class InsightsError(Exception):
    """A request or dataset refused, with the reason a person can act on."""


@lru_cache(maxsize=1)
def rules() -> dict:
    with open(RULES_PATH) as fh:
        return json.load(fh)


def high_stakes(text: str) -> str | None:
    """The high-stakes decision a text asks for or states (discipline,
    placement, retention, ranking or naming individuals), else None."""
    for p in rules()["high_stakes"]:
        m = re.search(p, text or "", re.I)
        if m:
            return m.group(0)
    return None
