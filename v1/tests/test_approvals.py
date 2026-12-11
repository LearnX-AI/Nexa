"""Signed release approvals (the approver's decision of 12 Dec 2026, item 1): only the
approver's own key can approve a version for schools, for that exact version, with
four eyes; a typed name is refused; history is kept."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from v1.agent_runtime import approvals
from v1.agent_runtime import registry
from v1.shared import ed25519

# RFC 8032 section 7.1, tests 1 and 2.
RFC = [("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f05"
        "95bbe24655141438e7a100b"),
       ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb"
        "4302aeeb00d291612bb0c00")]


@pytest.mark.parametrize("sk,pk,msg,sig", RFC)
def test_ed25519_matches_rfc_8032(sk, pk, msg, sig):
    sk, pk, msg, sig = map(bytes.fromhex, (sk, pk, msg, sig))
    assert ed25519.public_key(sk) == pk and ed25519.sign(sk, msg) == sig and ed25519.verify(pk, msg, sig)
    assert not ed25519.verify(pk, msg + b"x", sig) and not ed25519.verify(pk, msg, sig[:-1] + bytes([sig[-1] ^ 1]))


# ---------------------------------------------------------------- the registry

@pytest.fixture
def reg():
    registry.reload(":memory:")
    r = registry.REGISTRY
    r.set_state("nexa-curriculum-tutor", "0.2.0", "review", "user:admin") \
        if r._row("nexa-curriculum-tutor", "0.2.0")["state"] == "draft" else None
    return r


@pytest.fixture
def key():
    return approvals.trust_for_tests("Approver Test", "user:approver-test")


def _signed(reg, key, agent="nexa-curriculum-tutor", version="0.2.0", **kw):
    sk, kid = key
    fp = reg._row(agent, version)["fingerprint"]
    return approvals.sign(sk, approvals.statement(agent, version, kw.pop("fingerprint", fp), kid, **kw))


def test_only_a_signed_approval_of_this_exact_version_approves(reg, key):
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops", approved_by="Mr. Chandana")
    assert e.value.status_code == 422 and "cannot be typed" in e.value.detail
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops")
    assert e.value.status_code == 403
    out = reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops", approval=_signed(reg, key))
    assert out["state"] == "approved"
    v = next(x for x in reg.versions("nexa-curriculum-tutor") if x["version"] == "0.2.0")
    assert v["approved_by"] == "Approver Test" and v["approval"]["verified"]
    assert reg.set_state("nexa-curriculum-tutor", "0.2.0", "active", "user:ops")["state"] == "active"
    ev = [e for e in reg.history("nexa-curriculum-tutor") if e["action"] == "version.approval"][0]
    assert ev["detail"]["approval"]["signature"] and ev["detail"]["approver"] == "Approver Test"


@pytest.mark.parametrize("change,status,why", [
    (lambda a: a["statement"].update(version="9.9.9"), 403, "not nexa-curriculum-tutor 0.2.0"),
    (lambda a: a["statement"].update(fingerprint="sha256:" + "0" * 64), 403, "what was approved is not"),
    (lambda a: a["statement"].update(note="changed after signing"), 403, "does not verify"),
    (lambda a: a.update(signature=base64.b64encode(b"\0" * 64).decode()), 403, "does not verify"),
    (lambda a: a["statement"].update(approver_key="nexa-approver:0000000000000000"), 403, "not a registered"),
    (lambda a: a["statement"].pop("scope"), 422, "exactly the fields"),
])
def test_a_changed_or_forged_approval_is_refused(reg, key, change, status, why):
    a = _signed(reg, key)
    change(a)
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops", approval=a)
    assert e.value.status_code == status and why in e.value.detail
    assert reg._row("nexa-curriculum-tutor", "0.2.0")["state"] != "approved"


def test_an_approval_of_one_version_cannot_activate_another(reg, key):
    a = _signed(reg, key)                                # signed for nexa-curriculum-tutor 0.2.0
    reg.set_state("nexa-tutor", "1.0.0", "suspended", "user:ops", reason="drill")
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-tutor", "1.0.0", "active", "user:ops", approval=a)
    assert "not nexa-tutor 1.0.0" in e.value.detail


def test_old_or_future_approvals_are_refused(reg, key):
    for when in (datetime.now(timezone.utc) - timedelta(days=31), datetime.now(timezone.utc) + timedelta(hours=1)):
        with pytest.raises(registry.RegistryError) as e:
            reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops",
                          approval=_signed(reg, key, signed_at=when))
        assert "signed at" in e.value.detail


def test_four_eyes(reg, key):
    # The approver's own identity cannot submit it.
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:approver-test", approval=_signed(reg, key))
    assert "four eyes" in e.value.detail
    # The version's owner cannot approve it.
    sk, kid = approvals.trust_for_tests("Yasaru", "user:yasaru-approver")
    owned = approvals.sign(sk, approvals.statement("nexa-curriculum-tutor", "0.2.0",
                                                   reg._row("nexa-curriculum-tutor", "0.2.0")["fingerprint"], kid))
    if "yasaru" in reg.manifest("nexa-curriculum-tutor", "0.2.0").identity.owner.lower():
        with pytest.raises(registry.RegistryError) as e:
            reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops", approval=owned)
        assert "four eyes" in e.value.detail


def test_a_rejection_is_recorded_and_blocks_approval(reg, key):
    reg.record_decision("nexa-curriculum-tutor", "0.2.0", _signed(reg, key, decision="reject"), "user:ops")
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops")
    assert "reject" in e.value.detail


def test_a_revoked_key_no_longer_counts(reg, key, monkeypatch):
    reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops", approval=_signed(reg, key))
    monkeypatch.setitem(approvals._TEST_KEYS[key[1]], "revoked", True)
    with pytest.raises(registry.RegistryError) as e:
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "active", "user:ops")
    assert "revoked" in e.value.detail


def test_a_manifest_cannot_make_itself_runnable(reg):
    """A manifest file marked active with a typed approver is registered for review (a claim kept in history)."""
    from v1.tests.test_agent_registry import tutor_raw
    raw = tutor_raw()
    raw["identity"]["version"] = "9.0.0"
    lc = raw["lifecycle"]
    lc["changelog"] = [{**lc["changelog"][0], "version": "9.0.0"}] + lc["changelog"]
    raw["lifecycle"].update(state="active", approved_by="Mr. Chandana", approved_on="2026-12-01")
    out = reg.register(raw, "user:engineer")
    assert out["state"] == "review"
    ev = [e for e in reg.history("nexa-tutor") if e["action"] == "version.registered"][0]
    assert ev["detail"]["held_for_review"]["claimed_approved_by"] == "Mr. Chandana"
    assert registry.AGENTS["nexa-tutor"].version == "1.0.0"        # the new version does not run


def test_the_pre_governance_baseline_still_runs_and_is_marked(reg):
    v = next(x for x in reg.versions("nexa-tutor") if x["version"] == "1.0.0")
    assert v["state"] == "active" and v["approval"].get("baseline")


def test_typed_historical_approvals_are_shown_as_unverified(reg, key):
    """What the registry on the DGX holds from before 12 Dec: approved_by typed, no signature."""
    row = reg._row("nexa-curriculum-tutor", "0.2.0")
    raw = json.loads(row["manifest"])
    raw["lifecycle"].update(state="evaluation", approved_by="Mr. Chandana", approved_on="2026-12-01")
    with reg.store.tx() as db:
        db.execute("UPDATE agent_versions SET manifest = ?, state = 'evaluation' WHERE agent_id = ? AND version = ?",
                   (json.dumps(raw), "nexa-curriculum-tutor", "0.2.0"))
    v = next(x for x in reg.versions("nexa-curriculum-tutor") if x["version"] == "0.2.0")
    assert not v["approval"]["verified"] and "without a signed approval" in v["approval"]["reason"]
    with pytest.raises(registry.RegistryError):
        reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops")
    reg.note("nexa-curriculum-tutor", "0.2.0", "user:ops", "Reconciled: no production approval was given.")
    assert reg.history("nexa-curriculum-tutor")[0]["action"] == "version.note"


# ---------------------------------------------------------------- the approver's tool

def test_the_approver_tool_signs_what_nexa_verifies(reg, tmp_path):
    """keygen, then sign a request, all in the standalone tool (no NEXA code), verified by the registry."""
    tool = "v1/tools/nexa_approver.py"
    keyf = tmp_path / "k.json"
    out = subprocess.run([sys.executable, "-I", tool, "--key", str(keyf), "keygen", "--name", "Tool Approver"],
                         capture_output=True, text=True, check=True).stdout
    pub = json.loads(out[out.index("{"):])
    assert keyf.stat().st_mode & 0o077 == 0                       # the private key is readable by its owner only
    pk = base64.b64decode(pub["public_key"])
    approvals._TEST_KEYS[pub["key_id"]] = {**pub, "identity": "user:tool-approver", "_public": pk,
                                          "revoked": False, "test_only": True}
    assert approvals.key_id(pk) == pub["key_id"]
    fp = reg._row("nexa-curriculum-tutor", "0.2.0")["fingerprint"]
    req = tmp_path / "req.json"
    req.write_text(json.dumps(approvals.request("nexa-curriculum-tutor", "0.2.0", fp, ["M4 evidence"], "user:ops")))
    signed = tmp_path / "approval.json"
    subprocess.run([sys.executable, "-I", tool, "--key", str(keyf), "sign", str(req), "--decision", "APPROVE",
                    "--note", "Approved on the M4 evidence", "--out", str(signed)], capture_output=True, text=True,
                   check=True)
    a = json.loads(signed.read_text())
    assert reg.set_state("nexa-curriculum-tutor", "0.2.0", "approved", "user:ops", approval=a)["state"] == "approved"
    assert reg.manifest("nexa-curriculum-tutor", "0.2.0").lifecycle.approved_by == "Tool Approver"


def test_the_tool_carries_the_same_signature_code():
    src = open("v1/tools/nexa_approver.py").read()
    shared = open("v1/shared/ed25519.py").read()
    assert shared[shared.index("_p = 2 ** 255 - 19"):].strip() in src


def test_the_repository_approvers_file_is_valid_and_has_no_private_keys():
    d = json.load(open(approvals.APPROVERS_FILE))
    assert d["schema"] == "nexa.approvers/1.0"
    for a in d["approvers"]:
        assert approvals.key_id(base64.b64decode(a["public_key"])) == a["key_id"]
        assert "private_key" not in a and a["role"] == "release approver"


# ---------------------------------------------------------------- reconciliation (the DGX's records)

def test_reconciliation_notes_and_holds_typed_approvals_and_keeps_history(reg, capsys):
    from fastapi.testclient import TestClient

    from v1.agent_runtime.main import app
    from v1.tools import approval_reconcile

    def typed(agent, version, state):
        """What the DGX registry holds: approved_by typed by the operator, no signature."""
        row = reg._row(agent, version)
        raw = json.loads(row["manifest"])
        raw["lifecycle"].update(state=state, approved_by="Mr. Chandana", approved_on="2026-12-01")
        with reg.store.tx() as db:
            db.execute("UPDATE agent_versions SET manifest = ?, state = ? WHERE agent_id = ? AND version = ?",
                       (json.dumps(raw), state, agent, version))
        return raw
    original = typed("nexa-curriculum-tutor", "0.2.0", "active")
    c = TestClient(app)
    assert approval_reconcile.main(["--actor", "user:ops"], client=c) == 0          # dry run
    out = capsys.readouterr().out
    assert "nexa-curriculum-tutor 0.2.0 (active): add note, -> suspended, -> evaluation" in out
    assert "\nnexa-tutor " not in out and not out.startswith("nexa-tutor ")       # baseline untouched
    assert reg._row("nexa-curriculum-tutor", "0.2.0")["state"] == "active"
    assert approval_reconcile.main(["--actor", "user:ops", "--apply"], client=c) == 0
    assert reg._row("nexa-curriculum-tutor", "0.2.0")["state"] == "evaluation"
    notes = [e for e in reg.history("nexa-curriculum-tutor") if e["action"] == "version.note"]
    assert len(notes) == 1 and approval_reconcile.MARK in notes[0]["detail"]["note"]
    # the original record is kept, shown as unverified
    raw = json.loads(reg._row("nexa-curriculum-tutor", "0.2.0")["manifest"])
    assert raw["lifecycle"]["approved_by"] == original["lifecycle"]["approved_by"]
    # running again changes nothing
    assert approval_reconcile.main(["--actor", "user:ops", "--apply"], client=c) == 0
    assert "already reconciled" in capsys.readouterr().out
    assert len([e for e in reg.history("nexa-curriculum-tutor") if e["action"] == "version.note"]) == 1
