# Twiggy Genie — multi-dish cart update

## Install
Stop Uvicorn and extract this ZIP into the project root (overwrite matching files).
It assumes the preceding catalogue update has been installed. No new database
tables, migration, environment variables or packages are needed. Do not replace
your .env, database, README or dataset. Restart Uvicorn, refresh with Ctrl+F5
and start a new chat.

## How to use
- Ask "show all dishes" or "show all chicken dishes".
- Select dishes; use the plus/minus controls to set quantities.
- Navigate with Next results / Previous. Selections persist across pages of the
  same catalogue. The bottom panel shows all selected dishes and total price.
- Click Add selected to cart. A single transaction adds all items or none.
- Genie displays the combined cart preview with restaurant names and waits for
  explicit confirmation. Above ₹2,000, it asks twice.
- Text alternative: "add options 1 x 2, 3, 13 x 1".
- Named order: "order 2 chicken biryanis and 1 masala dosa". The agent searches
  each dish independently and selects the lowest-priced eligible offering.
- For a new search category, submit the current selection first. Alternatively
  browse "show all dishes" and select multiple categories from that one list.
- The existing +/- cart panel can edit individual quantities after addition.

## API/MCP
All eight required MCP tools remain. add_to_cart keeps its original dish_id,
quantity, operation and remove_dish_id inputs. New alternative:
```json
{"items":[{"dish_id":"D0001","quantity":2},{"dish_id":"D0003","quantity":1}]}
```
Use real IDs returned from search and get_menu. The shown IDs are placeholders;
they may not be safe or available for your profile. The same items field works in
POST /api/cart. The optional expected_revision rejects stale cart updates.
For a multi-item addition, do not also supply dish_id or remove_dish_id.
Maximum 25 selections per submission, 100 portions per unique dish.
Both paths enforce combined cart budget and diet/allergens, city, availability,
ETA constraints where provided, quantity cap, revision and user isolation.
A failed batch rolls back all mutations, even if the failure occurs on the
last dish. Placing an order still requires a valid, unexpired confirmation.
The existing simulator treats a multi-restaurant cart as one simulated order,
with delivery ETA equal to the longest individual ETA, not independent shipments.

## Verification
Run from your project directory:
```powershell
python -m pytest -q
python -m scripts.check_catalogue
python -m scripts.check_batch
```
Local tests passed with temporary SQLite databases; no live Gemini or Neon calls.
Original 40-intent evaluation: 37/40 success, 0 measured constraint violations.
The new batch regression tests include cross-page selection, exact quantities,
named multi-item requests, rollback on constraints, stale selections and high
value double confirmation. Browser JavaScript syntax is checked; verify the
actual interface on your computer. This is a source update, not a deployment.
