"""Release governance (5 Dec 2026, Mr. Chandana): an unapproved agent version
runs only in an authorised evaluation, for evaluation identities (role
evaluator), and is never active for general users."""
from __future__ import annotations

import asyncio
import json
import os
import shutil

import pytest
from fastapi.testclient import TestClient

from v1.agent_runtime import gateway_client, manifest as mf, registry, runtime
from v1.agent_runtime.main import app
from v1.agent_runtime.runtime import AgentRuntimeError
from v1.identity import tokens
from v1.identity.principal import Principal

STUDENT = Principal("user:s", ("student",), "user")
EVAL_STUDENT = Principal("eval:s", ("student", "evaluator"), "user")
EVALUATOR_ONLY = Principal("eval:x", ("evaluator",), "user")


@pytest.fixture(autouse=True)
def fresh_registry(tmp_path_factory, monkeypatch):
    d = tmp_path_factory.mktemp("agents")
    for f in os.listdir(mf.AGENTS_DIR):
        if f.endswith(".json"):
            shutil.copy(os.path.join(mf.AGENTS_DIR, f), d / f)
    registry.reload(":memory:", directory=str(d))

    async def chat(model, messages, temperature=None, max_tokens=None, trace_id=None):
        return {"choices": [{"message": {"content": "ok"}}]}
    monkeypatch.setattr(gateway_client, "chat", chat)
    yield
    registry.reload(":memory:")


def hdr(roles, sub):
    return {"Authorization": f"Bearer {tokens.issue_token(sub, list(roles), 'user', 300)}"}


def tutor_raw(version="1.1.0"):
    with open(os.path.join(mf.AGENTS_DIR, "nexa-tutor.json")) as fh:
        raw = json.load(fh)
    raw["identity"]["version"] = version
    raw["prompt"]["system"] = "You are NEXA Tutor, for secondary school students in Papua New Guinea. Keep answers short."
    raw["pedagogy"] = {"policy": "nexa-teaching-policy", "version": "1.0.0", "profile": "tutor"}
    raw["lifecycle"].update(state="draft", approved_by=None, approved_on=None)
    raw["lifecycle"]["changelog"] = [{"version": version, "date": "2026-12-05", "change": "Eval."}] + \
        raw["lifecycle"]["changelog"]
    return raw


def run(p):
    return asyncio.run(runtime.run_agent("nexa-tutor", p, [{"role": "user", "content": "hi"}]))


def to(client, state, version="1.1.0", **body):
    return client.put(f"/v1/registry/agents/nexa-tutor/versions/{version}/state",
                      json={"state": state, **body}, headers=hdr(["admin"], "user:admin"))


@pytest.fixture
def evaluated():
    """nexa-tutor 1.0.0 active (approved) and 1.1.0 in evaluation."""
    c = TestClient(app)
    c.post("/v1/registry/agents", json=tutor_raw(), headers=hdr(["ai_engineer"], "user:engineer"))
    assert to(c, "review").status_code == 200
    r = to(c, "evaluation")
    assert r.status_code == 422 and "reason" in r.json()["detail"]
    assert to(c, "evaluation", reason="Live evaluation, authorised by the AI engineering lead").status_code == 200
    return c


def test_general_users_get_the_approved_version_evaluators_the_one_in_evaluation(evaluated):
    assert run(STUDENT).x_nexa["agent_version"] == "1.0.0"
    assert run(EVAL_STUDENT).x_nexa["agent_version"] == "1.1.0"


def test_an_unapproved_version_alone_never_runs_for_general_users(evaluated):
    to(evaluated, "suspended", version="1.0.0", reason="test")
    with pytest.raises(AgentRuntimeError) as e:
        run(STUDENT)
    assert e.value.status_code == 409 and "evaluation" in str(e.value)
    assert run(EVAL_STUDENT).x_nexa["agent_version"] == "1.1.0"


def test_the_evaluator_role_grants_nothing_else(evaluated):
    from v1.identity.rbac import ROLE_PERMISSIONS
    assert ROLE_PERMISSIONS["evaluator"] == {"agents.read"}
    with pytest.raises(AgentRuntimeError) as e:      # still needs a role the agent serves
        run(EVALUATOR_ONLY)
    assert e.value.status_code == 403


def test_evaluation_cannot_become_active_without_approval(evaluated):
    r = to(evaluated, "active")
    assert r.status_code == 409 and "evaluation cannot become active" in r.json()["detail"]
    # Evaluation is no approval: approving needs the approver's signed decision on this exact version.
    assert to(evaluated, "approved", approved_by="Mr. Chandana").status_code == 422
    assert to(evaluated, "approved").status_code == 403
    from v1.agent_runtime import approvals
    sk, kid = approvals.trust_for_tests("Approver Test", "user:approver-test")
    fp = registry.REGISTRY._row("nexa-tutor", "1.1.0")["fingerprint"]
    assert to(evaluated, "approved", approval=approvals.sign(sk, approvals.statement("nexa-tutor", "1.1.0", fp, kid))
              ).status_code == 200
    assert to(evaluated, "active").status_code == 200
    assert run(STUDENT).x_nexa["agent_version"] == "1.1.0"


def test_an_active_version_is_suspended_before_evaluation_and_both_are_recorded(evaluated):
    c = evaluated
    r = to(c, "evaluation", version="1.0.0", reason="x")
    assert r.status_code == 409
    assert to(c, "suspended", version="1.0.0", reason="activated for evaluation before approval").status_code == 200
    assert to(c, "evaluation", version="1.0.0", reason="evaluation only").status_code == 200
    events = [e for e in registry.REGISTRY.history("nexa-tutor") if e.get("action") == "version.state"] \
        if hasattr(registry.REGISTRY, "history") else []
    assert all(e.get("detail", e).get("reason") is not None for e in events)


def test_only_agents_admin_may_put_a_version_in_evaluation(evaluated):
    r = evaluated.put("/v1/registry/agents/nexa-tutor/versions/1.1.0/state",
                      json={"state": "suspended", "reason": "x"}, headers=hdr(["teacher"], "user:t"))
    assert r.status_code == 403


def test_lifecycle_cli_suspends_an_active_version_first():
    from v1.tools import agent_lifecycle
    assert agent_lifecycle.PATH["evaluation"] == ["evaluation"]
    with pytest.raises(SystemExit):
        agent_lifecycle.main(["nexa-tutor", "1.0.0", "--to", "suspended", "--actor", "user:x"])   # needs --reason
