# Simulated live delivery map — installation and test

This update builds on the conversation/MCP update. It adds geographically positioned, simulated rider markers and separately labelled ETA minutes and accelerated demo seconds. It does not provide live physical GPS or traffic.

## Apply on Windows

1. Stop Uvicorn with Ctrl+C. Keep the existing project, .env, .git, dataset, and database.
2. Extract the update ZIP into the project root with Expand-Archive -Force.
3. Start Uvicorn: `python -m uvicorn app.main:app --reload`.
4. The first startup creates a new `delivery_snapshots` table. No existing DB columns change; do not delete Neon or SQLite data.
5. Hard refresh the browser with Ctrl+F5.

## Manual UI test

- Use a fresh test order created AFTER this update. The profile can have optional latitude/longitude; otherwise the city centre is used. Address text is not geocoded. Use a fictional demo address if sharing screenshots.
- Order a vegetarian dish under ₹300 (or use a suitable named dish), review, and confirm with yes.
- Watch the live order card inside chat and the Order status panel: separate estimated minutes and demo countdown start immediately. The card updates in place, rather than appending repeated chat messages. View delivery details scrolls to the map panel.
- At demo second 45, status becomes OUT_FOR_DELIVERY. The route map appears. P1 indicates the pickup, R1 the simulated rider, H the destination; a multi-restaurant order shows a rider for each pickup.
- The rider and remaining time/distance change every second. Use Show street map to optionally load OpenStreetMap tiles with attribution; a schematic route remains visible if unavailable.
- Reload the page before the demo ends; the latest in-progress order should reconnect. At second 60, status becomes DELIVERED, countdown shows 00:00 and the chat card becomes Delivered.
- Create a second test order and cancel while still PLACED or ACCEPTED; tracking should stop.

## Tests

```powershell
python -m scripts.check_delivery
node scripts/check_chat_card.js
python -m pytest -q
python -m scripts.check_agent
```

A dependency-free Node test checks card deduplication, countdown/status updates and SSE-frame handling with a mock DOM. The delivery test and previous contract and conversation checks passed in a temporary local SQLite environment; Python/JavaScript syntax checks passed. Real browser layout interaction and optional street tiles must still be verified on the user's machine (the execution environment did not have a runnable Chromium binary and browser download was blocked). Public Neon/Render deployment remains to be verified.

## Commit the update after verifying

```powershell
git add app/db.py app/commerce.py app/delivery.py app/main.py
git add web/index.html web/app.js web/style.css web/delivery-map.js
git add scripts/check_delivery.py scripts/check_chat_card.js README.md ARCHITECTURE.md DELIVERY_TRACKING_GUIDE.md
git diff --cached --name-only
git commit -m "Add simulated live delivery map and ETA tracking"
git push origin main
```

No real API key or database URL is required beyond the existing configuration. Never stage .env, .neon, local database files or secrets. The original eight MCP tools/schemas, confirmation guardrails and order lifecycle are preserved. The map is an accelerated demo using straight-line interpolation, not a production driver app or actual navigation.
