"""Image requests of the NEXA Media Service (NEXA-M4-007).

NEXA does not run an image model itself. An image request goes to an image
service only if its connector contract (connectors/nexa-image-service.json)
is approved, records who approved it, and has a URL configured. This
request is the only data that leaves NEXA, so it is checked for personal
data first. Otherwise the
request is kept, complete and screened, as a media request for a person (an
illustrator, or the teacher) to fulfil. Either way the teacher reviews it.

The prompt sent is built here, not by the model: the agent's description of
the subject, scene and labels goes into a fixed school-illustration frame
with a fixed list of things the image must not contain. The service's reply
is checked: an image URL must be http(s); a revised prompt it reports is
screened again.

The adapter's protocol (any approved service implements it, directly or
behind a small shim):

    POST {NEXA_IMAGE_SERVICE_URL}/v1/images
      {"prompt", "negative_prompt", "size", "style", "request_id", "safety": "school"}
    -> {"status": "completed", "url", "id", "model", "revised_prompt"?}
     | {"status": "queued", "id"}
     | {"status": "refused", "reason"}
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from .safety import screen

CONNECTOR = "nexa-image-service"
NEGATIVE = ("text other than the labels, real or identifiable people, photorealistic people, children in a "
            "photorealistic style, logos, brands, copyrighted characters, weapons, blood, violence, unclothed people, "
            "frightening imagery, anything unsuitable for children")
STYLE = "simple flat educational illustration, clear outlines, plain background, readable labels"


def describe(text: Any) -> dict[str, Any]:
    """The agent's image description: {"subject", "scene", "labels", "alt_text"}."""
    d: dict[str, Any] = {}
    if isinstance(text, dict):
        d = text
    else:
        m = re.search(r"\{.*\}", text or "", re.S)
        if m:
            try:
                d = json.loads(m.group(0))
            except json.JSONDecodeError:
                d = {}
        if not isinstance(d, dict) or not d:
            d = {"subject": str(text or "").strip()[:300]}
    d = {str(k).lower(): v for k, v in d.items()}
    labels = d.get("labels") or []
    if isinstance(labels, str):
        labels = [x.strip() for x in labels.split(",")]
    out = {"subject": str(d.get("subject") or d.get("title") or d.get("description") or "").strip()[:300],
           "scene": str(d.get("scene") or d.get("details") or "").strip()[:600],
           "labels": [str(x).strip()[:40] for x in labels if str(x).strip()][:10],
           "alt_text": str(d.get("alt_text") or d.get("alt") or "").strip()[:400]}
    if not out["subject"]:
        raise ValueError("the image description has no subject")
    if not out["alt_text"]:
        out["alt_text"] = out["subject"] + (f": {out['scene']}" if out["scene"] else "")
    return out


def prompt_for(desc: dict[str, Any], grade: Any, topic: str) -> str:
    labels = ", ".join(desc["labels"])
    scene = desc["scene"].rstrip(". ") + "." if desc["scene"] else ""
    return (f"A {STYLE} for Grade {grade} students in Papua New Guinea, for a lesson on {topic}. "
            f"Show: {desc['subject'].rstrip('. ')}." + (f" {scene}" if scene else "")
            + (" Label clearly: " + labels + "." if labels else " No text."))


async def request(desc: dict[str, Any], *, grade: Any, topic: str, run_id: str, trace_id: Optional[str],
                  connectors: dict) -> dict[str, Any]:
    """{"status": generated | queued | not_configured | unavailable | refused, ...}."""
    from ..connectors import Connection, ConnectorError
    prompt = prompt_for(desc, grade, topic)
    base = {"prompt": prompt, "negative_prompt": NEGATIVE, "service": CONNECTOR}
    c = connectors.get(CONNECTOR)
    if c is None or not c.approved:
        return {**base, "status": "not_configured",
                "reason": "no approved image service is configured, so this request is kept for a person to fulfil"}
    from ..policy import find_pii
    pii = find_pii({"prompt": prompt, "topic": topic})
    if pii:      # the only data that leaves NEXA is this request
        return {**base, "status": "refused", "category": "personal_data",
                "reason": f"the request contains personal data ({', '.join(pii)}), which may not leave NEXA"}
    if not c.url():
        return {**base, "status": "not_configured",
                "reason": f"the approved image service has no URL configured ({c.url_env})"}
    try:
        conn = Connection(c, user_token=None, trace_id=trace_id, timeout=c.timeout_s)
        code, body = await conn.request("POST", "/v1/images", json_body={
            "prompt": prompt, "negative_prompt": NEGATIVE, "size": "1024x768", "style": "educational",
            "request_id": run_id, "safety": "school"})
    except ConnectorError as exc:
        return {**base, "status": "unavailable", "reason": f"the image service did not answer ({exc.kind})"}
    if code >= 400 or not isinstance(body, dict):
        return {**base, "status": "unavailable", "reason": f"the image service returned HTTP {code}"}
    st = body.get("status")
    if st == "refused":
        return {**base, "status": "refused", "category": "service",
                "reason": f"the image service refused it: {str(body.get('reason') or '')[:200]}"}
    revised = str(body.get("revised_prompt") or "")
    if revised:
        chk = screen(revised, image=True)
        if chk["status"] != "ok":
            return {**base, "status": "refused", "category": chk["category"],
                    "reason": "the image service changed the request into something NEXA does not make for schools"}
    out = {**base, "id": str(body.get("id") or "")[:120], "model": str(body.get("model") or "")[:120]}
    if st == "completed":
        url = str(body.get("url") or "")
        if not re.match(r"^https?://[^\s<>\"']+$", url) or len(url) > 2000:
            return {**base, "status": "unavailable", "reason": "the image service returned no usable image link"}
        return {**out, "status": "generated", "url": url}
    if st == "queued":
        return {**out, "status": "queued", "reason": "the image service accepted the request and is making it"}
    return {**base, "status": "unavailable", "reason": "the image service gave an answer NEXA does not understand"}
