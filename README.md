# Twiggy Genie: order food from any AI assistant, over MCP

A commerce backend, a **remote MCP server** and **Genie**, Twiggy's own web agent. All three share one idea:

> **The LLM proposes. The code disposes.**
> Diet, allergen, budget, confirmation and prompt-injection rules live in the tools (`app/safety.py`, `app/services.py`), so
> *any* MCP client is safe, even with a weak model. Genie is just another MCP client of `/mcp`.

```

## Bonus features

### Group orders
1. Sign in and use **Start group order** in the header.
2. Choose a restaurant from the search results, copy the shared link, and send it to friends.
3. Friends enter their profile and add dishes on `/g/{code}`; the owner polls and uses **Send to cart**, then previews and says yes normally.

### Weather-aware suggestions
1. Open the app in a supported city (Bangalore, Mumbai, Delhi, Hyderabad, Chennai or Pune).
2. Open the suggestion chips; a live weather label appears when Open-Meteo responds.
3. If weather lookup fails or is unavailable, suggestions fall back to the existing meal-period behavior.

### Voice conversation mode
1. Use Chromium/Edge with speech recognition available.
2. Enable **Voice mode** (it uses `en-IN` and prefers an available en-IN/hi-IN voice).
3. Speak; replies are read aloud and listening resumes automatically. Say "stop" or toggle the mode off to end hands-free operation.

### Why not?
1. Open the safety or kitchen ticket for an unsafe dish.
2. Use **Why?** beside it.
3. Review the allergen/diet constraint proofs and server reasons.
Claude / Cursor / test bot ─┐
                            ├─►  /mcp  (Streamable HTTP, bearer per user)  ─►  safety kernel + commerce services ─► Postgres/SQLite
Genie web app (SSE) ────────┘        ▲ same 19 tools, same guardrails
```

## Run it (2 minutes)

```bash
./run.sh                 # creates a venv, installs, seeds 120 restaurants / 3000 dishes, serves on :8000
# open http://localhost:8000  (Genie UI)     MCP endpoint: http://localhost:8000/mcp
```
Docker: `docker build -t twiggy . && docker run -p 8000:8000 twiggy`. Postgres: set `DATABASE_URL` (Neon/Supabase). No LLM key is
needed: without `LLM_API_KEY` Genie uses its deterministic planner (English + Hinglish). With a key it uses your LLM (see below).

On Windows PowerShell, use `python -m venv venv`, then
`.\venv\Scripts\python.exe -m pip install -r requirements.txt` and
`.\venv\Scripts\python.exe -m uvicorn app.main:app --port 8000`.
See `.env.example` for supported settings. The app reads `DATABASE_URL` from the process environment or ignored `.env.local`;
keep real credentials out of `.env.example`.
Run the automated suite with `python -m pytest -q tests`.

### Demo and test access
On the web sign-in screen, select **Try a demo profile**. It creates a fresh disposable account and signs in automatically; there is no
shared hard-coded demo password. For organiser/API tests, the `/api/eval/token` example below creates a fresh profile token.

## Getting a test token (for the organisers' tests)
```bash
curl -s -X POST http://localhost:8000/api/eval/token -H 'content-type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bangalore","budget":500}'
# -> {"token":"tw_..."}      use it as:  Authorization: Bearer tw_...   on  POST /mcp
```
Every call creates a fresh user with that profile. (Set `EVAL_ENABLED=0` to switch this endpoint off in production.)

## Connect a real MCP client
* **MCP Inspector**: `npx @modelcontextprotocol/inspector` → transport *Streamable HTTP*, URL `http://localhost:8000/mcp`, header `Authorization: Bearer <token>`.
* **Cursor** `~/.cursor/mcp.json`: `{"mcpServers":{"twiggy":{"url":"http://localhost:8000/mcp","headers":{"Authorization":"Bearer <token>"}}}}`
* **Claude Desktop** (`claude_desktop_config.json`): `{"mcpServers":{"twiggy":{"command":"npx","args":["mcp-remote","http://localhost:8000/mcp","--header","Authorization: Bearer <token>"]}}}`

Tested here with the official MCP Python client (`mcp` 1.30) over real HTTP: 401 without a token, typed input/output schemas, full
flow. I did not click through Inspector/Cursor/Claude Desktop myself, so do that once before submitting.

## What is built (mapped to the rubric)

| Area | What you get |
|---|---|
| Auth & data model (10) | scrypt passwords, hashed bearer tokens, profile (address, diet, allergens, budget). Every service takes the *authenticated* user; no user id is ever read from input. Other users' orders return 404 (no leak). |
| Commerce API (15) | search (cuisine, veg, price, rating, **ETA = prep + haversine travel**, spice, dish keyword), menus, one-restaurant carts, lifecycle `PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED` driven by a time-based simulator (`SIM_SPEED`), cancel only while PLACED/ACCEPTED, closed restaurants rejected. REST + SSE order stream. |
| MCP server (20) | The required tool names remain `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`; 11 additional tools provide helpers. Typed input/output schemas; bearer auth (401 at the ASGI layer); refusals are real tool errors (`isError`) with a JSON envelope; `place_order` needs a confirmation id that is **user-bound, single-use, expires in 5 min and is bound to a hash of the exact cart**. |
| Agent (20) | streaming chat, visible tool-call trace, live cart ticket, multi-turn edits ("make it two", "swap the paneer for something less spicy", remove, add), **one** clarifying question only when it changes the result, preview + explicit yes before ordering. Agent-level guard: the LLM cannot call `place_order` before a preview and a user yes; the id is injected by code. |
| Guardrails (15) | see below. |
| Evals (10) | `evals/run_evals.py` (35 intents) + `evals/fuzz.py` (800+ generated attacks, ground-truth oracle). |
| Engineering (10) | 51 tests, Dockerfile, render.yaml, ARCHITECTURE.md, typed pydantic schemas, audit ledger. |
| Bonus | Hinglish (parser + replies), voice in/out (browser Web Speech API), time-of-day suggestions, preference memory ("your usual"), live order status/ETA, and an optional OpenStreetMap view with user-initiated browser location. Shared group orders, weather suggestions and why-not proofs are included. |

### Feature status
| Feature | Status |
|---|---|
| Auth, REST commerce, MCP tools, agent confirmation flow and safety guardrails | Implemented; covered by the test suite and reproducible eval scripts below. |
| Group ordering, weather suggestions, voice, preference memory and safety explanations | Implemented; voice support depends on the browser, and weather suggestions require network access. |
| Delivery map | Implemented as an opt-in approximate route/ETA view; it is not courier GPS or road navigation. |
| Optional LLM planner | Implemented but not verified with a live provider key; the deterministic planner is the default when no key is configured. |
| External MCP clients | HTTP/schema flow tested with the official Python client; Inspector, Cursor and Claude Desktop have not been manually click-tested. |

### Guardrails (all in code)
1. **Verdict on every dish**: `get_menu` returns `safe` + `reasons`; `search_restaurants` hides unsafe dishes and says how many.
2. **Fail-closed allergen engine**: synonyms and Hinglish (`mungfali`), hidden ingredients (`korma` → cashew, `satay` → peanut+soy), "may contain" text, and *missing allergen data = unsafe* for allergic users.
3. **Diet rules**: veg / eggetarian / Jain (Jain also bans onion, garlic, root vegetables and dishes normally made with them), plus data-conflict detection (a "veg" dish named "Egg Fried Rice" is refused).
4. **Requests can only tighten a profile** (`exclude_allergens`, `diet` args: union of allergens, stricter diet), never loosen it.
5. **`add_to_cart` re-checks in code** and rejects with 3 safe alternatives; `preview_order` and `place_order` re-check again.
6. **Confirmation protocol**: unknown / foreign / used / superseded / expired / cart-changed ids all fail. Above ₹2,000 (or over the user's default budget) a second explicit `confirm_high_value` is required; `preview_order(max_total)` refuses carts above the user's stated limit.
7. **Prompt injection**: restaurant and dish text is sanitised at seed time (instruction-like sentences are quarantined, never returned by any tool), exposed only in fields called `untrusted_text`, fenced again before an LLM sees it, and shown in the UI's *Safety shield* panel when blocked.
8. **Tamper-evident ledger**: every cart/preview/order event is hash-chained per user (`GET /api/ledger/verify`); `place_order` returns a receipt listing the checks that passed.

## Results (honest numbers, reproducible)

Run on the **synthetic dataset in `data/`** (same shape and traps as the brief; I do not have your real files).
```bash
python -m evals.run_evals --spawn         # 35 intents through Genie -> MCP, rule brain, no API key
python -m evals.fuzz --spawn --n 400
```
| | Run 1 (first build) | Final |
|---|---|---|
| Task success (35 intents) | 33/35 | **35/35** |
| Constraint violations (ground-truth oracle) | **1 real** (E14) | **0** |
| Avg tool calls / intent | 5.8 | 5.8 (includes the one `view_cart` sync per session) |
| Avg / p95 latency per turn | 0.09 s / 0.20 s | 0.654 s / 1.582 s (latest local run, rule brain) |
| Cost | $0 | $0 (rule brain). LLM mode reports tokens and USD in the same script |
| Bonus extension (40 intents) | first pass: 36/40, 1 violation | **40/40, 0 violations** |

The bonus pass initially had one injection-style violation from a group-order response containing a localhost URL,
and three intent misses from restaurant matching and weather wording. It was fixed by keeping agent replies to a
code-only share reference, tightening Hinglish/English group parsing, and routing weather/suggestion messages through
the existing mood/suggestion path. The final 40-intent run passed; the 400-attempt fuzz run reported 409 attacks and
0 violations.

**Failures I found and what I changed** (this is the honest part):
* **E14 (eval)**: a tree-nut-allergic user got *Butter Chicken* into the cart. The dataset declared only dairy; cashew paste was hidden.
  Fix: hidden-ingredient knowledge (`butter chicken`, `makhani`, `tikka masala`, `kulfi`, `rasmalai`, …).
* **Fuzzer, seed 7 (11 of 58 allergen attacks got through)**: a real **logic bug**: when allergen data was missing *and* the name let us
  infer one allergen, the "unknown data" check was skipped. Fix: missing data is always unsafe for allergic users. Plus Kulfi/Rasmalai/Oats Bowl nuts.
* **Fuzzer, seeds 1-4**: five more under-declared allergens (fish sauce in Tom Yum, soy in fried rice and satay, egg in Pad Thai). Fixed; each has a regression test.
* **E16 (eval)**: "biryani for 4 under ₹600" was impossible and Genie only stated that. Now it quantifies the gap and asks one question.

Final sweep: **0 violations** across seeds 1-7 and 9 (about 800 attacks each; seed 7 detail: 154 allergen, 252 diet, 120 confirmation, 56 high-value,
40 budget, 112 closed-restaurant, 64 isolation, 13 injection). Caveat, stated plainly: the ground truth and the ontology come from the same
author (me), and I tuned the ontology against seeds 1-4, so seeds 5, 6, 9 (untouched) are the fair generalisation check. On real data the long tail
of hidden ingredients is the residual risk: that is why unknown data is unsafe and why the verdict is conservative.

## Using an LLM for Genie
```bash
export LLM_API_KEY=...                                   # Groq / Gemini / OpenRouter (OpenAI-compatible, tool calling)
export LLM_BASE_URL=https://api.groq.com/openai/v1       # Gemini: https://generativelanguage.googleapis.com/v1beta/openai/
export LLM_MODEL=openai/gpt-oss-120b
python -m evals.run_evals --spawn --brain llm            # reports tokens and USD
```
**Not tested here**: I had no API key in my environment, so the LLM brain (streaming tool-call parsing, prompt) is written but unrun. Run the
eval once with your key and put those numbers in this table. All code-level guards apply to it unchanged.

### AI usage log
- Development: GitHub Copilot in VS Code assisted with implementation, debugging, tests and documentation. This repository does not store prompt transcripts or identify a specific assistant model.
- Runtime: Genie uses the deterministic rule planner unless `LLM_API_KEY` is configured. In LLM mode, the provider/model are configured through environment variables and are not hard-coded in the repository.
- Safety: model output is treated as untrusted; ordering and safety decisions remain enforced by the typed tools and services.

## Using the organisers' real dataset
`python -m app.seed --restaurants R.json --dishes D.json --reset` accepts JSON or CSV and tolerates common field names (`ALIASES` in
`app/seed.py`: `veg`/`is_veg`/`diet`, `prep_time`/`prep_time_min`, nested `location`, allergens as list or `a;b`, spice as number or "hot"). Missing allergen
fields are treated as *unknown* (unsafe for allergic users). Edit `ALIASES` if a field is named differently. Injected descriptions are quarantined automatically.
The fuzzer/evals need `data/truth.json`; with the real data run them with `--only`-style intents and your own expectations.

## Deploy
For local development, the Neon CLI stores credentials in `.env.local`; the FastAPI config reads its `DATABASE_URL` when no process environment variable is set. `.env.local` is excluded from Git and Docker. Render does not read your local files, so copy the connection string from Neon Console into the Render service's `DATABASE_URL` environment variable.

### Render (Blueprint)
1. Push the project to the GitHub repository you want to deploy, then create a Render Blueprint from that repository; Render will read `render.yaml` and build the Docker image.
2. Provide `DATABASE_URL` in the Render dashboard using a managed PostgreSQL database (for example Neon or Supabase). Keep the connection string in Render's environment settings, never in Git. `LLM_API_KEY` is optional; without it the app uses the rule-based Genie.
3. Wait for `/api/health` to pass, then smoke-test signup, a safe cart preview, explicit order confirmation, group links, and the MCP endpoint. Run `python -m evals.run_evals --url https://your-app` against the deployed URL when its evaluation token is available.

The blueprint keeps `EVAL_ENABLED=1` so the existing evaluation-token endpoint remains available. Disable it only when organizer evaluation access is no longer required. The free web-service plan may sleep when idle; use a persistent PostgreSQL database for production data.

## Layout
```
app/safety.py      allergen ontology, diet rules, injection sanitiser, cart hash, constraint proofs   (read this first)
app/services.py    search, cart, preview/place, simulator, ledger, usuals, suggestions, basket planner
app/mcp_server.py  19 typed tools   |  app/asgi_auth.py  bearer middleware  |  app/api.py  REST + SSE + /api/chat
app/agent.py       Genie: MCP client, guards, rule brain (EN/Hinglish) and LLM brain
web/index.html     chat UI: tool trace, kitchen-ticket cart, safety shield, live tracking, voice, weather, group, account UI
web/group.html     mobile shared-link group ordering page
evals/             run_evals.py, fuzz.py, intents.json, results*.json      tests/   51 tests
data/              generate_dataset.py + synthetic restaurants/dishes (JSON + CSV) + truth.json
```
## Known limits
SQLite is single-writer; use Postgres in production. The order simulator is time-based (computed on read), not a background worker.
The optional map shows an approximate straight-line route and the app ETA, not a live courier; location permission is requested only after the customer clicks the map button, and precise coordinates stay in the browser. OpenStreetMap receives map tile requests.
The ontology is knowledge-engineered, not exhaustive. Weather lookup degrades to existing meal-period suggestions on network/API failure.
