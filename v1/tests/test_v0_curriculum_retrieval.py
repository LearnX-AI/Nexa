"""v0 (main.py) curriculum retrieval: a question naming an acronym (PCR) finds the lesson that contains it.

DGX check, 13 Dec 2026: "What are the stages of PCR and what temperature is used at each stage?"
retrieved heat-and-temperature notes, because the embeddings favour 'temperature' and the keyword
rule (4+ letters) dropped 'PCR'. main.py loads models at import, so the retrieval code is executed
from its source with a fake vector store."""
import os
import re

import pytest

SRC = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()


def _slice(start, end):
    return SRC[SRC.index(start):SRC.index(end, SRC.index(start))]


class Doc:
    def __init__(self, text, file):
        self.page_content = text
        self.metadata = {"file": file, "doctype": "LMS Material", "subject": "", "grade": "Unknown"}


HEAT = [Doc(f"Heat and temperature: temperature is measured in degrees; heat flows from hot to cold. "
            f"Each stage of heating raises the temperature {i}.", f"Heat_and_Temperature_{i}.docx") for i in range(14)]
PCR = Doc("PCR stages: denaturation (~94 C) separates the strands; annealing (~57-72 C) primers bind; "
          "extension (~72 C) Taq polymerase builds new strands. About 30 cycles.", "12.3_Biotechnology_1_PCR.docx")


class FakeStore:
    def __init__(self):
        self.calls = []

    def similarity_search_with_score(self, query, k=4, filter=None, where_document=None):
        self.calls.append(where_document)
        if where_document:
            term = where_document["$contains"]
            return [(d, 0.62) for d in HEAT + [PCR] if term in d.page_content][:k]
        return [(d, 0.30 + i * 0.01) for i, d in enumerate(HEAT)][:k]   # embeddings: heat notes nearest


@pytest.fixture
def ns():
    n = {"re": re, "os": os, "LANGCHAIN_AVAILABLE": True, "Chroma": None, "print": lambda *a, **k: None}
    exec(_slice("DOCTYPE_PRIORITY = {", "\n\ndef parse_curriculum_filename"), n)
    exec(_slice("_TOPIC_STOPWORDS = {", "\n\ndef _material_covers_topic"), n)
    exec(_slice("CURRICULUM_MIN_SIMILARITY =", "\ndef build_answer_pdf"), n)
    n["vectorstore"] = FakeStore()
    return n


def test_acronyms_are_keywords(ns):
    assert ns["_query_acronyms"]("What are the stages of PCR and DNA in a PDF?") == ["PCR", "DNA"]
    assert "pcr" in ns["_content_keywords"]("What are the stages of PCR?")


def test_the_pcr_lesson_leads_the_retrieved_material(ns):
    out = ns["retrieve_curriculum_context"]("What are the stages of PCR and what temperature is used at each stage")
    assert out and out["sources"][0] == "12.3_Biotechnology_1_PCR.docx"
    assert {"$contains": "PCR"} in ns["vectorstore"].calls


def test_questions_without_acronyms_are_unchanged(ns):
    out = ns["retrieve_curriculum_context"]("How does heat flow between hot and cold objects")
    assert out and "PCR" not in out["context"]
    assert all(c is None for c in ns["vectorstore"].calls)
