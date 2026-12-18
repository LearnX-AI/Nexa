# NEXA-M5-005: Edge Identity, Session Continuity & Access Control

Status: **Submitted for review.** Implemented, tested in CI, and in service at Hutjena since 18 Dec 2026: the school's Moodle signs every chat sign-in, and the chat accepts nothing else ([evidence](evidence/m5-005-identity-hutjena-20261218.md)).
Aligns with:
- **NEXA-ADR-0005** (identity and RBAC): every service checks an authenticated principal; roles map to permissions with `can()`.
- **Central IAM:** EduNeX identity is Keycloak. Each school runs its own Keycloak and Moodle, which sign users in.
Builds on:
- NEXA-M5-001, the school edge node;
- NEXA-M5-004, store-and-forward, which carries identity events and revocations to the core.

## 1. The problem this fixes

Before M5-005, the school chat (v0, the LMS widget) had **no authentication**:
- The Moodle plugin put the user's email in the chat's URL (`?email=…&name=…`).
- The chat trusted any `user_email` in a request body.
- The role came from the **email domain**: `@edunex.edu.pg` meant teacher.
- Chat history was listed for **any** email asked for.

Anyone who could reach the chat could use it as anyone, read their history, or get teacher mode by typing a staff email. That's the driver ADR-0005 recorded in the M0 baseline. Since 17 Dec, Hutjena's chat is reachable through Cloudflare, so it's no longer theoretical.

## 2. Where identity comes from, offline included

| Who decides | What | Offline? |
|---|---|---|
| The school's Keycloak and Moodle | **Who the user is,** and their LMS role | **Yes.** Both run inside the school. |
| The Moodle plugin (`local_nexa_integration`) | Signs a **school identity assertion** for the signed-in user | Yes |
| The school's NEXA node | **What the user may do,** given the assertion and whether it can reach the core | Yes, with the offline rules in section 5 |
| Core NEXA | Revocations for the school, and a record of identity decisions taken offline | Reached on reconnection |

Identity therefore never depends on the link to the core. What the core adds, revocations and oversight, arrives on reconnection.

## 3. The school identity assertion

A compact JWS (HS256), signed by the school's Moodle with a key it shares with that school's node only (`NEXA_ASSERTION_KEY`, 32 random bytes):

| Claim | Value |
|---|---|
| `iss` | `moodle:<site URL>`; the node can restrict the allowed issuers |
| `aud`, `school_id` | `nexa-school:<school>`, `<school>`; an assertion for another school is refused |
| `sub` | `moodle:<user id>`, a pseudonymous, stable subject |
| `email`, `name` | From the LMS account |
| `roles` | `student`, `teacher` (a teaching or managing role anywhere) or `school_admin` (site admin) |
| `iat`, `nbf`, `exp` | 5 minutes; the node refuses lifetimes over 10 minutes; 90 s clock skew |
| `jti` | Unique; the school chat accepts each assertion **once** |

The same code verifies it in the v1 services (`v1/identity/assertion.py`), in the school chat (`main.py`), and signs it in the plugin (`classes/assertion.php`). A test signs with the PHP code and verifies with both Python verifiers.

## 4. Session continuity: the school chat

1. The plugin opens the chat with `?assertion=…`, and no email.
2. The page exchanges it once (`POST /api/session`) for a **chat session**: an HMAC-signed token holding sub, email, name, role, school, `iat` and `exp`, for **8 hours** (`NEXA_V0_SESSION_TTL_S`). The page then removes the assertion from its address.
3. Every request carries the session (`X-NEXA-Session`). In `NEXA_IDENTITY_MODE=assertion`, the chat:
   - refuses any request without a valid session;
   - takes the user's email, name and role **from the session**, overwriting whatever the request body says;
   - refuses another user's chat list or chat history;
   - takes the role from the LMS, never from the email domain.
4. **Continuity:** a reload of the LMS page gives a fresh assertion and a fresh session, so a session never needs refreshing. When it expires, the user reloads the LMS page. The chat's own history, memory and uploads are keyed as before, and are unaffected.
5. `legacy` mode keeps the old behaviour until a school is switched, so a school's chat never breaks before its plugin is updated.

## 5. Offline rules (school node)

`v1/edge/identity.py`. A node is **online** when its last contact with the core succeeded within 10 minutes (M5-004 link state).

| Role asserted | Online | Offline |
|---|---|---|
| student | student | student |
| teacher, previously confirmed online | teacher | teacher |
| teacher, **new** (never confirmed online) | teacher, now confirmed | teacher, **provisional**: recorded, and reported to the core on reconnection |
| school_admin (or any admin-level role) | honoured, and confirmed | **withheld**: the user gets their non-admin roles (student if none). Recorded, and reported to the core. |

**Offline capabilities are an allowlist,** whatever the token says:
- student: `knowledge.query`, `model.invoke`, `agents.read`;
- teacher: the same, plus `model.list`.

The node is also read-only for content (M5-003): writes are refused with 409.

**Privileged node operations** are "pull a package now", "requeue rejected outbox records" and "revoke a user over HTTP". They need an admin role **confirmed online** and a **live link** to the core. Offline they are refused (503), and the only path is the node's own command line (`python -m v1.edge.cli identity …`): the break-glass route, run on the node itself and recorded in the identity audit.

**So privilege cannot expand silently while disconnected:**
- admin never comes from an offline assertion;
- a new teacher is allowed, as chosen on 18 Dec ("teacher yes, admin no"), but always recorded as provisional and sent to the core;
- every withheld or provisional role is written to the node's identity audit, and queued in the outbox (stream `identity`).

## 6. Token expiry

| Credential | Lifetime | When it expires |
|---|---|---|
| School identity assertion | 5 min (max 10) | Reload the LMS page |
| Chat session | 8 h | Reload the LMS page |
| Node-local operator tokens | Set when minted | Mint a new one on the node |
| The node's token for the core (`edge_node`) | 180 days | The outbox shows `core answered 401`, and nothing is lost: records wait until a new token is installed |

## 7. Revocation

A revocation names a `subject` or an `email`, `not_before`, an optional `until`, and a reason:
- a credential issued **before** `not_before` is refused, so existing sessions end at once;
- with `until`, **new** sign-ins are refused too until then (a suspension).

Blocking a user permanently is done where identity lives: the school's Moodle and Keycloak.

| Source | How | Reaches |
|---|---|---|
| School, offline or online | `edge.cli identity revoke --subject moodle:123 --reason …` (or over HTTP when online, as admin) | Applied on the node **immediately**; sent to the core through the outbox |
| Core | `edge.cli identity core-revoke --school hutjena --subject … --reason …` | Every node of that school, at its next reconnection |

The node writes the union to `identity/revocations.json`. The school chat reads it on every request, and **an unreadable file fails closed**.

## 8. Reconnection: revalidation and reconciliation

When the link comes back (the M5-004 reconnection probe succeeds):
1. **The core's revocations are pulled and merged.** Revocations only accumulate: reconnecting can add a restriction, never silently remove one.
2. **Revocations the school made are given back.** The core returns them as well, so a rebuilt node gets them back.
3. **Provisional and withheld roles are reported.** The outbox delivers the `identity` events, exactly once and in order (M5-004).
4. **Roles are revalidated.** A provisional role becomes confirmed only when the user next arrives with an assertion **while online**; until then it stays listed as provisional. Withheld admin roles are honoured again from the next online assertion.

## 9. Data minimisation

- Identity events sent to the core carry the pseudonymous subject (`moodle:<id>`), the roles and the reason. They never carry email, name or chat content.
- Revocations may carry an email, because a revocation by email must reach every node.
- The core's inbox drops any other field (M5-004).

## 10. Configuration

| Where | Setting | Meaning |
|---|---|---|
| Moodle plugin | `assertion_key`, `school_id` | With both set, the chat gets a signed assertion instead of an email |
| School chat (v0) | `NEXA_IDENTITY_MODE=assertion`, `NEXA_ASSERTION_KEY`, `NEXA_SCHOOL_ID`, optional `NEXA_ASSERTION_ISSUERS`, `NEXA_V0_SESSION_TTL_S`, `NEXA_REVOCATIONS_FILE` | Enforce signed identity |
| School node (v1) | `NEXA_ASSERTION_KEY`, optional `NEXA_ASSERTION_ISSUERS` | v1 services accept the LMS's assertions as user credentials |

The key is generated on the node, set in the plugin with Moodle's command line (`admin/cli/cfg.php`), and never displayed.

## 11. Acceptance tests

| Criterion | Tests (`v1/tests/test_edge_m5_005.py`) | Result |
|---|---|---|
| Users retain only approved offline capabilities | `test_offline_users_keep_only_the_approved_capabilities`: no admin role or privileged permission offline, whatever was asserted; privileged operations refused offline (503) and without an online-confirmed admin (403). `test_school_node_accepts_lms_users_and_applies_offline_rules`: over HTTP, a teacher works offline, an admin's sync and revoke are refused offline and allowed once online, and the node stays read-only. | **Passes** |
| Privilege cannot silently expand during disconnection | `test_privilege_cannot_expand_silently_while_offline`: admin withheld, new teacher provisional, each recorded once and queued for the core; confirmed when back online | **Passes** |
| Reconnect reconciles identity state safely | `test_revocation_offline_and_reconnect_reconciliation`: an offline revocation ends sessions at once and is sent to the core; core suspensions merge at reconnect; reconnecting never removes a revocation. `test_a_rebuilt_node_gets_its_schools_revocations_back` | **Passes** |
| Impersonation closed (ADR-0005 driver) | `test_the_school_chat_trusts_the_signed_identity_not_the_email`: no session means 401; a forged body email is overwritten; another user's chats return 403; role from the LMS, not the email domain; single-use assertion; wrong school and tampered sessions refused; a revoked user is refused at once; an unreadable revocation list fails closed | **Passes** |
| Interoperability | `test_the_moodle_plugin_signs_what_the_node_accepts` (PHP signer → both Python verifiers), `test_v0_and_v1_agree_on_assertions` | **Passes** |
| On the reference edge profile | Hutjena: key set in Moodle and on the node; chat in `assertion` mode; a teacher signs in through the LMS and is answered in Teacher mode; a request naming a user's email without a session, and that user's chat list, are both refused | **Passes** (18 Dec) |
