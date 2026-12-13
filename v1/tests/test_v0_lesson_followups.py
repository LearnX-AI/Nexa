"""v0 (main.py): 'Create a lesson plan' asks its follow-up questions even in a chat that has a document.

LMS demo check, 13 Dec 2026: in a chat with the Punnett squares lesson note uploaded, 'Create a lesson
plan.' produced a Punnett-squares plan without asking anything. A document is the source only when the
teacher points at it; otherwise the topic, grade, subject and duration are asked for, one at a time."""
import os
import re

SRC = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()
NS = {"re": re}
exec(SRC[SRC.index("_DOC_REFERENCE_RE = re.compile("):SRC.index("\n\n\n_QTYPE_LABELS")], NS)
exec(SRC[SRC.index("_LESSON_SLOTS = ["):SRC.index("def _extract_uploaded_text")], NS)
exec(SRC[SRC.index("_REFERS_BACK_RE = "):SRC.index("def build_lesson_request")], NS)
uses = NS["lesson_uses_material"]
DOC = "Punnett squares and monohybrid crosses. A Punnett square predicts the genotypes of offspring " * 3


def test_a_plain_request_in_a_chat_with_a_document_asks_for_the_topic():
    assert not uses("Create a lesson plan.", "", DOC)
    assert not uses("Create a lesson plan on acids and bases", "", DOC)
    assert NS["next_missing_lesson_slot"]({"topic": "", "grade": "", "subject": "", "duration": ""})[0] == "topic"


def test_pointing_at_the_document_uses_it():
    for m in ("Create a lesson plan from this document", "Make a lesson plan using the uploaded notes",
              "Create a lesson plan on this"):
        assert uses(m, "", DOC), m


def test_a_reply_to_a_message_uses_that_message():
    assert uses("Create a lesson plan", DOC, "")


def test_with_material_the_remaining_details_are_still_asked():
    spec = {"topic": "Punnett squares", "grade": "", "subject": "", "duration": "", "use_material": True}
    assert NS["next_missing_lesson_slot"](spec) == ("grade", "Which grade is it for?")


def test_the_flow_always_asks_when_a_detail_is_missing():
    body = SRC[SRC.index("# ---- LESSON PLAN (teacher only) ----"):SRC.index("# ---- QUESTION GENERATION")]
    assert "if slot:\n" in body and "if slot and not (source_text" not in body
    assert "get_recent_turns_text(session_id, n=6) if refers_back else" in body


NS2 = {"re": re, "print": lambda *a, **k: None}
exec(SRC[SRC.index("def ground_lesson_spec"):SRC.index("_LESSON_SLOTS = [")], NS2)
ground = NS2["ground_lesson_spec"]
INVENTED = {"topic": "Photosynthesis", "grade": "Grade 11", "subject": "Biology", "duration": "40 minutes"}


def test_details_the_teacher_did_not_give_are_dropped_and_asked():
    """DGX 13 Dec 2026: 'Create a lesson plan.' came back as a Grade 11 Biology photosynthesis plan."""
    assert ground(INVENTED, "Create a lesson plan.") == {"topic": "", "grade": "", "subject": "", "duration": ""}


def test_details_the_teacher_gave_are_kept():
    m = "Create a 40 minute lesson plan on photosynthesis for Grade 11 Biology"
    assert ground(INVENTED, m) == INVENTED
    assert ground(INVENTED, "lesson plan on photosynthesis")["topic"] == "Photosynthesis"
    assert ground(INVENTED, "lesson plan on photosynthesis")["grade"] == ""
    assert ground({**INVENTED, "duration": "1 hour"}, "a one-period lesson")["duration"] == ""
    assert ground({**INVENTED, "duration": "1 hour"}, "a 1 hour lesson")["duration"] == "1 hour"


def test_the_extracted_spec_is_grounded_before_asking():
    body = SRC[SRC.index("# ---- LESSON PLAN (teacher only) ----"):SRC.index("# ---- QUESTION GENERATION")]
    assert "spec = ground_lesson_spec(extract_lesson_spec_llm(" in body
