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
from .diagrams import DiagramError, render
from .safety import screen

SERVICE = "nexa-media-service"
VERSION = "1.0.0"
LABEL = "NEXA-generated media: not official curriculum material. Check it before use."

__all__ = ["render", "screen", "DiagramError", "SERVICE", "VERSION", "LABEL"]
