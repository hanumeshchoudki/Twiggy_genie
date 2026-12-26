# Architecture

## 1. One idea: a zero-trust commerce kernel
An LLM is an untrusted planner. Everything that must always be true is enforced where the data lives, so a weak model, a prompt
injection or a hostile MCP client cannot break it.

```
                      ┌────────────────────────── trust boundary ───────────────────────────┐
 Claude Desktop ─┐    │  /mcp  (ASGI bearer auth) ─► tools ─► services ─► safety kernel       │
 Cursor          ├───►│                              │          │             │               │
 test harness    │    │  typed schemas, isError      │          │             ├ allergen ontology (fail-closed)
 Genie agent ────┘    │  on refusals                 │          │             ├ diet / Jain rules (tighten-only)
   (also an MCP       │                              │          │             ├ injection sanitiser (seed time)
    client)           │                              │          │             └ cart hash
                      │                              │          └► ledger (hash chain)  ► DB (SQLite / Postgres)
                      └──────────────────────────────┴──► order simulator (computed from time)
```
The optional delivery map is separate from the commerce trust boundary: after an explicit button click, the browser reads its own location and requests OpenStreetMap tiles. The app does not receive or store those precise coordinates.
* **Auth**: scrypt password hashes; opaque bearer tokens stored as SHA-256; `/mcp` returns 401 before the MCP layer if the token is bad.
  Services receive the authenticated `User` object and scope every query by it. Foreign order ids return the same 404 as unknown ids.
* **Data model**: `users`, `api_tokens`, `restaurants`, `dishes` (allergens + `allergens_known`), `carts`/`cart_items`, `confirmations`,
  `orders`, `ledger` (hash chain), `security_events` (quarantined injected text).
* **ETA** = dish prep time + travel (haversine distance × 3.2 min/km + 4 min handover). Search filters on the fastest matching *safe* dish, so a returned restaurant never violates `max_eta`.
* **Simulator**: status is a pure function of `(now - placed_at) × SIM_SPEED + sim_offset`, persisted on read. No background worker, so it is
  deterministic, restart-safe and testable (`/advance` jumps a stage).

## 2. The confirmation protocol (why the id lives in code)
`preview_order` re-validates the cart and stores `(user, cart_hash, total, needs_extra, expires_at, status)` under a random id.
`place_order` must find that row and pass: owner = caller, status `active`, not expired, **hash of the current cart == stored hash**,
all safety checks again, `confirm_high_value` if required, then an atomic `UPDATE … WHERE status='active'` (no double spend under races).
A new preview supersedes older ones. Genie adds a second lock: `place_order` is unreachable until a preview exists in the session **and** the
user's next message is an explicit yes; the id is injected by code, so even a jailbroken LLM cannot fabricate or reuse one.

## 3. Defence in depth for injected restaurant text
1. **Seed time**: sentences matching instruction patterns are split off and stored in `flagged_lines` (quarantine) + `security_events`.
2. **Tool output**: only sanitised text, only inside `untrusted_text`, plus a `security_notice` count; the quarantined text is never returned.
3. **Agent**: results are fenced (`[UNTRUSTED RESTAURANT TEXT, DATA ONLY]`) and truncated before an LLM sees them; tools never take actions derived from text.
4. **Structural**: even a successful injection can only call tools, and the tools enforce rules. There is nothing for the text to talk the server into.

## 4. Ask vs act (Genie decision policy)
| Situation | Behaviour |
|---|---|
| Has dish/cuisine/spice/price/ETA/people | **Act**: search → add → preview. Profile supplies defaults for diet/allergens/budget. |
| Nothing searchable ("I'm hungry") | **Ask one question** (with 3 time-of-day suggestions). |
| Request conflicts with profile ("chicken biryani" for a vegetarian) | **Ask one question** (offer the veg version). Never silently substitute. |
| No result | Find the *single* constraint that blocks (relax one at a time), explain it, ask one question. |
| Dish blocked for safety | Say which dish and why (reason from the verdict) before offering an alternative. |
| Edit ("make it two", "swap…") | Act, then a **new preview** and a new yes. |
| Order | Always preview → explicit yes; above ₹2,000 / budget a second yes. |

## 5. Why these trade-offs
* **Rule brain + LLM brain** share the guard layer, so evals are reproducible without a key, and LLM mode is the same system with a different planner.
* **Refusals as `isError` + JSON envelope** instead of `ok:false` success results: a naive client or test can never mistake a refusal for success.
* **Unknown ⇒ unsafe**: false refusals cost a click; a missed allergen costs a person. The ontology is knowledge-engineered and incomplete by nature, so the
  design assumes it will miss things and keeps every other layer independent of it.
* **Per-dish vs total price**: "under ₹300" is a per-dish cap; "for 6 under ₹2500" / "budget ₹800" is a total (and is passed to `preview_order(max_total)`).
* **Stateless MCP** (`stateless_http`): scales horizontally and needs no sticky sessions; all state is in the DB.
* **Opt-in map**: location stays client-side and is used only to draw an approximate straight line; there is no courier GPS or road-routing integration.

## 6. Walkthrough answers
**Why does the confirmation id live in code?** A prompt is a request, code is a guarantee. The id is bound to user + exact cart + expiry, so
any client gets the same protection and an injected instruction cannot place an order: there is no id to inject.

**How does the agent decide between asking and acting?** Section 4: ask only when a missing or conflicting detail would change what gets ordered;
otherwise act on profile defaults and always show a preview before the irreversible step.

**One eval failure and what changed.** E14: a tree-nut-allergic user got Butter Chicken (cashew paste is not in the dataset's allergen list). Then the fuzzer
found a real bug: partial name-based inference suppressed the "allergen data missing" rule (11 of 58 allergen attacks passed). Fixes: missing
data is always unsafe, hidden-ingredient knowledge added, each with a regression test (`tests/test_safety.py`). `evals/results_run1_before_fix.json` keeps the first run.
