# Twiggy and Genie architecture

The Docker and Render layout serves the React build and Commerce API from one FastAPI process. PostgreSQL stores the original catalog, account and profile data, carts, confirmation snapshots, conversations, and orders. Render's Blueprint places the Docker web service and managed PostgreSQL in Singapore.

On Vercel, the same project serves React from `web`, the HTTP and voice API from `app`, and the bearer-authenticated MCP endpoint from `mcp`. `app` calls `mcp` through a runtime binding. Both Python services connect to Supabase PostgreSQL through its transaction pooler. Supabase applies the schema and initial catalog from SQL migrations in GitHub. See [vercel.json](vercel.json) for the public routes and the [deployment setup](README.md#supabase-database-and-github-deployments) for the GitHub connection.

```mermaid
flowchart LR
  User["React browser"] -->|"JSON and SSE"| API["FastAPI"]
  User <-->|"Microphone and PCM over WebSocket"| Voice["Voice bridge"]
  Voice <-->|"Nova-3 streaming"| STT["Deepgram"]
  Voice <-->|"Sonic 3.5 continuations"| TTS["Cartesia"]
  Voice --> Genie["Shared Genie controller"]
  API --> Genie
  Genie <-->|"Responses API streaming"| Model["OpenAI"]
  Genie -->|"User-scoped bearer token"| MCP["Streamable HTTP /mcp"]
  External["MCP Inspector or compatible client"] --> MCP
  API --> Commerce["Commerce transactions"]
  MCP --> Commerce
  Commerce --> DB[("PostgreSQL")]
```

## Identity and transport

- Browser sessions use random opaque cookies marked HttpOnly and SameSite=Lax. The deployment sets Secure and validates browser origins for writes and WebSocket connections. Argon2 hashes passwords. PostgreSQL stores only digests of session and MCP tokens.
- Bearer tokens identify one account. MCP tool parameters never carry an acting user ID. The browser can issue or revoke personal tokens from its profile. Genie opens an HTTP connection to the same MCP endpoint with a short-lived, user-scoped token.
- The official Python SDK v2 supports both its 2026 protocol and the legacy handshake over stateless Streamable HTTP. Browser and Inspector clients use the same commerce transactions. [MCP ASGI mounting](https://py.sdk.modelcontextprotocol.io/run/asgi/)
- Eval accounts are opt-in, isolated, rate limited by source IP, and expire after six hours. Authentication rejects expired accounts and credentials in every deployment. The local and Render maintenance loop deletes expired rows. Hosted Vercel needs scheduled retention cleanup. The reverse proxy must pass trustworthy client IPs for per-IP limits.

## Catalog and checkout

Search joins each dish with its restaurant, then applies all filters to the same dish. The stored availability flag controls ordering. ETA adds prep time, three minutes for pickup, and travel at 24 km/h over the straight-line distance to the saved pin or city center. The tool results omit restaurant descriptions. An ingredient explicitly named in a dish can add an allergen exclusion even when the seed tag is missing.

Each account has one active cart, with a single restaurant per cart. Mutations serialize on the owner's PostgreSQL row. A swap computes and validates the entire edit before changing any line. Changing delivery city clears a cart from another city. Profile and cart revisions invalidate previously quoted previews, and the orders stream sends those revisions to open tabs. The saved budget ranks affordable dishes first and overages require explicit approval. Genie stores a stated order limit until the user updates it or clears it from chat or the cart. The limit gates cart edits and checkout. Browse still shows matching dishes.

```mermaid
stateDiagram-v2
  [*] --> Preview
  Preview --> Placed: Approved and total ≤ ₹2,000
  Preview --> SecondPreview: Approved and total > ₹2,000
  SecondPreview --> Placed: Approved again
  Preview --> Expired: Cart or profile changed or 5 minutes elapsed
  SecondPreview --> Expired: Cart or profile changed or 5 minutes elapsed
  Placed --> Accepted
  Placed --> Cancelled
  Accepted --> Cancelled
  Accepted --> Preparing
  Preparing --> OutForDelivery
  OutForDelivery --> Delivered
```

Approval carries a preview ID tied to user, revisions, stage, five-minute expiry, and quoted total. Genie hides placement from the model's available tools. The controller accepts a dedicated UI approval or a fresh, unambiguous affirmation with the ID of the displayed preview. The microphone captures that ID when recording starts. MCP validates every approval again, including the overage and second stage. The final approval consumes the confirmation, creates an order, and clears the cart in one transaction. The order stores the final confirmation ID so retries return that order. Payment and refunds are simulated.

PostgreSQL persists a status timeline. Order reads apply due transitions, including after downtime. Simulated delivery finishes at the quoted ETA. The local and Render maintenance loop also advances orders without incoming requests. Order SSE sends a current snapshot on connection and whenever it changes, so a reconnect recovers any missed status. Cancellation locks the order, applies due transitions, and accepts cancellation through ACCEPTED.

## Genie and audio

Text uses a POST SSE stream over fetch for reply deltas, tool activity, cart updates, and previews. A separate GET SSE stream provides order tracking. OpenAI receives a short conversation history and the current profile constraints. Each function call uses MCP. The last 24 chat messages and pending preview are durable. The in-memory Genie turn guard serializes a user's turns within a process. Keep the default single worker for local and Render runs. Vercel can serve a user's turns on different instances, while PostgreSQL locks and revision checks protect cart and checkout transactions across instances.

Push-to-talk sends mono 16 kHz PCM to Deepgram Nova-3 in multilingual mode with English and Hindi hints. The browser shows interim captions. Releasing the microphone flushes finalized transcript segments as one turn through the same Genie controller. Voice replies use the same event data on the WebSocket alongside binary audio.

Cartesia receives short clauses or complete word groups as OpenAI produces text, using one Sonic 3.5 context per reply. The browser schedules 24 kHz PCM as soon as the first frame arrives. Pressing the microphone again stops queued playback, interrupts the previous voice response, and begins a new capture. Preview totals and order outcomes are spoken from transaction results. [Deepgram language hints](https://developers.deepgram.com/docs/nova-3-language-prompting) · [Cartesia continuations](https://docs.cartesia.ai/build-with-cartesia/capability-guides/stream-inputs-using-continuations)

## Welcome image

The built-in ImageGen tool created the [welcome photograph](web/src/assets/biryani.webp) from this prompt.

> Use case: photorealistic-natural. Asset type: food photograph for the right half of a Twiggy food assistant dashboard. Close overhead photograph of a generous ceramic bowl of Hyderabadi biryani on a matte deep forest green tabletop with a little metal bowl of raita and a few curry leaves. Rich gold and red individual long grains, coriander, caramelized onion, natural dish styling, realistic authentic Indian takeaway meal. Bowl centered slightly right, filling most of a landscape frame, edges of the deep green table visible. Soft directional daylight with natural shadow, appetizing editorial quality. No text, people, logos, borders, or graphic overlays.
