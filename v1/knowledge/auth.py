"""Caller verification for the Knowledge Service.

Verifies a signed NEXA identity token (NEXA-ADR-0005) and returns the Principal.
Per endpoint permission checks (knowledge.query, knowledge.ingest) are enforced
in the service once the principal is known.
"""
from __future__ import annotations
from typing import Optional
from fastapi import Header, HTTPException

from v1.identity.principal import Principal
from v1.identity import config as id_config
from v1.identity.tokens import verify_token, TokenError


async def require_principal(
    authorization: Optional[str] = Header(default=None),
) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1]
    if not id_config.IDENTITY_SECRET:
        raise HTTPException(status_code=503, detail="Identity not configured")
    try:
        claims = verify_token(token)
    except TokenError:
        p = _school_assertion_principal(token)      # a school node also accepts its LMS's signed assertions
        if p is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return p
    # A delegated token (NEXA-M3-007) reaches the Knowledge Service only through
    # the Tool Gateway, and only with the scopes the agent's policy granted.
    if claims.get("typ") == "delegated" and claims.get("nexa_aud") != "nexa-tool-gateway":
        raise HTTPException(status_code=401, detail="This delegated token is not for this service")
    # A school node's token stops working when the node is re-enrolled or revoked (NEXA-M5-009).
    if "edge_node" in claims.get("roles", ()):
        from . import config as kconfig
        if kconfig.EDGE_PACKAGE_DIR:
            from ..edge.enroll import token_revoked
            if token_revoked(kconfig.EDGE_PACKAGE_DIR, claims["sub"], claims.get("iat")):
                raise HTTPException(status_code=401, detail="This node token has been revoked")
    return Principal(
        subject=claims["sub"],
        roles=tuple(claims.get("roles", ())),
        token_type=claims.get("typ", "service"),
        school_id=claims.get("school_id"),
        attrs={k: claims[k] for k in ("lms_site", "lms_national", "class_ids", "act", "scope", "run_id")
               if k in claims},
    )


def _school_assertion_principal(token: str) -> Optional[Principal]:
    """On a school node (NEXA-M5-005): a user identified by the school's LMS. Roles are
    admitted by the node's offline rules (v1/edge/identity.py); None if this is not a valid
    assertion for this school."""
    from . import config
    if not (config.EDGE_MODE and config.EDGE_ASSERTION_KEY):
        return None
    from v1.identity import assertion
    try:
        claims = assertion.verify(token, assertion.key_from(config.EDGE_ASSERTION_KEY), school_id=config.EDGE_SCHOOL_ID,
                                  issuers=config.EDGE_ASSERTION_ISSUERS or None, one_time=False)
    except assertion.AssertionError_:
        return None
    from v1.edge import identity, web
    online = web.core_online()
    try:
        roles, notes = web.identity_state().admit(claims, online)
    except identity.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail)
    return Principal(subject=str(claims["sub"]), roles=tuple(roles), token_type="user", school_id=config.EDGE_SCHOOL_ID,
                     attrs={"assertion": True, "offline": not online, "notes": notes})
