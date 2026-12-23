# Twiggy Genie catalogue browsing update

Install by copying these six replacement files from the update ZIP into the same relative locations in your existing project:

- app/agent.py
- app/commerce.py
- app/mcp_server.py
- app/main.py
- web/app.js
- web/style.css

Also copy scripts/check_catalogue.py for the new regression test. Do not overwrite or reset your .env or Neon database. No new libraries or database migration are necessary. Stop and restart the FastAPI server; use Ctrl+F5 in the browser to reload the JavaScript and CSS.

## Verified commands

- Show me all chicken dishes
- Show more (or Next page)
- Previous page
- Add option 13 (or click a displayed Add button)
- Show all chicken dishes under 200
- Show all dishes
- Other chicken dish (distinct recommendations)
- Order 10 mutton biryanis (exact dish and quantity, unchanged from earlier fix)

In Hyderabad, the synthetic dataset has 65 chicken menu listings across 14 open restaurants for a nonvegetarian profile with no allergens and a ₹5,000 budget. These are 3 dish types: Chettinad Chicken (19), Grilled Chicken Bowl (26), and Hyderabadi Chicken Biryani (20). Each offer may vary by restaurant, serving variant, price or rating. All 65 are browseable, 12 per page. The number will change with profile/filters. Ineligible listings are not returned. The cart does not change until the user selects an item.

All eight MCP tool names are unchanged. search_restaurants accepts an optional max_dishes_per_restaurant argument (5 by default, up to 25). The REST search endpoint supports the same optional parameter. In Genie, full browsing uses limit=20 (all restaurants in the user's city) and max_dishes_per_restaurant=25 (all dishes for each restaurant). The browser renders numbered catalogue rows with Add, Previous and Next results buttons. Add uses the same authenticated MCP cart flow and prepares a preview; no order is placed without explicit confirmation. Old catalogue controls are disabled, and changes to the cart/profile invalidate stale suggestions.

## Tests

Run in the project root:

```powershell
python -m pytest -q
python -m scripts.check_catalogue
```

The regression script uses a temporary SQLite database and no live API key. It covers all 65 listings, pagination, stable selection, read-only browsing, budget and dietary filtering, and stale-list protection. The web JavaScript passed syntax validation. The actual live browser visuals, Neon database and Gemini key still need to be verified on your computer.
