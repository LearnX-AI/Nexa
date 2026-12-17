"""edge_lessons_to_v0: loads a school package's LMS lessons into the v0 chat."""
import io
import json
import sqlite3

import docx

from v1.tools import edge_lessons_to_v0 as t


def _pkg(tmp_path, rows):
    home = tmp_path / "edge"
    d = home / "packages" / "v3"
    d.mkdir(parents=True)
    (home / "current").write_text("3\n")
    con = sqlite3.connect(d / "knowledge.sqlite")
    con.execute("CREATE TABLE chunks (chunk_id TEXT, version_id TEXT, text TEXT, metadata TEXT, vector BLOB, embedding_text TEXT)")
    for cid, vid, text, md in rows:
        con.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?)", (cid, vid, text, json.dumps(md), b"", text))
    con.commit()
    con.close()
    return str(home)


def _md(**kw):
    return {"source_type": "lms_content", "title": "DNA Replication", "subject": "Biology",
            "grade_levels": [12], **kw}


def test_only_learner_lessons_in_reading_order(tmp_path):
    home = _pkg(tmp_path, [
        ("b", "v1", "Second part.", _md(next_chunk_id=None)),
        ("a", "v1", "First part.", _md(next_chunk_id="b")),
        ("c", "v2", "Secret key.", _md(title="Answers", access_classification="teacher_only")),
        ("d", "v3", "Syllabus text.", _md(source_type="official_syllabus", title="Syllabus")),
    ])
    found, skipped = t.lessons(t.package_db(home), {"lms_content"}, False)
    assert [x["title"] for x in found] == ["DNA Replication"]
    assert found[0]["text"] == "First part.\n\nSecond part." and found[0]["grade"] == "12"
    assert skipped == {"teacher-only or restricted": 1, "not a lesson": 1}
    found, _ = t.lessons(t.package_db(home), {"lms_content"}, True)
    assert {x["title"] for x in found} == {"DNA Replication", "Answers"}


def test_the_word_file_is_readable_by_v0():
    d = docx.Document(io.BytesIO(t.docx_bytes("PCR & gels", "Denature <95 C>.\nAnneal.")))
    assert [p.text for p in d.paragraphs] == ["PCR & gels", "Denature <95 C>.", "Anneal."]


def test_dry_run_loads_nothing_and_apply_loads_each_lesson_once(tmp_path, monkeypatch, capsys):
    home = _pkg(tmp_path, [("a", "v1", "Text.", _md())])
    env = tmp_path / "v0.env"
    env.write_text("NEXA_INGEST_TOKEN=tok\n")
    state = tmp_path / "state.json"
    sent = []
    monkeypatch.setattr(t, "ingest", lambda v0, token, x: sent.append((token, x["title"])) or {"status": "ok", "chunks": 1})
    args = ["--home", home, "--env", str(env), "--state", str(state)]
    assert t.main(args) == 0 and sent == []
    assert t.main(args + ["--apply"]) == 0 and sent == [("tok", "DNA Replication")]
    assert t.main(args + ["--apply"]) == 0 and len(sent) == 1
    assert "already loaded" in capsys.readouterr().out
