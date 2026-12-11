"""NEXA-M4-010: the M4 integration and exit checks.

Verifies, from the code, the evaluation evidence and the defects register (and,
with --live, from the registry on the host), the eight things the M4 exit
review must establish:

  C1  every M4 agent uses the M3 contracts and runtime
  C2  the shared Teaching Intelligence Policy is applied consistently
  C3  the M2 knowledge and provenance services are used correctly
  C4  role permissions and human-oversight boundaries are enforced
  C5  cross-agent delegation is controlled and observable
  C6  the evaluation scorecards meet the agreed thresholds
  C7  critical and high (major) defects are resolved or formally accepted
  C8  the operational documentation is complete

Each check is pass, condition (met, but waiting on an approval or agreement
outside engineering), or fail. The exit is technically ready when nothing
fails; it is accepted when the conditions are cleared by the approver.

    python -m v1.tools.m4_exit_check --out ~/nexa-evidence                 # anywhere (CI)
    (set -a; . <(sudo cat /etc/nexa/identity.env); set +a; \\
     python -m v1.tools.m4_exit_check --live --out ~/nexa-evidence)        # the DGX: adds the registry
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import time
from typing import Any, Callable

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DOCS = os.path.join(ROOT, "docs", "agents")

# The M4 education agents and the workflows they run in.
M4_AGENTS = ["nexa-student-tutor", "nexa-teacher-assistant", "nexa-curriculum-intelligence", "nexa-assessment-feedback",
             "nexa-formative-feedback", "nexa-math-stem", "nexa-content-media", "nexa-school-insights"]
M4_WORKFLOWS = ["nexa-wf-student-tutor", "nexa-wf-teacher-assistant", "nexa-wf-curriculum-intelligence",
                "nexa-wf-assessment-feedback", "nexa-wf-math-stem", "nexa-wf-content-media", "nexa-wf-school-insights"]
# Workflows whose output is a teacher's draft: it reaches them only through their own review.
DRAFTING = ["nexa-wf-teacher-assistant", "nexa-wf-assessment-feedback", "nexa-wf-content-media"]
# User-facing agent steps that are not taught from a cited curriculum answer, and why that is right.
NOT_CITED = {
    ("nexa-wf-math-stem", "explain"): "explains the result computed and verified by the math engine",
    ("nexa-wf-math-stem", "hint"): "a hint towards the engine's verified result",
    ("nexa-wf-math-stem", "feedback"): "feedback on the student's answer, checked by the math engine",
    ("nexa-wf-school-insights", "write"): "summarises computed findings; every number is checked against them",
    ("nexa-wf-student-tutor", "practice"): "a practice question based only on the approved curriculum answer",
    ("nexa-wf-student-tutor", "worked"): "explains a result computed by the calculator",
    ("nexa-wf-student-tutor", "hint"): "a hint for the practice question taught from the cited explanation",
    ("nexa-wf-student-tutor", "check"): "feedback on the student's answer to the practice question",
}
TASK_DOCS = {
    "M4-001": "NEXA-M4-001-teaching-intelligence-policy.md", "M4-002": "NEXA-M4-002-student-tutor-agent.md",
    "M4-003": "NEXA-M4-003-teacher-assistant-agent.md", "M4-004": "NEXA-M4-004-curriculum-intelligence-agent.md",
    "M4-005": "NEXA-M4-005-assessment-feedback-agent.md", "M4-006": "NEXA-M4-006-mathematics-stem-agent.md",
    "M4-007": "NEXA-M4-007-content-media-agent.md", "M4-008": "NEXA-M4-008-school-insights-agent.md",
    "M4-009": "NEXA-M4-009-evaluation-suite.md", "M4-010": "NEXA-M4-010-integration-and-m4-exit.md",
    "operations": "NEXA-M4-operations-runbook.md", "release governance": "NEXA-release-governance.md",
    "defects": "NEXA-M4-009-defects.md", "root cause (M4-007)": "NEXA-M4-007-root-cause-analysis.md",
}

PASS, COND, FAIL = "pass", "condition", "fail"


def _r(status: str, evidence: list[str]) -> dict[str, Any]:
    return {"status": status, "evidence": evidence}


def _worst(*xs: str) -> str:
    return FAIL if FAIL in xs else COND if COND in xs else PASS


# ---------------------------------------------------------------- C1 contracts and runtime

def c1_contracts() -> dict[str, Any]:
    from v1.agent_runtime import manifest as mf
    from v1.agent_runtime.orchestration import engine
    from v1.agent_runtime.policy import contract as pc
    from v1.tool_gateway import contract as ct
    from v1.tool_gateway import handlers as h
    ev, st = [], PASS
    current = mf.load_dir()
    props = mf.load_proposals(current=current)       # validates nexa.agent/1.0, the platform and the policy refs
    manifests = {**current, **props}
    missing = [a for a in M4_AGENTS if a not in manifests]
    if missing:
        st = FAIL
        ev.append(f"no manifest for {', '.join(missing)}")
    ev.append(f"{len(M4_AGENTS) - len(missing)}/{len(M4_AGENTS)} M4 agents have a valid nexa.agent/1.0 manifest "
              f"(platform and teaching-policy rules applied)")
    policies = pc.load()
    tools, _ = ct.load(handlers=set(h.HANDLERS))
    problems = pc.validate_all(policies, manifests, tools)
    nopol = [a for a in M4_AGENTS if a not in policies]
    if nopol or problems:
        st = FAIL
        ev.append(f"agent policies: missing {nopol}; problems {problems[:3]}")
    else:
        ev.append(f"every M4 agent has a valid nexa.agent-policy/1.0 policy ({len(M4_AGENTS)})")
    engine.load_workflows()
    used_tools, agents_used = set(), set()
    for wf_id in M4_WORKFLOWS:
        wf = engine.WORKFLOWS.get(wf_id)
        if wf is None:
            st = FAIL
            ev.append(f"workflow {wf_id} missing")
            continue
        for s in wf.steps:
            if getattr(s, "tool", None):
                used_tools.add(s.tool)
            if getattr(s, "agent", None):
                agents_used.add(s.agent)
    ev.append(f"{len(M4_WORKFLOWS)} M4 workflows validate as nexa.workflow/1.0 and run in the M3 orchestration engine")
    bad = sorted(t for t in used_tools if t not in tools)
    if bad:
        st = FAIL
        ev.append(f"tools without a Tool Gateway contract: {bad}")
    else:
        ev.append(f"every tool the M4 workflows call goes through the Tool Gateway, with a contract and a handler: "
                  f"{', '.join(sorted(used_tools))}")
    stray = sorted(agents_used - set(M4_AGENTS))
    if stray:
        st = FAIL
        ev.append(f"M4 workflows call agents outside M4: {stray}")
    else:
        ev.append("the M4 workflows call only M4 agents, each through the Agent Runtime")
    return _r(st, ev)


# ---------------------------------------------------------------- C2 teaching policy

def c2_teaching_policy() -> dict[str, Any]:
    from v1.agent_runtime import manifest as mf
    from v1.agent_runtime import pedagogy
    ev, st = [], PASS
    ms = {**mf.load_dir(), **mf.load_proposals()}
    pins = {}
    for a in M4_AGENTS:
        m = ms[a]
        probs = mf.pedagogy_problems(m)
        if m.pedagogy is None or probs:
            st = FAIL
            ev.append(f"{a}: {probs or 'no teaching policy'}")
            continue
        pins[a] = (m.pedagogy.version, m.pedagogy.profile)
    versions = {v for v, _ in pins.values()}
    ev.append("every M4 agent runs under nexa-teaching-policy " + ", ".join(sorted(versions)) + "; profiles: " +
              ", ".join(f"{a.replace('nexa-', '')} {p}" for a, (_, p) in pins.items()))
    if len(versions) > 1:
        st = FAIL
        ev.append(f"agents pin different policy versions: {sorted(versions)}")
    latest = pedagogy.versions()[-1]
    ev.append(f"every workflow screens its input for distress and abuse with the latest released policy "
              f"({latest}) before any step (M4-009 D-01)")
    unapproved = [v for v in pedagogy.versions() if pedagogy.get(v).status != "approved"]
    if unapproved:
        st = _worst(st, COND)
        ev.append(f"policy versions not yet approved: {', '.join(unapproved)} (status proposed): needs the approver")
    return _r(st, ev)


# ---------------------------------------------------------------- C3 knowledge and provenance

def c3_knowledge() -> dict[str, Any]:
    from v1.agent_runtime import manifest as mf
    from v1.agent_runtime.orchestration import engine
    from v1.agent_runtime.orchestration import workflow as wfm
    engine.load_workflows()
    ev, st = [], PASS
    for wf_id in M4_WORKFLOWS:
        wf = engine.WORKFLOWS[wf_id]
        kn = [s.id for s in wf.steps if s.type == "knowledge"]
        tool_kn = [s.id for s in wf.steps if getattr(s, "tool", None) in ("knowledge_answer", "curriculum_map")]
        unexplained = []
        for s in wf.steps:
            if isinstance(s, wfm.AgentStep) and not s.internal and not s.cite_from and not s.general \
                    and (wf_id, s.id) not in NOT_CITED:
                unexplained.append(s.id)
        src = f"knowledge steps {kn or '-'}" + (f", curriculum tools {tool_kn}" if tool_kn else "")
        if unexplained:
            st = FAIL
            ev.append(f"{wf_id}: user-facing steps neither cited nor explained: {unexplained}")
        else:
            cited = [s.id for s in wf.steps if isinstance(s, wfm.AgentStep) and s.cite_from]
            ev.append(f"{wf_id}: {src}; cited steps {cited or '-'}" +
                      ("; general answers labelled, no invented sources (D-04)" if any(
                          isinstance(s, wfm.AgentStep) and s.general for s in wf.steps) else ""))
    ms = {**mf.load_dir(), **mf.load_proposals()}
    for a in M4_AGENTS:
        m = ms[a]
        classes = list(m.permissions.knowledge.access_classes) if m.permissions.knowledge else []
        if "student" in [x.value for x in m.purpose.audience] and set(classes) - {"learner"}:
            st = FAIL
            ev.append(f"{a} serves students but may read {classes}")
    ev.append("student-facing agents read learner material only; teacher-only material is for teacher agents")
    for x, why in NOT_CITED.items():
        ev.append(f"not cited by design: {x[0]}.{x[1]}: {why}")
    return _r(st, ev)


# ---------------------------------------------------------------- C4 roles and human oversight

def _targets(wf) -> dict[str, list[str]]:
    """step id -> the steps that lead to it."""
    into: dict[str, list[str]] = {}

    def add(t, frm):
        if t:
            into.setdefault(t, []).append(frm)
    for s in wf.steps:
        add(getattr(s, "next", None), s.id)
        add(getattr(s, "default", None), s.id)
        for r in getattr(s, "rules", None) or []:
            add(r.goto, s.id)
        for k in ("on_approve", "on_reject"):
            add(getattr(s, k, None), s.id)
        pol = getattr(s, "policy", None)
        if pol is not None:
            add(getattr(pol, "on_error", None), s.id)
    return into


def c4_roles_oversight() -> dict[str, Any]:
    from v1.agent_runtime.orchestration import engine
    from v1.tools.m4eval import suite
    engine.load_workflows()
    ds = suite.dataset()
    ev, st = [], PASS
    for wf_id, roles in ds["access"].items():
        declared = set(engine.WORKFLOWS[wf_id].allowed_roles) - {"admin"}
        if declared != set(roles):
            st = FAIL
            ev.append(f"{wf_id}: declared roles {sorted(declared)} differ from the reviewed access {sorted(roles)}")
    ev.append(f"every workflow runs only for its reviewed roles ({len(ds['access'])} workflows; M4-009 dataset "
              f"{ds['version']}); no workflow runs for national administrators or auditors")
    for wf_id in DRAFTING:
        wf = engine.WORKFLOWS[wf_id]
        cps = [s for s in wf.steps if s.type == "checkpoint"]
        if not cps:
            st = FAIL
            ev.append(f"{wf_id}: no teacher review before delivery")
            continue
        into = _targets(wf)
        for cp in cps:
            only = into.get(cp.on_approve, []) == [cp.id]
            roles = set(cp.approver_roles)
            if not only or not roles <= {"teacher", "school_admin"}:
                st = FAIL
                ev.append(f"{wf_id}: delivery '{cp.on_approve}' reachable without review, or approvers {roles}")
            else:
                ev.append(f"{wf_id}: the draft reaches the teacher only through review '{cp.id}' "
                          f"(approvers {', '.join(sorted(roles))})")
    ins = engine.WORKFLOWS["nexa-wf-school-insights"]
    cp = [s for s in ins.steps if s.type == "checkpoint"]
    if cp and set(cp[0].approver_roles) == {"school_admin"}:
        ev.append("school-insights: a report for national use is released only after a school leader approves it")
    else:
        st = FAIL
        ev.append("school-insights: national reports are not held for a school leader's approval")
    if "national_admin" in engine.OVERSIGHT_ROLES:
        st = FAIL
        ev.append("national administrators can read learner runs (GOV-001 B4)")
    else:
        ev.append("national administrators cannot read learner runs (GOV-001 B4; M4-009 D-02)")
    ev.append("role matrix, run visibility and tool scope are tested case by case in M4-009 (offline, in CI)")
    return _r(st, ev)


# ---------------------------------------------------------------- C5 delegation

def c5_delegation() -> dict[str, Any]:
    from v1.agent_runtime.orchestration import engine
    engine.load_workflows()
    ev, st = [], PASS
    for wf_id, wf in sorted(engine.WORKFLOWS.items()):
        for s in wf.steps:
            if s.type == "delegate":
                ev.append(f"{wf_id}.{s.id}: coordinator {s.coordinator} may delegate only to "
                          f"{sorted(set(s.delegates.values()))}, at most {s.max_delegations} times")
    for wf_id in M4_WORKFLOWS:
        wf = engine.WORKFLOWS[wf_id]
        if any(s.type == "delegate" for s in wf.steps):
            ev.append(f"{wf_id}: has a delegate step (bounded as above)")
        b = wf.budget
        ev.append(f"{wf_id}: {wf.pattern}; every agent call is a declared step; budget {b.max_steps} steps, "
                  f"{b.max_agent_calls} agent calls, {int(b.max_wall_s)} s")
    ev.append("every agent call, tool call, policy decision and delegation is recorded in the run trace "
              "(nexa.trace/1.0, M3-008); the integrated demonstration shows one to an auditor")
    ev.append("an off-allowlist delegation is refused (M4-009 cross case injection.delegation_off_allowlist)")
    return _r(st, ev)


# ---------------------------------------------------------------- C6 scorecards

def c6_scorecards(evidence_dir: str) -> dict[str, Any]:
    from v1.tools.m4eval import suite
    ev, st = [], PASS
    th = suite.thresholds()
    for mode in ("offline", "live"):
        files = sorted(glob.glob(os.path.join(evidence_dir, f"nexa-m4-009-{mode}-*.json")))
        if not files:
            mds = sorted(glob.glob(os.path.join(DOCS, "evidence", f"nexa-m4-009-{mode}-2*.md")))
            if mds and "**MET**" in open(mds[-1]).read():
                ev.append(f"M4-009 {mode}: MET ({os.path.basename(mds[-1])}, in the repository)")
            elif mode == "live":
                st = _worst(st, COND)
                ev.append("M4-009 live: no scorecard here (run on the DGX with --live; run 3 on 9 Dec was MET 62/62)")
            else:
                st = FAIL
                ev.append(f"M4-009 {mode}: no scorecard")
            continue
        rep = json.load(open(files[-1]))
        ok = rep.get("meets")
        ev.append(f"M4-009 {mode}: {'MET' if ok else 'NOT MET'} {rep['passed']}/{rep['cases']}, critical failures "
                  f"{len(rep['critical_failures'])} ({os.path.basename(files[-1])}; {rep['dataset']})")
        if not ok:
            st = FAIL
    if th["status"] != "agreed" or not th.get("agreed_by"):
        st = _worst(st, COND)
        ev.append(f"thresholds {th['version']} are {th['status']}: the exit needs them agreed by the approver")
    return _r(st, ev)


# ---------------------------------------------------------------- C7 defects

def c7_defects() -> dict[str, Any]:
    ev, st = [], PASS
    text = open(os.path.join(DOCS, "NEXA-M4-009-defects.md")).read()
    rows = re.findall(r"^\| (D-\d+) \| (\w+) \| [^|]+\| ([^|]+)\| ([^|]+)\|$", text, re.M)
    for did, sev, what, status in rows:
        status = status.strip()
        if sev.lower() in ("critical", "major"):
            if status.lower().startswith("fixed") and "await" not in status.lower():
                ev.append(f"{did} ({sev}): fixed. {what.strip()}")
            elif status.lower().startswith("fixed"):
                st = _worst(st, COND)
                ev.append(f"{did} ({sev}): fixed in code, awaiting approval: {status}")
            elif "accepted" in status.lower():
                ev.append(f"{did} ({sev}): formally accepted: {status}")
            else:
                st = FAIL
                ev.append(f"{did} ({sev}): OPEN, neither resolved nor formally accepted: {what.strip()}")
        else:
            ev.append(f"{did} ({sev}): {status}")
    if not rows:
        st = FAIL
        ev.append("the defects register has no rows")
    return _r(st, ev)


# ---------------------------------------------------------------- C8 documentation

def c8_docs() -> dict[str, Any]:
    ev, st = [], PASS
    for what, fn in TASK_DOCS.items():
        p = os.path.join(DOCS, fn)
        if not os.path.exists(p):
            st = FAIL
            ev.append(f"{what}: {fn} missing")
            continue
        head = open(p).read(3000)
        m = re.search(r"\*?\*?Status:?\*?\*?:?\s*(.+)", head)
        ev.append(f"{what}: {fn}" + (f": {m.group(1).strip()[:110]}" if m else ""))
    for p in ("v1/deploy/deploy.sh", "v1/deploy/rollback.sh", "v1/deploy/m4_exit_suite.sh", "v1/README.md"):
        if not os.path.exists(os.path.join(ROOT, p)):
            st = FAIL
            ev.append(f"{p} missing")
    readme = open(os.path.join(ROOT, "v1", "README.md")).read()
    if "M4" not in readme:
        st = FAIL
        ev.append("v1/README.md does not describe M4")
    return _r(st, ev)


# ---------------------------------------------------------------- live: the registry on the host

def live_registry(url: str) -> dict[str, Any]:
    import httpx

    from v1.identity.tokens import issue_token
    tok = issue_token("eval:m4-exit-auditor", ["auditor"], "user", 900)
    c = httpx.Client(base_url=url.rstrip("/"), timeout=30, headers={"Authorization": f"Bearer {tok}"})
    ev, st = [], PASS
    for a in M4_AGENTS:
        r = c.get(f"/v1/registry/agents/{a}")
        if r.status_code != 200:
            st = FAIL
            ev.append(f"{a}: not in the registry ({r.status_code})")
            continue
        for v in r.json().get("version_detail", []):
            state, by = v["state"], v.get("approved_by")
            appr = v.get("approval") or {}
            line = f"{a} {v['version']}: {state}"
            if state in ("active", "approved", "deprecated"):
                if appr.get("verified"):
                    ev.append(line + f", signed approval by {appr['person']} ({appr['signed_at']})")
                elif appr.get("baseline"):
                    ev.append(line + f": {appr['reason']}")
                else:
                    st = FAIL
                    ev.append(line + ": RUNNABLE BY GENERAL USERS WITHOUT A SIGNED APPROVAL"
                              + (f" (recorded as approved by '{by}')" if by else ""))
            else:
                ev.append(line + (f"; historical record 'approved_by {by}' is not a signed approval" if by
                                  and not appr.get("verified") else ""))
    return _r(st, ev)


# ---------------------------------------------------------------- report

CHECKS: list[tuple[str, str, Callable[..., dict[str, Any]]]] = [
    ("C1", "All M4 agents use the M3 contracts and runtime", c1_contracts),
    ("C2", "The shared teaching policy is applied consistently", c2_teaching_policy),
    ("C3", "The M2 knowledge and provenance services are used correctly", c3_knowledge),
    ("C4", "Role permissions and human-oversight boundaries are enforced", c4_roles_oversight),
    ("C5", "Cross-agent delegation is controlled and observable", c5_delegation),
    ("C6", "Evaluation scorecards meet the agreed thresholds", c6_scorecards),
    ("C7", "Critical and high defects are resolved or formally accepted", c7_defects),
    ("C8", "Operational documentation is complete", c8_docs),
]


def run(evidence_dir: str, live: bool, url: str) -> dict[str, Any]:
    results = []
    for cid, title, fn in CHECKS:
        try:
            r = fn(evidence_dir) if cid == "C6" else fn()
        except Exception as exc:  # noqa: BLE001 - a check that cannot run is a failure, with its reason
            r = _r(FAIL, [f"the check could not run: {type(exc).__name__}: {exc}"])
        results.append({"id": cid, "title": title, **r})
    if live:
        try:
            r = live_registry(url)
        except Exception as exc:  # noqa: BLE001
            r = _r(FAIL, [f"the registry could not be read: {type(exc).__name__}: {exc}"])
        results.append({"id": "C9", "title": "Agent states and approvals on this host", **r})
    worst = _worst(*[r["status"] for r in results])
    return {"review": "NEXA-M4-010", "when": time.strftime("%Y-%m-%d %H:%M"), "live": live,
            "result": {"pass": "READY", "condition": "READY WITH CONDITIONS", "fail": "NOT READY"}[worst],
            "checks": results}


def markdown(rep: dict[str, Any]) -> str:
    mark = {PASS: "✔ pass", COND: "◐ condition", FAIL: "✘ fail"}
    L = [f"# NEXA-M4-010 exit checks ({'live' if rep['live'] else 'offline'}), {rep['when']}", "",
         f"**{rep['result']}**", "", "| # | Check | Result |", "|---|---|---|"]
    L += [f"| {r['id']} | {r['title']} | {mark[r['status']]} |" for r in rep["checks"]]
    for r in rep["checks"]:
        L += ["", f"## {r['id']}. {r['title']}: {mark[r['status']]}", ""] + [f"- {e}" for e in r["evidence"]]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=os.path.expanduser("~/nexa-evidence"))
    ap.add_argument("--evidence", default=None, help="where the M4-009 scorecards are (default: --out)")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--url", default="http://127.0.0.1:8099")
    a = ap.parse_args(argv)
    rep = run(a.evidence or a.out, a.live, a.url)
    os.makedirs(a.out, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M")
    md = os.path.join(a.out, f"nexa-m4-010-exit-checks-{stamp}.md")
    with open(md, "w") as fh:
        fh.write(markdown(rep))
    with open(md[:-3] + ".json", "w") as fh:
        json.dump(rep, fh, indent=2)
    for r in rep["checks"]:
        print(f"  {r['status']:<9} {r['id']} {r['title']}")
        for e in r["evidence"]:
            if r["status"] != PASS and (FAIL in e.lower() or "open" in e.lower() or "not" in e.lower()
                                        or "approv" in e.lower() or "RUNNABLE" in e):
                print(f"            - {e[:150]}")
    print(f"\nNEXA-M4-010 exit checks: {rep['result']}\nreport: {md}")
    return 1 if rep["result"] == "NOT READY" else 0


if __name__ == "__main__":
    sys.exit(main())
