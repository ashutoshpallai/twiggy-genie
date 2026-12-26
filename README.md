# Twiggy Genie

A food-ordering prototype that exposes a commerce catalogue and transactional cart/order functions as a remote, authenticated MCP server. Genie is a web-based food assistant that calls those same tools. All deliveries and orders are simulated; there are no payments.

**Live app:** https://twiggy-genie-pcli.onrender.com/ · **MCP:** https://twiggy-genie-pcli.onrender.com/mcp · **Health:** https://twiggy-genie-pcli.onrender.com/health

## Quick start (Windows or Linux)

Python 3.12 is recommended. The dataset supplied with the challenge is already included under `data/twiggy_genie_v1/`; IDs have not been modified.

```bash
python -m venv .venv
# PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
# PowerShell: Copy-Item .env.example .env
# Linux/macOS: cp .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 for the app, http://127.0.0.1:8000/docs for the REST API, and http://127.0.0.1:8000/health for the health check. SQLite is seeded automatically on startup. No separate frontend build or npm install is required.

### Test login / demo

Choose **Try demo**, select city and dietary preferences, and start a fresh isolated session. No shared demo password is needed. To test real credentials, choose Sign up and use a fresh email, e.g. `reviewer@example.com`, and a password such as `ReviewDemo123!` on a fresh local DB. Then sign out and log in using those credentials. That example account is not pre-created or a credential for a live service.

For automated tests and external MCP clients, the required token route creates a separate user each time:

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Response: `{"token":"<random bearer token>"}`. Keep the actual token private; the token expires after seven days. Send it as `Authorization: Bearer <your-token>` on protected REST and MCP requests. The token cannot read another user's carts or orders. Profile diet accepts veg, jain, eggetarian and nonveg. Allergen labels are dairy, gluten, soy, peanut, tree_nut, egg, shellfish.

## MCP client setup

Remote endpoint: `https://twiggy-genie-pcli.onrender.com/mcp` (or local `http://127.0.0.1:8000/mcp`). Uses the official MCP Python SDK 1.29.0 and stateless **Streamable HTTP**. It is not a generic JSON REST endpoint.

1. Obtain the evaluation token using `POST /api/eval/token`.
2. Run `npx -y @modelcontextprotocol/inspector`.
3. Choose Streamable HTTP, enter the MCP URL and set the bearer authorization header in Server Settings (or Authentication/Custom Headers in older Inspector versions), then connect and list tools. Never commit the token to a public repo. Use the legacy protocol era if the Inspector offers that choice.
4. Call search_restaurants with `{"max_price":300,"max_eta_minutes":30,"min_spice":3}`.
5. Copy a returned safe dish_id. Call add_to_cart, view_cart, then preview_order.
6. Deliberately call place_order using a fake ID: it must fail. After reviewing the legitimate preview and explicitly confirming, call place_order with the legitimate confirmation_id.
7. Track and cancel your own order. Cancelling is allowed only before PREPARING.
8. For a separate client token, repeat init and verify it cannot see the first user's order.

For a real HTTP smoke test, run the app in one terminal and run `python -m scripts.check_mcp_http` in another. It uses the official MCP client, verifies all eight tools and user isolation, and creates/cancels only a simulated order belonging to a fresh test user. Use `--base-url` for a deployed instance. See [official Inspector documentation](https://modelcontextprotocol.io/docs/tools/inspector).

Generic Cursor-style remote configuration (the exact client UI may vary):
```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-pcli.onrender.com/mcp",
      "headers": { "Authorization": "Bearer REPLACE_WITH_YOUR_TOKEN" }
    }
  }
}
```

### Exact required tool names

| Tool | Main input | Output |
|---|---|---|
| search_restaurants | query, cuisine, city, diet, veg_only, max_price, min_rating, max_eta_minutes, min_spice, max_spice, exclude_allergens, limit, sort_by, max_dishes_per_restaurant | matching restaurants with safe dishes and ETA |
| get_menu | restaurant_id, optional filters | explicitly typed menu |
| add_to_cart | dish_id, quantity, operation (add/set/remove), optional remove_dish_id, max_total, diet, exclude_allergens, max_eta_minutes; or items[{dish_id, quantity}], expected_revision | user cart |
| view_cart | none | user cart and total |
| preview_order | optional tighter constraints | validated snapshot, confirmation_id, 300-second expiry |
| place_order | confirmation_id, acknowledge_high_total (above ₹2,000) | newly placed order |
| track_order | optional order_id | status and timeline |
| cancel_order | optional order_id | cancelled order or safe error |

All eight have generated JSON input and output schemas. search_restaurants searches only the user's city, open restaurants, eligible dishes and default budget; get_menu also filters for diet/allergens. Adding to cart is atomic; multiple restaurants are allowed and the ETA is the maximum of their dish ETAs.

## Genie agent

Genie uses the official MCP client pointed at the same authenticated /mcp route (in-process ASGI HTTP transport by default, optional network URL through MCP_REMOTE_URL). The agent recognizes common structured intent: dish/cuisine, quantity, diet, allergens, price and delivery deadline. It calls search, menu, cart and preview tools, streams tool activity, and saves pending confirmation state in the DB. New turns support named quantity changes, swaps, preview, tracking and cancellation. The catalogue exposes all eligible listings in the user's city across pages, and batch addition is atomic. Browse requests and filter refinements are read-only, even with an empty cart. Examples: `show all chicken dishes`, `under 300`, `add options 1 x 2, 3`, `make chicken biryani three`, `swap paneer for something less spicy`. Ambiguous requests ask one question. An explicit confirmation must be a standalone confirmation message; above ₹2,000, two separate affirmative messages are required. Direct MCP callers must obtain human consent as instructed in the tool description; the MCP server itself validates the confirmation token and high-total acknowledgement, since the protocol cannot prove a human said yes.

### Hinglish and private preference memory

Tested romanized Hindi/English examples: `saare chicken dishes dikhao`, `300 ke andar`, `30 minute mein`, `mujhe do chicken biryani aur ek masala dosa chahiye`, `haan order kar do`, `order mat karna`. The deterministic language layer is intentionally limited to supported phrases; other language can use the optional planner. It does not claim full Hindi understanding.

Ask `my usual` or `repeat last order` after a delivered order. The agent reads up to 50 recent same-city, non-cancelled orders belonging to the authenticated user, ranks delivered dishes by number of orders, and rechecks current menu, preferences and budget before offering choices. The user must select a dish and explicitly confirm the resulting preview; history never places an order. No new DB table is needed.

### Live delivery map (G3 enhancement)

Place a fresh demo order in Genie. The **Order status** panel shows the remaining estimated minutes and the separate 60-second demonstration countdown. After 45 seconds the order enters OUT_FOR_DELIVERY: each restaurant gets one moving simulated rider marker, with approximate distance remaining and ETA. SSE sends new snapshots every second, updates a single live order card in the chat (status, timeline, estimated minutes, demo countdown), and ends at DELIVERED or CANCELLED. The card's View delivery details button scrolls to the side-panel map. Switching orders pauses the previous card; Resume tracking reconnects the selected order. Reloading the page resumes the latest in-progress order for your authenticated account.

- The destination and pickup coordinates are saved in a new `delivery_snapshots` table at checkout. Startup creates this table automatically in SQLite or PostgreSQL; older orders without snapshots remain readable without fabricated historical GPS.
- Coordinates come from the dataset and the user's profile (city-centre estimate if coordinates were omitted). They are **not geocoded from the address**. Updating a profile does not change the destination for an existing order.
- The line is a straight geographic path, not a road route. The minute estimate is based on the original prep/travel ETA, compressed into the existing 60-second demo. Actual rider GPS, road routing and traffic are not available.
- **Show street map** optionally loads standard OpenStreetMap map tiles in the browser around the delivery area, with attribution; no API key, order ID, address string or bearer token is sent to the tile service. The tile requests disclose the viewed geographic area and browser network metadata. The schematic remains usable if tiles fail.
- `python -m scripts.check_delivery` uses a fresh temporary SQLite database and checks ownership, immutable coordinates, multi-restaurant riders, decreasing distance/ETA, successive SSE frames, cancellation and old orders. The eight MCP tools and their schemas remain unchanged.

### Optional LLM tool-calling planner
Without a key, the tested deterministic planner handles common requests. Unrecognized natural language can fall back to an OpenAI-compatible LLM planner when configured, which uses the actual search_restaurants input schema via function calling. The planner runs for unfamiliar discovery requests when enabled; deterministic requests do not require a provider call. Model-derived plans return choices without adding to cart; the application owns cart changes, previews and placement. This limits unsafe model actions by design.

In .env, put your private API key and an available tool-calling model:
```dotenv
LLM_API_KEY=your_private_key
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_MODEL=your_provider_model_id
```

Gemini is supported through its OpenAI-compatible endpoint; use a tool-calling model ID available to your Google account. Groq or OpenRouter can also be configured with their corresponding endpoint and key. Restart the server and run `python -m scripts.check_llm` to verify the provider through the agent. Never put real keys in a code file, Git history, screenshots, or your public README. An authenticated production Gemini smoke test on 26 December 2026 recorded one successful model request, zero model errors, 667 input tokens and 38 output tokens, without adding or ordering food. Define LLM_INPUT_PRICE and LLM_OUTPUT_PRICE (USD/million tokens) to compute billed usage estimates in future evals.

### Guardrails
- Profile restrictions and tighter request-level constraints are enforced in Python/DB transactions, not solely in the prompt.
- User ID is derived from the opaque bearer token; callers cannot provide a user_id parameter. Tokens are hashed at rest; passwords use Argon2.
- Confirmation IDs have 300-second expiry, user binding, cart revision, snapshot fingerprint and one-time consumption. Profile or cart changes invalidate previews.
- Budget applies to total quantity times price, not only per-item price. No silent increase of the default budget. Above ₹2,000 requires extra confirmation.
- No raw restaurant descriptions are exposed to the agent or external MCP clients, including all eight seeded injection descriptions.
- Closed restaurants cannot be added or ordered. Validate rules again during preview and placement.
- Snapshot price and delivery address survive subsequent profile changes.
- This is a simulated catalogue, not real allergen or medical advice. The data uses seven allergen labels and cannot guarantee cross-contamination safety.

## REST API

`GET /health` public; `POST /api/eval/token`, `POST /api/auth/signup`, `POST /api/auth/login` public. Other API routes require the bearer token.

| Method | Path |
| --- | --- |
| POST | /api/auth/logout |
| GET / PUT | /api/profile |
| GET | /api/restaurants |
| GET | /api/restaurants/{restaurant_id}/menu |
| GET / POST | /api/cart |
| POST | /api/orders/preview |
| POST | /api/orders |
| GET | /api/orders/{order_id} |
| POST | /api/orders/{order_id}/cancel |
| GET | /api/orders/{order_id}/events |
| GET | /api/orders/{order_id}/delivery (owner-only delivery snapshot) |
| GET | /api/orders/latest/delivery (latest owned order) |
| POST | /api/chat (SSE) |
| POST | /api/chat/reset |

Swagger documents request and response structures.

## Evals and tests
```bash
python -m pytest -q
python -m scripts.check_catalogue
python -m scripts.check_delivery
node scripts/check_chat_card.js
python -m scripts.check_batch
python -m scripts.check_agent
python -m scripts.eval --offline
# Offline uses a temporary SQLite database, disables external model/MCP calls,
# and writes eval_results_offline.json without overwriting the production result.
# Re-run against deployed URL:
python -m scripts.eval --base-url https://twiggy-genie-pcli.onrender.com
```

The test suite runs one contract integration test with many assertions using the real SDK client and ASGI HTTP transport. It checks authorization, exact tool list and schemas, diet and allergen blocking, closed restaurants, budget, invalid/reused/expired/foreign confirmations, cross-user access, cart revision, login, high-value two-step confirmation, cancellation and persisted lifecycle simulation.

### Measured evaluation results

| Metric | Isolated offline, clarification fix (26 Dec 2026) | Deployed Gemini-enabled baseline, before clarification fix (26 Dec 2026) |
|---|---:|---:|
| Cases executed | 40 | 40 |
| Task success | 37/40 (92.5%) | 36/40 (90%) |
| Constraint violations | 0 | 0 |
| Average tool calls per intent | 3.25 | 3.27 |
| Average wall-clock latency | 153.19 ms | 1298.39 ms |
| Model calls | 0 | 1 |
| Estimated model cost (USD) | $0.00 (no calls) | Unknown (pricing not configured) |

The baseline production results were reported by the project owner after running the public evaluation command. The isolated offline result was measured on the updated source in a temporary database, with deliberately unusable production/provider environment overrides to test isolation. Do not treat the offline result as a new remote score. Re-run the deployed version and record its actual metrics after applying the fix. Use `eval_results.json` for remote results and `eval_results_offline.json` for isolated offline results.

- Intent 4 ("something nice") originally returned suggestions with the model enabled rather than a clarification. A deterministic ambiguity check now asks one question for vague, unspecified food requests, without bypassing the LLM for explicit requests to surprise/recommend. The new regression test uses a mock model; the updated version must also be verified on the deployed service.
- Intent 5's ₹400 profile budget prevents a group order from reaching ₹2,000; the high-value flow is tested separately with an adequate budget. The catalogue also has no matching open paneer biryani listing for this request in Pune.
- Intents 15 and 29 request chicken biryani for two in Delhi and Pune; the supplied open restaurant catalogue contains no matching listing in either city. Genie explains or offers safe alternatives rather than inventing a dish. They remain task failures.
- The project owner reported a passing local pytest contract suite, the production authenticated MCP tool checks and live Gemini smoke test. No early/unauthorized order or constraint violation was recorded in the 40-intent evaluation. These results do not predict hidden-test scores.

## Deployment

Deploy this as one service; the browser UI is served directly by FastAPI so no separate Vercel service is required. Use Neon PostgreSQL for persistence; local SQLite is only development. 

1. Create a *public* GitHub repository after the brief unlock, and push your tested source files and documentation. Do not commit .env, DB files, tokens or API keys.
2. In Neon, create a project and database; copy the database connection URL including SSL query parameters into Render's **environment variable** DATABASE_URL (not into this repo). SQLAlchemy automatically uses the psycopg dialect for standard PostgreSQL URLs.
3. In Render create a Python Web Service connected to the repository. Build: `pip install -r requirements.txt`. Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`. Set PYTHON_VERSION to 3.12.16. Alternatively import render.yaml as a Blueprint.
4. Configure LLM_API_KEY, LLM_MODEL and LLM_BASE_URL if using a real model.
5. Check /health and /docs, create a new demo profile in a private/incognito browser, order only after confirming, and verify live status updates. Connect MCP Inspector to your public /mcp endpoint and run the full tool flow.
6. Run the remote eval script. Record actual deployment results and any issues in README. Confirm availability through the submission's required 31 January date; a sleeping/free service may have a cold start, so choose a service plan that meets the availability requirement and test it independently.
7. Submit links only once the public GitHub repository and HTTPS app have passed these checks.

Official docs: https://render.com/docs/deploy-fastapi and https://py.sdk.modelcontextprotocol.io/run/asgi/.

## Feature status
| Requirement | Status |
|---|---|
| M1 Auth and profile | Implemented; contract tested |
| M2 Commerce API | Implemented; seeded locally, contract tested |
| M3 MCP remote | Implemented; real local Inspector and public HTTP MCP checks reported passed by the project owner |
| M4 Agent | Implemented deterministic core, multi-turn and batch edits, read-only refinements, limited Hinglish; live Gemini smoke test passed |
| M5 Guardrails | Implemented; contract and sample intents tested |
| M6 Evaluations | 40 intents executed, honest report included |
| G1 Streaming and trace | Implemented |
| G2 Preference memory | Implemented using delivered order history, with current menu/profile revalidation; tested |
| G3 Tracking pushed into chat | Implemented authenticated SSE with simulated GPS, remaining ETA, countdown and optional street map; delivery regression passed |
| Bonus Hinglish | Limited tested roman-script phrases |
| Bonus voice/group/weather | Not implemented |

## AI usage log and current limitations

The core project was generated with ChatGPT assistance, including architecture, implementation, tests, documentation and a first eval run. The project owner must review and independently understand the code, run local checks, supply deployment accounts and provider credentials, and record any subsequent AI assistance truthfully before submission. Do not claim to have independently authored code that you did not write or review.

Additional AI-assisted improvements include catalogue pagination, atomic multi-dish additions, Windows UTF-8 compatibility, conversation and limited Hinglish support, preference memory, and regression tests. Local external HTTP and deterministic tests passed; user-reported GitHub Actions check passed before these updates. Public Render deployment, real-provider Gemini smoke test and 40-intent production baseline subsequently verified. The final AI-assisted changes include deterministic clarification for vague requests and a truly isolated offline eval mode with separate output; the updated remote result remains to be measured. The project owner should confirm credential rotation, final commit history, live browser behavior and hosting availability before submission. The DB schema is initialized with SQLAlchemy create_all (not a versioned Alembic migration workflow); add migrations before schema changes in a long-lived production service. Single worker recommended; rate limiting, automatic account expiry/cleanup, production monitoring, real geocoding, cross-contamination verification and payment infrastructure are out of scope.

See ARCHITECTURE.md and CONVERSATION_GUIDE.md for implementation and testing details.
