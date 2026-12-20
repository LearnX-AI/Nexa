"""Render the M5-006 data-flow registry as the markdown matrix in the doc.

    python v1/tools/data_flow_matrix.py            print the matrix
    python v1/tools/data_flow_matrix.py --write    refresh it in the doc

The doc's matrix sits between the BEGIN/END markers; a test fails if it is
not what this renders from docs/architecture/NEXA-M5-006-data-flows.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REG = ROOT / "docs/architecture/NEXA-M5-006-data-flows.json"
DOC = ROOT / "docs/architecture/NEXA-M5-006-learner-data-boundaries.md"
BEGIN, END = "<!-- BEGIN data-flow matrix (generated) -->", "<!-- END data-flow matrix -->"
SECTIONS = [("edge→central", "Edge → central (school node to core)"),
            ("central→edge", "Central → edge (core to school)"),
            ("edge→external", "Edge → outside services"),
            ("central→external", "Core → outside services"),
            ("local (edge)", "Kept at the school only"),
            ("local (central)", "Kept at the core only")]


def _c(s) -> str:
    s = "; ".join(s) if isinstance(s, list) else str(s)
    return s.replace("|", "\\|").replace("\n", " ")


def render() -> str:
    flows = json.loads(REG.read_text())["flows"]
    out = [BEGIN, ""]
    for direction, title in SECTIONS:
        rows = [f for f in flows if f["direction"] == direction]
        if not rows:
            continue
        out += [f"#### {title}", "",
                "| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) "
                "| Lawful / policy basis | Owner | Permitted sync behaviour | Status |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
        for f in rows:
            out.append("| " + " | ".join([
                f["id"], _c(f["name"]), _c(f["data"]), _c(f["purpose"]), f["sensitivity"],
                f"**{f['treatment']}**", _c(f"{f['retention_edge']} / {f['retention_central']}"),
                _c(f["basis"]), _c(f["owner"]), _c(f["sync_behaviour"]), f["status"]]) + " |")
        out.append("")
    out.append(END)
    return "\n".join(out)


def main(argv: list[str]) -> int:
    text = render()
    if "--write" in argv:
        doc = DOC.read_text()
        a, b = doc.index(BEGIN), doc.index(END) + len(END)
        DOC.write_text(doc[:a] + text + doc[b:])
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
