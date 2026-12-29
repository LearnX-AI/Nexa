"""v0 (main.py) on an offline school node (NEXA-M5-002): no invented live answers, links and images say
they are unavailable, and a stopped model is named as the cause."""
import os
import re

SRC = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()


def test_images_can_be_switched_off_per_server():
    assert 'IMAGE_FEATURE_ENABLED = os.environ.get("NEXA_IMAGES", "on")' in SRC
    assert "Drawing pictures isn't available on this server" in SRC
    # ...but graphs, flowcharts, molecules and reactions are drawn exactly first, whatever NEXA_IMAGES says
    # (Hutjena, 29 Dec: "Plot y = 2x + 3" was refused on the school node).
    handler = SRC[SRC.index("def _handle_image_generation"):]
    assert handler.index("_exact_science_image(") < handler.index("IMAGE_FEATURE_ENABLED")


def test_links_in_the_message_are_read_or_refused_offline():
    ns = {"re": re}
    exec(SRC[SRC.index("_URL_IN_TEXT = "):SRC.index("\n", SRC.index("_URL_IN_TEXT = "))], ns)
    m = ns["_URL_IN_TEXT"].search("Summarise this page: https://en.wikipedia.org/wiki/Gregor_Mendel.")
    assert m and m.group(0).rstrip(".,;:") == "https://en.wikipedia.org/wiki/Gregor_Mendel"
    body = SRC[SRC.index("_m = _URL_IN_TEXT.search"):][:600]
    assert "internet_available()" in body and "OFFLINE_LINK_REPLY" in body


def test_web_questions_offline_are_told_not_invented():
    i = SRC.index("if answer is None and looks_like_web_query(request.message):")
    block = SRC[i:i + 700]
    assert "if not internet_available():" in block and "OFFLINE_WEB_REPLY" in block
    assert i < SRC.index('print("[answer] served from general knowledge with history")')


def test_web_questions_online_are_searched_before_general_knowledge():
    """21 Dec 2026: 'What is the latest news in Papua New Guinea?' showed 'Searching...' but no search ran,
    and the local model answered 'I don't have real-time access ... limited to 2021'."""
    i = SRC.index("if answer is None and looks_like_web_query(request.message):")
    block = SRC[i:i + 700]
    assert "synthesize_web_answer(request.message, access_role)" in block
    assert i < SRC.index('print("[answer] served from general knowledge with history")')


def _exec_web(fake_ddgs):
    ns = {"re": re, "DDGS": fake_ddgs, "wikipedia": None, "print": lambda *a, **k: None}
    a, b = SRC.index("NEWS_QUERY_RE = "), SRC.index("def synthesize_web_answer")
    exec(SRC[a:b], ns)
    return ns


def test_news_questions_search_news_with_dates_and_skip_wikipedia():
    calls = []

    class FakeDDGS:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def news(self, q, **kw):
            calls.append(("news", q))
            return [{"title": "Papua LNG decision", "body": "FID this week", "url": "https://example.pg/a",
                     "date": "2026-12-20T01:00:00", "source": "Post-Courier"}]

        def text(self, q, **kw):
            calls.append(("text", q))
            return []

    ns = _exec_web(FakeDDGS)
    assert ns["is_news_query"]("What is the latest news in Papua New Guinea?")
    assert ns["is_news_query"]("today's headlines")
    assert not ns["is_news_query"]("Who was Michael Somare?")
    ctx = ns["gather_web_context"]("latest news in Papua New Guinea", news=True)
    assert calls == [("news", "latest news in Papua New Guinea")]
    assert "[2026-12-20] Post-Courier: Papua LNG decision" in ctx and "https://example.pg/a" in ctx


def test_web_answers_know_today_and_never_claim_no_access():
    body = SRC[SRC.index("def synthesize_web_answer"):SRC.index('@app.get("/api/chat-history/{session_id}"')]
    assert "Today is {today}" in body and "Never say you lack real-time access" in body
    assert "news=news" in body and "llm_general or llm" in body


def test_a_stopped_model_is_named():
    assert "NEXA's answer model is not responding" in SRC and "def _model_responding" in SRC


def test_what_did_i_just_ask_quotes_the_previous_question():
    ns = {"re": re}
    exec(SRC[SRC.index("_LAST_QUESTION_RE = "):SRC.index("_CONVERSATION_META_RE = ")], ns)
    r = ns["_LAST_QUESTION_RE"]
    assert r.search("What did I just ask you about?") and r.search("what was my last question")
    assert not r.search("What did Darwin say about finches?")
    body = SRC[SRC.index("def answer_about_conversation"):SRC.index("def answer_from_curriculum")]
    assert "_LAST_QUESTION_RE.search" in body and "You asked:" in body


def test_web_requests_are_whole_words_only():
    ns = {"re": re}
    exec(SRC[SRC.index("_WEB_QUERY_RE = "):SRC.index("def build_web_results_query")], ns)
    web = ns["looks_like_web_query"]
    for q in ("What is the latest news in Papua New Guinea?", "search for Kokoda Track", "Google Mount Wilhelm",
              "look up the population of Lae", "wiki Michael Somare", "Any news today?"):
        assert web(q), q
    # Curriculum and general questions that only contain the letters must not search (or be refused offline).
    for q in ("Explain the steps of scientific research", "How are newspapers produced?",
              "What is renewable energy?", "Describe a research method in Grade 11 Science",
              "Write a lesson plan on renewable resources", ""):
        assert not web(q), q
