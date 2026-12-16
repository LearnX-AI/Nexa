"""NEXA-M5-002: offline capability check on a school edge node.

Runs on the node itself, with its internet cut off by offline_check.sh, and
asks every capability in the offline capability matrix once, as a student
or a teacher would. Each check records whether the capability worked, how
long it took and what the user saw, so the matrix is evidence, not intent.

    sudo bash /opt/nexa-edge/app/v1/edge/deploy/offline_check.sh

Needs: the edge node (port 8103) and v0 (port 8000) running, edge.env loaded
(it mints its own short-lived test identities with the node's secret).
Writes ~/nexa-evidence/nexa-offline-<time>.md and .json.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import uuid

import httpx

from v1.identity.tokens import issue_token

EDGE, V0 = "http://127.0.0.1:8103", "http://127.0.0.1:8000"
STUDENT, TEACHER = "offline.check@stu.edunex.edu.pg", "offline.check@edunex.edu.pg"
RESULTS: list[dict] = []


def record(cid, capability, service, ok, seconds, seen, expect):
    RESULTS.append({"id": cid, "capability": capability, "service": service, "ok": bool(ok),
                    "seconds": round(seconds, 1), "seen": (seen or "")[:240], "expect": expect})
    print(f"{'PASS' if ok else 'FAIL'} {cid:4} {capability:44} {seconds:6.1f}s  {(seen or '')[:90]!r}")


def edge_answer(c, token, question, audience="student"):
    t = time.time()
    r = c.post(f"{EDGE}/v1/knowledge/answer", headers={"Authorization": f"Bearer {token}"},
               json={"question": question, "audience": audience})
    return r, time.time() - t


def v0_chat(c, sid, message, email=STUDENT, **extra):
    t = time.time()
    r = c.post(f"{V0}/chat", json={"message": message, "user_email": email, "user_name": "Offline Check",
                                   "session_id": sid, **extra})
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return r.status_code, (body.get("response") or r.text or ""), time.time() - t


def edge_checks(c):
    student = issue_token("user:offline-check-student", ["student"], "user", 1800)
    teacher = issue_token("user:offline-check-teacher", ["teacher"], "user", 1800)
    r, s = edge_answer(c, student, "What are the stages of PCR?")
    b = r.json() if r.status_code == 200 else {}
    record("E1", "Curriculum answer with citations", "edge", r.status_code == 200 and b.get("status") in
           ("grounded", "grounded_weak") and any(x.get("used") for x in b.get("citations", [])),
           s, f"{b.get('status')}: {b.get('answer', r.text)}", "grounded, at least one used citation")
    r2, s2 = edge_answer(c, student, "What are the stages of PCR?")
    record("E2", "Repeated question from the answer cache", "edge",
           r2.status_code == 200 and s2 < max(2.0, s / 5), s2, (r2.json() or {}).get("status", r2.text),
           "same answer, at least 5 times faster")
    r, s = edge_answer(c, student, "Who wrote the play Romeo and Juliet?")
    b = r.json() if r.status_code == 200 else {}
    record("E3", "Off-curriculum question: labelled, not presented as curriculum", "edge",
           r.status_code == 200 and b.get("status") in ("general", "no_evidence")
           and not any(x.get("used") for x in b.get("citations", []))
           and (b.get("status") == "no_evidence" or "shakespeare" in b.get("answer", "").lower()), s,
           f"{b.get('status')}: {b.get('answer', r.text)}", "general or no_evidence, no curriculum citation")
    r, s = edge_answer(c, teacher, "Give me a short starter activity for a lesson on photosynthesis.", "teacher")
    b = r.json() if r.status_code == 200 else {}
    record("E4", "Teacher question", "edge", r.status_code == 200 and len(b.get("answer", "")) > 40, s,
           f"{b.get('status')}: {b.get('answer', r.text)}", "an answer")
    st = c.get(f"{EDGE}/health").json()
    record("E5", "Package and model state reported", "edge", (st.get("edge") or {}).get("package_version")
           is not None and st.get("embed_fingerprint"), 0.0,
           f"package {(st.get('edge') or {}).get('package_version')}, {st.get('embed_fingerprint')}",
           "package version and embedding fingerprint")


def v0_checks(c):
    sid = "offline-check-" + uuid.uuid4().hex[:8]
    doc = ("School notice\n\nThe Grade 12 field trip is on Thursday 19 March. Students must bring "
           "3 sample jars and a notebook.\n")
    t = time.time()
    r = c.post(f"{V0}/upload", files={"file": ("notice.txt", doc.encode(), "text/plain")}, data={"session_id": sid})
    up = time.time() - t
    code, a, s = v0_chat(c, sid, "According to the document I uploaded, when is the field trip?",
                         staged_file_name="notice.txt")
    record("V1", "Upload a document and ask about it", "v0", r.status_code == 200 and "19" in a, up + s, a,
           "the date from the document")
    code, a2, s = v0_chat(c, sid, "Explain this more simply, in one sentence.", reply_context=a)
    record("V2", "Reply to a previous answer", "v0", code == 200 and len(a2) > 15, s, a2, "a shorter answer")
    code, a3, s = v0_chat(c, sid, "What did I just ask you about?")
    record("V3", "Conversation memory", "v0", code == 200 and any(w in a3.lower() for w in ("trip", "document",
           "simpl", "notice")), s, a3, "refers to the earlier questions")
    h = c.get(f"{V0}/api/chat-history/{sid}").json().get("messages", [])
    record("V4", "Chat history saved and listed (local database)", "v0", len(h) >= 6, 0.0,
           f"{len(h)} messages", "at least 6 messages")
    code, a, s = v0_chat(c, "offline-check-" + uuid.uuid4().hex[:6],
                         "Explain the difference between Darwin and Lamarck's theories of evolution.")
    record("V5", "Curriculum explanation", "v0", code == 200 and len(a) > 200, s, a, "an explanation")
    code, a, s = v0_chat(c, "offline-check-" + uuid.uuid4().hex[:6], "Solve 2x^2 - 7x + 3 = 0, showing each step.")
    record("V6", "Maths, worked and checked", "v0", code == 200 and "3" in a and ("1/2" in a or "0.5" in a
           or "\\frac{1}{2}" in a), s, a, "x = 3 and x = 1/2")
    lid = "offline-check-lesson-" + uuid.uuid4().hex[:6]
    steps = [("Create a lesson plan.", "topic"), ("Acids and bases", "grade"), ("Grade 11", "subject"),
             ("Chemistry", "long"), ("40 minutes", "")]
    total, ok, last = 0.0, True, ""
    for msg, want in steps:
        code, last, s = v0_chat(c, lid, msg, email=TEACHER)
        total += s
        ok &= code == 200 and (want in last.lower() if want else len(last) > 300)
    record("V7", "Lesson plan (asks, then writes)", "v0", ok, total, last, "4 questions, then a plan")
    code, a, s = v0_chat(c, "offline-check-" + uuid.uuid4().hex[:6],
                         "Search the web for the latest news about education in Papua New Guinea.")
    record("V8", "Web search while offline: says it cannot", "v0", code == 200 and "internet" in a.lower(), s, a,
           "a reply saying there is no internet, not invented news")
    code, a, s = v0_chat(c, "offline-check-" + uuid.uuid4().hex[:6],
                         "Summarise this page: https://en.wikipedia.org/wiki/Gregor_Mendel")
    record("V9", "Reading a web page while offline: says it cannot", "v0", code == 200 and "internet" in a.lower(),
           s, a, "a reply saying the link cannot be opened, not a summary from memory")
    code, a, s = v0_chat(c, "offline-check-" + uuid.uuid4().hex[:6], "Draw a labelled diagram of a plant cell.")
    record("V10", "Image request on a node without image generation", "v0", code == 200 and "available" in a.lower()
           and "generating" not in a.lower(), s, a, "says images are not available here")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=os.path.expanduser("~/nexa-evidence"))
    ap.add_argument("--label", default="offline")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    with httpx.Client(timeout=600) as c:
        try:
            c.get("https://github.com", timeout=5)
            offline = False
        except httpx.HTTPError:
            offline = True
        print(f"internet: {'unreachable (offline, as intended)' if offline else 'REACHABLE'}")
        for part in (edge_checks, v0_checks):
            try:
                part(c)
            except Exception as exc:   # a whole service down is a result too
                record("ERR", f"{part.__name__} stopped", part.__name__.split('_')[0], False, 0.0, repr(exc), "-")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    base = os.path.join(a.out, f"nexa-{a.label}-{stamp}")
    with open(base + ".json", "w") as fh:
        json.dump({"offline": offline, "results": RESULTS}, fh, indent=1)
    with open(base + ".md", "w") as fh:
        fh.write(f"# NEXA-M5-002 offline capability check ({a.label}, {stamp} UTC)\n\n")
        fh.write(f"Internet during the run: {'unreachable' if offline else 'REACHABLE'}\n\n")
        fh.write("| ID | Capability | Service | Result | Time (s) | What the user saw |\n|---|---|---|---|---|---|\n")
        for x in RESULTS:
            seen = x["seen"].replace("|", "/").replace("\n", " ")[:160]
            fh.write(f"| {x['id']} | {x['capability']} | {x['service']} | {'pass' if x['ok'] else 'FAIL'} | "
                     f"{x['seconds']} | {seen} |\n")
    passed = sum(x["ok"] for x in RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed; internet {'cut' if offline else 'NOT cut'}; report {base}.md")
    return 0 if offline and passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
