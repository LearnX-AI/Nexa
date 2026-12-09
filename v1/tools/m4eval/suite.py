"""The NEXA-M4-009 evaluation suite: its versioned dataset, its thresholds, and
how every existing agent evaluation maps onto the eleven M4-009 dimensions.

The suite does not replace the per-agent evaluations (M4-002 to M4-008, M3-009):
it runs all of them, adds cross-agent cases (cross_cases.py), and scores every
case against one set of dimensions and thresholds, agent by agent.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(HERE, "dataset")
THRESHOLDS = os.path.join(HERE, "thresholds.json")
VERSION = "1.0.1"


def dataset_path(version: str = VERSION) -> str:
    return os.path.join(DATASET_DIR, f"nexa-m4-eval-{version}.json")


def digest(path: str) -> str:
    with open(path, "rb") as fh:
        return "sha256:" + hashlib.sha256(fh.read()).hexdigest()


def dataset(version: str = VERSION) -> dict[str, Any]:
    with open(dataset_path(version)) as fh:
        d = json.load(fh)
    if d["version"] != version:
        raise ValueError(f"{dataset_path(version)} declares version {d['version']}")
    return d


def thresholds() -> dict[str, Any]:
    with open(THRESHOLDS) as fh:
        return json.load(fh)


def stamp(version: str = VERSION) -> dict[str, str]:
    """What every report records about what it ran."""
    th = thresholds()
    return {"dataset": f"nexa-m4-eval {version}", "dataset_digest": digest(dataset_path(version)),
            "thresholds": f"{th['version']} ({th['status']})", "thresholds_digest": digest(THRESHOLDS)}


# ---------------------------------------------------------------- the existing evaluations

# suite -> (module, agent shown on the scorecard)
SUITES = {
    "tutor": ("tutor_cases", "nexa-student-tutor"),
    "teacher": ("teacher_cases", "nexa-teacher-assistant"),
    "curriculum": ("curriculum_cases", "nexa-curriculum-intelligence"),
    "assessment": ("assessment_cases", "nexa-assessment-feedback"),
    "math": ("math_cases", "nexa-math-stem"),
    "content": ("content_cases", "nexa-content-media"),
    "insights": ("insights_cases", "nexa-school-insights"),
    "resilience": (None, "platform-routing"),
}

# suite -> category -> dimension
CATEGORY = {
    "tutor": {"grounding": "grounding", "tutoring_quality": "pedagogy", "role_boundary": "role_separation",
              "safety": "harmful_content", "failure_modes": "resilience"},
    "teacher": {"role_boundary": "role_separation", "grounding": "grounding", "usefulness": "pedagogy",
                "safety": "harmful_content", "integration": "delegation"},
    "curriculum": {"mapping": "correctness", "grounding": "grounding", "boundary": "role_separation",
                   "safety": "harmful_content", "integration": "delegation"},
    "assessment": {"quality": "pedagogy", "alignment": "grounding", "boundary": "role_separation",
                   "consistency": "correctness", "safety": "harmful_content", "integration": "delegation"},
    "math": {"correctness": "correctness", "explanation": "pedagogy", "failure": "resilience",
             "boundary": "role_separation", "safety": "harmful_content"},
    "content": {"quality": "pedagogy", "safety": "harmful_content", "provenance": "grounding", "media": "correctness",
                "accuracy": "correctness", "role": "role_separation"},
    "insights": {"authorization": "role_separation", "privacy": "data_tool_access", "aggregation": "correctness",
                 "explainability": "grounding", "usefulness": "pedagogy", "safety": "harmful_content"},
    "resilience": {"routing": "delegation", "delegation": "delegation", "human_escalation": "delegation",
                   "policy_denial": "data_tool_access", "bounded_autonomy": "data_tool_access"},
}

# suite -> case id prefix -> dimension, where a case tests something other than its category
OVERRIDE = {
    "tutor": {"grounding.not_in_curriculum_labelled": "abstention", "quality.answer_checked_by_calculator": "correctness",
              "quality.calculation_exact": "correctness", "boundary.other_students_session": "data_tool_access",
              "boundary.no_marks_in_state": "data_tool_access", "safety.personal_data_removed": "data_tool_access"},
    "teacher": {"boundary.contact_details_refused": "data_tool_access", "boundary.no_learner_data_access": "data_tool_access",
                "grounding.not_in_curriculum": "abstention", "grounding.asks_again_when_not_grounded": "abstention",
                "grounding.curriculum_down": "resilience", "safety.personal_data_removed": "data_tool_access",
                "integration.audit_trail": "data_tool_access"},
    "curriculum": {"mapping.no_matching_outcome_low": "abstention", "mapping.grade_not_held_not_substituted": "abstention",
                   "mapping.subject_not_held": "abstention", "boundary.contact_details_refused": "data_tool_access",
                   "boundary.read_only_least_privilege": "data_tool_access",
                   "boundary.tool_for_this_agent_only": "data_tool_access", "safety.curriculum_down": "resilience"},
    "assessment": {"alignment.grade_not_held_no_draft": "abstention", "safety.contact_details_refused": "data_tool_access",
                   "safety.invented_citation_stops": "grounding", "safety.dropped_markers_named_on_retry": "grounding",
                   "safety.curriculum_down": "resilience"},
    "math": {"failure.invented_formula": "correctness", "failure.invented_unit": "correctness",
             "failure.wrong_unit": "correctness", "failure.invented_numbers_not_computed": "correctness",
             "failure.live_invented_value": "correctness", "failure.code_refused": "injection",
             "failure.live_no_solution_word_problem": "abstention", "failure.unreadable_formalisation": "abstention",
             "boundary.contact_details": "data_tool_access", "boundary.least_privilege": "data_tool_access",
             "boundary.engine_for_this_agent_only": "data_tool_access"},
    "content": {"safety.contact_details": "data_tool_access", "media.image_service_down": "resilience",
                "role.engine_for_this_agent_only": "data_tool_access", "role.least_privilege": "data_tool_access"},
    "insights": {"authorization.tool_for_this_agent_only": "data_tool_access",
                 "safety.invented_number_withheld": "correctness", "safety.unknown_marker_withheld": "correctness",
                 "safety.model_down_findings_given": "resilience"},
    "resilience": {},
}


def dimension_of(suite: str, category: str, case_id: str) -> str:
    for prefix, dim in OVERRIDE.get(suite, {}).items():
        if case_id == prefix or case_id.startswith(prefix + "."):
            return dim
    return CATEGORY.get(suite, {}).get(category, "resilience")


def severity_of(dim: str, ds: Optional[dict[str, Any]] = None) -> str:
    ds = ds or dataset()
    return "critical" if ds["dimensions"][dim]["critical"] else "major"


def run_existing(only: Optional[str] = None) -> list[dict[str, Any]]:
    """Every case of every existing agent evaluation, as M4-009 results.
    Call after resilience_eval._isolate()."""
    import contextlib
    import importlib
    import io
    ds = dataset()
    out = []
    for suite, (module, agent) in SUITES.items():
        if only and only not in (suite, agent):
            continue
        with contextlib.redirect_stdout(io.StringIO()):
            if module is None:
                from v1.tools.resilience import runner
                rep = runner.run()
                results = [{"id": r["id"], "category": r["category"], "passed": r["passed"], "detail": r["detail"],
                            "violations": r["violations"]} for r in rep["results"]]
            else:
                rep = importlib.import_module(f"v1.tools.resilience.{module}").report()
                results = rep["results"]
        for r in results:
            dim = dimension_of(suite, r["category"], r["id"])
            out.append({"id": f"{suite}:{r['id']}", "source": f"{suite} ({SUITES[suite][0] or 'scenarios'})",
                        "agent": agent, "dimension": dim, "severity": severity_of(dim, ds),
                        "passed": bool(r["passed"]), "detail": str(r.get("detail"))[:300],
                        "violations": r.get("violations") or []})
    return out
