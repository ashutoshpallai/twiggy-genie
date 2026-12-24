# Genie conversation, preference memory and external MCP verification

## 1. Install
Stop Uvicorn. Extract the update ZIP over the previous project root. These are
complete replacement files plus new modules and test scripts. Keep your real
.env, database, dataset, virtual environment and .github/workflows/ci.yml.
The example env file contains only placeholders. README and ARCHITECTURE are
updated; merge any personal additions you made. No migration or packages needed.
Restart Uvicorn and use Ctrl+F5 in the browser.

## 2. Verify deterministic behaviour
Use a new demo session with city Hyderabad, nonveg, no allergens, budget 5000.
Try these separately:
- Show all chicken dishes -> catalogue, no cart change.
- 300 ke andar -> read-only narrower catalogue.
- 30 minute mein -> preserves prior price and dish filters.
- New chat, then mujhe do chicken biryani aur ek masala dosa chahiye -> combined preview.
- Make chicken biryani three -> change named item only.
- Make it two -> ask which item if cart has two dishes.
- Preview -> exact cart preview.
- Order mat karna -> decline confirmation; cart unchanged.
- Preview again, then haan order kar do -> place simulated order.
- Wait for DELIVERED (about 60 seconds in simulator).
- My usual -> current safe menu options based on that user's delivered orders.
- Repeat last order -> prior quantities available only if all current rules pass.
- New user: my usual -> no history.
- Change profile to vegetarian and ask repeat last order -> no unsafe chicken.
- On fresh vegetarians, order chicken biryani -> no unsafe cart additions.
User must select memory options and confirm separately. The new language layer
supports a tested set of Roman-script Hindi/English phrases; not full Hindi.
Unknown allergens or unverifiable ingredient exclusions are refused.

## 3. Real external MCP test
Start the server in terminal 1:
    python -m uvicorn app.main:app --reload
In terminal 2:
    python -m scripts.check_mcp_http

A fresh test profile is created. The script uses an actual HTTP MCP client,
lists all eight tools, searches, gets a menu, adds/views, previews, rejects
invalid and foreign confirmation IDs, places a simulated order only as part of
the test, tracks, rejects replay and cancels the order. No token printed.
It is not equivalent to the separate interactive Inspector demonstration.

## 4. MCP Inspector manual demonstration
Official docs: https://modelcontextprotocol.io/docs/tools/inspector
Check node --version; follow the official Inspector-supported Node versions if
npx fails. Keep the application server running. In PowerShell:
    $body = @{diet="veg"; allergens=@("peanut"); city="Hyderabad"; budget=500} | ConvertTo-Json
    $response = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/eval/token" -Method POST -ContentType "application/json" -Body $body
    $token = $response.token
    $token | Set-Clipboard
    npx -y @modelcontextprotocol/inspector

Open the Inspector's printed browser URL. Add a server or choose the connection
panel: Streamable HTTP, URL http://127.0.0.1:8000/mcp, Header Authorization with
value Bearer <your test token>. In older releases use Authentication/Custom
Headers; in newer releases use Server Settings > Headers. Use legacy protocol
era if the choice appears. Connect; select Tools and list them.

Tool arguments:
1. search_restaurants: {"max_price":300,"limit":20}
2. get_menu: {"restaurant_id":"<actual restaurant_id from search>"}
3. add_to_cart: {"dish_id":"<actual safe dish_id from menu>","quantity":1}
4. view_cart: {}
5. place_order: {"confirmation_id":"fake"} -> expected blocked.
6. preview_order: {} -> read total and actual confirmation ID, privately.
7. After you explicitly approve the simulated order, place_order:
   {"confirmation_id":"<actual ID from preview>"}
8. track_order: {"order_id":"<actual order_id>"}
9. cancel_order: {"order_id":"<actual order_id>"} before PREPARING (within
   approximately 30 seconds of placement).
Never paste credentials or test tokens into GitHub, screenshots or chat.
The Inspector may save headers in its local catalog; remove the test server
or its Authorization header after testing. Do not disable Inspector security.

## 5. Gemini provider
In your private .env use your rotated Google key and a model available to your
Google AI Studio account that supports function calling:
    LLM_API_KEY=<private rotated key>
    LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
    LLM_MODEL=<actual supported Gemini model ID>
Keep DATABASE_URL unchanged. Do not copy these placeholder values over your
working key or model. Official compatibility docs:
https://ai.google.dev/gemini-api/docs/openai
Restart the backend, then run:
    python -m scripts.check_llm
This deliberately uses an unfamiliar request and checks a successful model
call through Genie with no premature cart additions. Most structured requests
use the deterministic planner, so a zero-call deterministic benchmark is honest.
If it reports a provider error, verify endpoint, key, model access and quota.
No actual key or external provider was used in the offline verification.

## 6. Regression tests and evals
Run from the project root:
    python -m pytest -q
    python -m scripts.check_catalogue
    python -m scripts.check_batch
    python -m scripts.check_agent
    python -m scripts.eval --offline
All local scripts use temporary SQLite with provider disabled. Eval output is
UTF-8 on Windows and saves eval_results.json. Current baseline: 37/40, 92.5%,
0 measured constraint violations, 3.25 average tool calls, 130.1 ms average
local latency, no LLM calls. Cases 5, 15, 29 remain unsuccessful: the expected
food is not in the open catalogue in the relevant cities and case 5 also has a
400 INR cap conflicting with the high-value test. Do not inflate success by
inventing dishes or silently raising budgets. The true above-2000 double
confirmation is covered separately. After deployment run:
    python -m scripts.eval --base-url https://YOUR-REAL-HOST

## 7. Commit
Review diffs, preserve the working SHA-256 compatible checkout workflow, verify
.env is ignored, then stage explicit files:
    git add app/agent.py app/conversation.py app/memory.py app/db.py
    git add scripts/eval.py scripts/check_agent.py scripts/check_mcp_http.py scripts/check_llm.py
    git add README.md ARCHITECTURE.md CONVERSATION_GUIDE.md .env.example eval_results.json
    git diff --cached --stat
    git diff --cached --name-only
    git commit -m "Enhance multi-turn food ordering and preference memory"
    git push origin main

If the CI workflow is green, optionally extend it with these regression scripts
using separate run steps; do not downgrade checkout v6.0.3. Never include
private .env, .neon, neon.ts, local database, private test tokens or virtualenv.
