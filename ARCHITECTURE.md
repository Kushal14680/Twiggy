# Twiggy and Genie architecture

Twiggy exposes one commerce backend to the browser, Genie, and external MCP clients. PostgreSQL is the source of truth for catalog data, user identity, carts, checkout approvals, and orders. Genie turns user requests into tool calls and renders transaction results in chat.

```mermaid
flowchart LR
  Browser["React browser"] -->|"JSON and text SSE"| App["FastAPI app"]
  Browser <-->|"Audio and events over WebSocket"| Voice["Voice bridge"]
  Voice <-->|"Speech to text"| Deepgram["Deepgram Nova-3"]
  Voice <-->|"Text to speech"| Cartesia["Cartesia Sonic 3.5"]
  App --> Genie["Genie controller"]
  Voice --> Genie
  Genie <-->|"Streaming Responses API"| OpenAI["OpenAI"]
  Genie -->|"Streamable HTTP and scoped token"| MCP["MCP /mcp"]
  Inspector["External MCP client"] -->|"Streamable HTTP and bearer token"| MCP
  App --> Commerce["Shared commerce transactions"]
  MCP --> Commerce
  Commerce --> DB[("PostgreSQL")]
```

## Deployment layout

| Deployment | Web and API | Database provisioning |
| --- | --- | --- |
| Vercel | Vite `web`, FastAPI `app`, and MCP `mcp` share a public origin. Genie reaches MCP through the runtime service binding. | Supabase SQL migrations create the schema and load the original catalog. Both Python services use the transaction pooler through psycopg. |
| Local, Docker, and Render | FastAPI mounts MCP at `/mcp`. It serves the packaged frontend in Docker and Render. Local development can run Vite separately through its API proxy. | Alembic applies the same schema changes. The Python seed command upserts the supplied catalog with its original IDs. |

Apply schema migrations before starting the matching Python services. The Vercel release adds nullable `users.order_restrictions`. Render’s pre-deploy command handles its own Alembic upgrade and seed. [Vercel routes](vercel.json) · [Render Blueprint](render.yaml) · [Release setup](README.md#deployment)

## Identity and data ownership

Browser sign-in issues an opaque HttpOnly, SameSite=Lax cookie with Secure enabled on hosted deployments. Argon2 verifies passwords. PostgreSQL stores digests for session and MCP bearer tokens. Browser-origin checks cover writes and WebSocket connections.

MCP resolves the acting user from the bearer token. Tool arguments describe the operation and resource, while the authenticated principal supplies ownership. The official Python SDK serves stateless Streamable HTTP with modern and legacy handshakes. Genie issues a five-minute token for its own tool calls and revokes it at the end of the turn. Opt-in evaluator accounts have a six-hour lifetime and IP-based issuance limits. [Auth implementation](twiggy/security.py) · [MCP server](twiggy/mcp_server.py)

| Tables | State |
| --- | --- |
| `restaurants`, `dishes` | The original 120 restaurants and 3,000 dishes, with names, coordinates, availability, ratings, prices, prep times, and dietary tags. |
| `users` | Profile, saved diet and allergens, default budget, cart and profile revisions, current order limit and restrictions, chat history, and pending preview. |
| `credentials`, `rate_buckets` | Token digests and expiry, plus rate-limit windows. |
| `cart_lines` | Dish IDs and quantities, keyed by user and dish. |
| `confirmations` | User-owned preview IDs, quote totals, revisions, approval stage, and expiry. |
| `orders` | The placed cart snapshot, status timeline, and unique final confirmation ID. |

See the [SQLAlchemy model](twiggy/models.py), [Supabase migrations](supabase/migrations), and [Alembic migrations](migrations/versions).

## Catalog and cart rules

Search joins dishes to restaurants before applying filters so every result satisfies the selected criteria on the same dish. Availability comes from the catalog’s `is_open` flag. Delivery ETA is dish preparation time plus three minutes for pickup and straight-line travel at 24 km/h, using the saved pin or city center.

The same commerce code handles browser and MCP edits. It checks city, availability, saved diet, and allergen exclusions on additions and rechecks the entire cart at checkout. Restaurant tool results exclude the free-form descriptions that contain the dataset’s prompt injections. Recognized allergens named in a dish supplement its catalog tags. Chat can add temporary diet and allergen restrictions to the order, while saved profile preferences remain in effect.

Each user has one active cart from a single restaurant. PostgreSQL locks the user's row for mutations. Swaps validate the full proposed edit before storing it. A city change clears a cart from another city. A saved budget guides ranking and requires explicit overage approval. A recognized order limit caps the cart total until it is changed or cleared. [Catalog filters](twiggy/catalog.py) · [Commerce rules](twiggy/commerce.py)

## Checkout and order lifecycle

```mermaid
stateDiagram-v2
  [*] --> Preview
  Preview --> Placed: Fresh approval up to ₹2,000
  Preview --> SecondPreview: First approval above ₹2,000
  SecondPreview --> Placed: Fresh second approval
  Preview --> Expired: Quote expired or cart or profile changed
  SecondPreview --> Expired: Quote expired or cart or profile changed
  Placed --> Accepted
  Placed --> Cancelled
  Accepted --> Cancelled
  Accepted --> Preparing
  Preparing --> OutForDelivery
  OutForDelivery --> Delivered
```

A preview ID belongs to one user and binds the quoted total to the current cart revision, profile revision, approval stage, and five-minute expiry. Approving more than ₹2,000 consumes the first approval and issues a new preview. Genie keeps `place_order` outside the model’s tool list. The controller calls it only for a dedicated approval action or a recognized fresh affirmation tied to the displayed ID.

The final transaction consumes the confirmation, creates the order, and clears the cart and temporary order restrictions. The order retains the final confirmation ID so retries return that order. Database row locks and revision checks protect the checkout across instances.

The simulator persists status timestamps and advances due steps on order reads. Local and Render workers also advance orders in the background. Cancellation is accepted through `ACCEPTED`. Order SSE pushes snapshots into Genie and the Orders tab, including the latest state on reconnect. Checkout revision events retire stale previews in open tabs. [Checkout and order implementation](twiggy/commerce.py) · [Order SSE](twiggy/api.py:277)

## Genie text and voice

The React client posts text turns to `/api/genie/chat` and reads an SSE stream of messages, tool activity, cart updates, previews, and order outcomes. Genie passes a short conversation history and the current constraints to the model. It checks the catalog first for clear orders with an empty cart and preserves the restaurant on edits to a populated cart. “My usual” looks for a repeated delivered order and verifies it against the current menu before recommending it.

Push-to-talk streams 16 kHz mono PCM on `/api/genie/voice`. Deepgram Nova-3 sends interim English and Hindi captions. On release, the finalized transcript goes through the same controller as text. The browser captures the displayed preview ID at the start of recording, so a spoken approval applies to that preview.

Genie sends completed clauses and word groups to Cartesia Sonic 3.5 over a continuation context. The browser schedules 24 kHz PCM as frames arrive. A new microphone press stops playback and interrupts the last reply. Checkout prices, totals, and outcomes are rendered from transaction results. [Voice bridge](twiggy/voice.py) · [Text streaming](twiggy/genie_api.py) · [Voice measurements](eval/voice-results.json)

## Testing and operational boundaries

The text evaluator runs the original intents through the same SSE endpoint as the browser. It inspects tool results, cart items, checkout previews, and structured approval events. The supplemental cases exercise high-value approval and the restaurant-description injection. The report includes observed task success, detected violations, tool calls, latency, and estimated OpenAI cost. [Evaluator](scripts/evaluate.py) · [Results](eval/results.json)

Genie’s turn guard is process-local. PostgreSQL enforces the commerce invariants when Vercel instances process requests concurrently. On Vercel, expiry is enforced on authentication and old evaluator rows need a scheduled cleanup job. The health endpoint checks database connectivity. Verify the migration and authenticated MCP discovery as separate release checks.

The [welcome photograph](web/src/assets/biryani.webp) is an ImageGen asset created for Twiggy.
