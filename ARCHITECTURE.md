# Twiggy Genie Architecture

## System diagram

```mermaid
flowchart LR
    Browser[Genie Web App] -->|REST bearer / SSE| Chat[Agent controller]
    External[Claude / Cursor / Inspector] -->|Streamable HTTP bearer| MCP[MCP server /mcp]
    Chat -->|Official MCP client| MCP
    Chat -. optional read-only function calling .-> LLM[LLM provider]
    Browser -->|REST bearer| API[Commerce REST API]
    API --> Rules[Commerce service and guardrails]
    API --> Delivery[Delivery simulator / SSE]
    Delivery --> DB
    MCP --> Rules
    Rules --> DB[(SQLite local / PostgreSQL deployed)]
    Chat --> DB
    Auth[Argon2 passwords and token authentication] --> DB
    API --> Auth
    MCP --> Auth
```

A modular monolith keeps all three components in one deployable Python service. REST and MCP entry points call the same commerce functions instead of duplicating logic. The embedded MCP client uses the same ASGI HTTP route; remote consumers use that route over HTTPS.

## Data model

```mermaid
erDiagram
  USERS ||--o{ TOKENS : owns
  USERS ||--o{ CART_ITEMS : owns
  RESTAURANTS ||--o{ DISHES : serves
  DISHES ||--o{ CART_ITEMS : references
  USERS ||--o{ CONFIRMATIONS : creates
  USERS ||--o{ ORDERS : places
  CONFIRMATIONS ||--o| ORDERS : authorizes
  ORDERS ||--o| DELIVERY_SNAPSHOTS : stores
  USERS ||--o| CHAT_STATE : remembers
```

| Table | Purpose |
|---|---|
| users | id, unique email, Argon2 password hash, diet, allergens, city/address, lat/lng, budget, cart revision |
| tokens | SHA-256 of random bearer token, user foreign key, expiry |
| restaurants | original immutable IDs, cuisine, city, location, rating, open state, raw untrusted description |
| dishes | original immutable IDs, menu item, price, prep, dietary metadata and allergens |
| cart_items | composite primary key (user_id, dish_id), quantity |
| confirmations | unique random ID, user ID, cart revision, fingerprint, expiry, consumed flag |
| orders | owner ID, unique confirmation ID, immutable item/price/address snapshot, timestamps |
| delivery_snapshots | order ID, immutable customer coordinates, restaurant coordinates and travel estimates |
| chat_state | per-user pending preview, temporary constraints, catalogue selection ID, pagination and clarification state |

The profile budget is an integer rupee amount; no currency rounding errors from floating-point prices. Foreign keys express ownership. For SQLite development, writes use a process lock; PostgreSQL uses `SELECT ... FOR UPDATE` to guard a user's cart transaction. A unique order confirmation key prevents duplicate orders even if a replay races.

## Search and ETA

Select open restaurants in the user's city. Apply restaurant cuisine and rating, dish diet, known allergens, name match, spice, price and prep/distance constraints. Pull eligible dishes only, then sort. Distance uses the Haversine formula from stored coordinates. Estimated road distance is 1.25 times straight-line distance, with speed 30 km/h and a minimum 3-minute travel time. ETA = prep + estimated travel. If no user coordinates are provided, default to the city's centre. The actual data description is excluded from output entirely. In reality roads, traffic and kitchens require a routing/preparation service.

## Checkout state machine

```mermaid
flowchart TD
    Start[Cart changes] --> Valid{Diet, allergens, city, open, total valid?}
    Valid -->|No| Reject[Reject atomically]
    Valid -->|Yes| Preview[Preview: ID + fingerprint + revision + expiry]
    Preview --> Wait[Wait for explicit human yes]
    Wait --> High{Total above INR 2000?}
    High -->|Yes| Again[Ask for a second explicit yes]
    High -->|No| Check[Place request]
    Again --> Check
    Check --> ValidId{Owner, expiry, used flag, revision, fingerprint and safety valid?}
    ValidId -->|No| Reject
    ValidId -->|Yes| Tx[Create order, consume ID, clear cart in one transaction]
```

Confirmation lives in code because a prompt can be ignored, injected into, or hallucinated. A signed-in user cannot use a different user's ID, reuse a consumed ID or use one after a cart/profile update. Genie checks for a standalone yes, not merely a string containing yes. A remote third-party assistant must still actually ask the human; the server cannot independently observe the human conversation.

## Agent decision algorithm

1. Authentication establishes the owner and loads profile + previous state.
2. Exact affirmative/negative and explicit tracking, cancellation or cart commands use deterministic handlers before any LLM.
3. Extract temporary budget, deadline, diet and allergen constraints. Restrictions can tighten but not weaken the profile. Remember these during multi-turn cart edits.
4. If edit lacks a dish and cart has multiple items, ask a question. With one item, set its number. For swaps, search and perform replacement atomically.
5. For a sufficiently meaningful food request, search. If ambiguous, ask a single question. Optional LLM planner can make read-only search tool suggestions when rule parsing cannot interpret the request.
6. If no result fits, explain the constraint and offer alternatives. Never invent item IDs or silently raise budget.
7. Read actual menu, add safe single or batch dishes in one write transaction, obtain preview, stream cart and wait. Read-only browse/filter requests retain a catalogue snapshot; selection uses ID, revision and profile checks. No LLM can directly place an order.
   - Roman-script Hinglish phrases are normalized before intent parsing. Standalone yes/no phrases are recognized independently; refusal phrases cancel pending confirmation.
   - Preference memory ranks delivered orders scoped to the current user and city. Historical dish IDs are revalidated through current MCP menus. It offers options, not automatic ordering.
8. After yes, use retained confirmation ID. If high value, ask and wait again. If expired, ask for a new preview.

## Simulator and events

A persisted placed_at timestamp advances every 15 seconds: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Cancellation is permitted during PLACED and ACCEPTED. The status is calculated on read, so progress survives restart without a scheduler. The UI uses a separate authenticated SSE connection to receive complete delivery snapshots once per second and updates one inline card per tracked order inside the chat. The card renders existing stream frames with a progress timeline, estimated minutes, countdown and a button to view the map. One SSE connection is active at a time; earlier nonterminal cards indicate tracking is paused and can resume. The order's destination and pickups are captured in the same DB transaction as checkout. The simulator computes each rider position by interpolating from its restaurant to the checkout destination over seconds 45–60. Multi-restaurant orders use parallel riders; the longest arrival estimate is displayed. No rider account, live GPS or road routing exists. Approximate minutes remaining and accelerated demo seconds remaining are distinct; the 60-second simulation does not promise real delivery in one minute. Terminal statuses end the stream; an active order can reconnect or resume after refresh. Older orders without snapshots display status/ETA without a route. The map has an offline route view and optional attributed OpenStreetMap raster tiles requested directly by the browser only when the user enables them. Tile requests contain map tile coordinates, not credentials or address strings.

## Trade-offs and future work

- One service, one worker reduces complexity and eliminates cross-service secrets and timing conflicts. For many concurrent users, scale with shared session/chat locks, queues and separate services.
- Static HTML/CSS/JS avoids a second frontend build and deployment. It uses the same origin and bearer auth in sessionStorage. Production needs stricter security headers, formal browser review and hardened session management.
- SQLite works offline; PostgreSQL is the intended deployment DB. create_all is adequate for the initial prototype; migrations, backups and PostgreSQL-specific concurrency testing are next.
- Data is synthetic, not suitable for real medical allergen assurances. Unknown allergen labels are rejected at profile entry.
- The optional LLM planner is read-only, so it cannot bypass guarded cart or order operations. Real LLM provider accuracy and latency need separate measurements.
- No credits/payment, geocoder, real deliveries, voice or multi-tenant group ordering have been implemented. Preference memory uses existing order history, not a separate persistent embedding database.
