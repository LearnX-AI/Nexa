"""NEXA Media Service (NEXA-M4-007), inside the Tool Gateway.

The Content & Media agent never draws or calls a media service itself; it
asks the content_media tool, which:

- screens every request and every generated text for school safety and age
  appropriateness (safety.py), deterministically, before anything is made;
- renders diagrams itself (diagrams.py): flow, cycle, concept map, number
  line, bar chart, table and function graph, as labelled SVG, from a
  structured spec, with no model and nothing fetched;
- sends image requests only to an approved image service, through a
  connector whose contract records the approval (images.py); with none
  approved, the request is kept as a media request for a person to fulfil.

Every asset is labelled as generated media, not curriculum content, and
carries a provenance record (service, version, digests, run).
"""
import os

from .diagrams import DiagramError, render
from .safety import screen

# AI-designed diagrams (flow, cycle, concept map, table, chart, number line,
# graph) are OFF until NEXA's teacher-verified diagram library exists: live
# evaluation showed an AI checker cannot make them reliable enough for schools
# (NEXA-M4-007, 4 Dec 2026). Genetic crosses are computed by NEXA and stay on.
# Turning them back on (NEXA_AI_DIAGRAMS=on in the Tool Gateway's environment)
# is a decision for the programme owner, not a default.
AI_DIAGRAMS = os.environ.get("NEXA_AI_DIAGRAMS", "off").strip().lower() == "on"
ALWAYS_ON = ("genetic_cross",)
# Evaluation mode: the accuracy benchmark and the teacher-validation pack need
# AI-designed diagrams while they are off for teachers. They stay on only for a
# caller holding this role (NEXA's AI engineering), and every such diagram is
# marked as made in evaluation mode.
EVALUATION_ROLE = "ai_engineer"

SERVICE = "nexa-media-service"
VERSION = "1.0.0"
LABEL = "NEXA-generated media: not official curriculum material. Check it before use."

__all__ = ["render", "screen", "DiagramError", "SERVICE", "VERSION", "LABEL", "AI_DIAGRAMS", "ALWAYS_ON"]
