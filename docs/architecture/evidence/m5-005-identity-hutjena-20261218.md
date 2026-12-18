# NEXA-M5-005 evidence: signed school identity at Hutjena, 18 Dec 2026

**Setup:**
- **Node** (Hutjena NEXA, 10.10.50.11): node and chat code from `main` (1447c91).
- **Key:** a 32-byte school identity key, generated on the node, stored in `/etc/nexa-edge/edge.env` and `/etc/nexa-v0/v0.env`, and set in Moodle with `admin/cli/cfg.php`. It was never displayed, and the temporary copies were deleted.
- **LMS** (Hutjena Moodle, plugin 1.2): the launcher patched to sign the assertion (`classes/assertion.php` from `main`, and the launcher lines replaced). If signing fails, it falls back to the old launch, so the LMS page never breaks. The original is kept as `helper.php.bak-20261218`.
- **Chat:** switched from `legacy` to `NEXA_IDENTITY_MODE=assertion` after the LMS was confirmed to be signing.
- **Revocation list:** `/var/lib/nexa-edge/identity/revocations.json`, confirmed readable by the chat's service user.

| Check | Result |
|---|---|
| The LMS signs the sign-in (legacy mode, 06:54 UTC) | `[identity] session for moodle:26 as teacher (lms roles ['teacher'])`; `POST /api/session` 200, from the LMS through Cloudflare |
| Chat switched to `assertion` mode | Restarted, healthy |
| A message as `13334897@edunex.edu.pg`, with no session | **Refused:** "Please open NEXA from your school's LMS to sign in." |
| That user's chat list, with no session | **Refused**, same reason |
| The real user through the LMS widget (Ctrl+Shift+R, "What is photosynthesis?") | **Answered in Teacher mode**, as before |

**Result:** the impersonation path recorded in the M0 baseline (ADR-0005) is closed at Hutjena. Anyone who could reach the chat used to be able to act as any email. Now only a user the school's Moodle has signed in, through the school's own Keycloak, gets a session. The role comes from Moodle, not from the email address. Users notice no change.

**Undo, if ever needed:** set `NEXA_IDENTITY_MODE=legacy` in `/etc/nexa-v0/v0.env` and restart `nexa`.

**Not yet switched:** Pomnsoe, Sogeri and the core LMS still use the old email launch. Each needs the same steps: a key, the plugin patch, and the switch.
