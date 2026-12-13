"""v0 (main.py): questions about the conversation itself are answered from the transcript.

main.py loads models at import, so the detector is executed from its source alone."""
import os
import re

import pytest

SRC = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()
NS = {"re": re}
exec(SRC[SRC.index("_CONVERSATION_META_PHRASES = ("):SRC.index("def answer_about_conversation")], NS)
meta = NS["is_conversation_meta_question"]


@pytest.mark.parametrize("q", ["What did I just ask you about?", "what was my last question", "Remind me what I asked",
                               "what were we talking about?", "Do you remember what I said?",
                               "What have we discussed so far", "what did we talk about earlier"])
def test_questions_about_the_conversation(q):
    assert meta(q)


@pytest.mark.parametrize("q", ["What did the Mendel experiment show?", "What is photosynthesis?",
                               "What was the first world war about?", "What did Darwin say about finches?",
                               "Explain this more simply"])
def test_topic_questions_are_not(q):
    assert not meta(q)


def test_small_talk_sees_the_conversation():
    assert "build_conversational_reply(request.message, student_name, session_id)" in SRC
    body = SRC[SRC.index("def build_conversational_reply"):SRC.index("def _render_reaction")]
    assert "build_message_history(session_id" in body
