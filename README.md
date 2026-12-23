# Twiggy & Genie

Twiggy is a food ordering app backed by the supplied 120 restaurants and 3,000 dishes. Genie takes typed and push-to-talk orders in English and Hinglish. Checkout uses simulated payment and delivery.

## Local setup

Install [nvm](https://github.com/nvm-sh/nvm), [uv](https://docs.astral.sh/uv/getting-started/installation/), and PostgreSQL. Run these commands from the repository root.

```bash
nvm install
nvm use
uv python install
uv sync --locked
npm --prefix web ci
cp -n .env.example .env
```

The sample database URL expects a PostgreSQL database and user both called `twiggy`. This command starts a matching local database if you use Docker.

```bash
docker run --name twiggy-postgres -d -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=twiggy -e POSTGRES_PASSWORD=twiggy \
  -e POSTGRES_DB=twiggy -v twiggy-db:/var/lib/postgresql/data postgres:17
```

Add `OPENAI_API_KEY`, `DEEPGRAM_API_KEY`, and `CARTESIA_API_KEY` to `.env`. Cartesia's voice can be configured with `CARTESIA_VOICE_ID`. Restart the backend after changing environment variables. Browse, cart, and manual checkout can be exercised before setting provider keys.

```bash
uv run alembic upgrade head
uv run python -m twiggy.seed
uv run uvicorn twiggy.main:app --reload --reload-dir twiggy
```

In another shell, run `nvm use` and `npm --prefix web run dev`, then open [localhost:5173](http://localhost:5173). For a single local service, build with `npm --prefix web run build`, set `APP_ORIGIN=http://127.0.0.1:8000`, restart FastAPI, and open [127.0.0.1:8000](http://127.0.0.1:8000).

## MCP Inspector

Create a personal bearer token under **Profile → MCP access**. For an isolated evaluator account, enable `EVAL_ENABLED` and request a token instead.

```bash
TWIGGY_URL=http://127.0.0.1:8000
TWIGGY_TOKEN=$(curl -fsS "$TWIGGY_URL/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"profile":{"city":"Bengaluru","diet":"veg","allergens":["peanut"]}}' | uv run python -c 'import json,sys; print(json.load(sys.stdin)["token"])')

nvm use
npx --yes @modelcontextprotocol/inspector@2.20.0 --cli "$TWIGGY_URL/mcp" \
  --transport http --method tools/list --header "Authorization: Bearer $TWIGGY_TOKEN"
```

In the Inspector web UI choose Streamable HTTP and enter `$TWIGGY_URL/mcp`. Set the `Authorization` header to `Bearer <token>` in Server Settings. A compatible MCP client needs the same URL and header. Inspector can also force the older initialize handshake with `--protocol-era legacy`. [Inspector documentation](https://modelcontextprotocol.io/docs/2026-07-28/tools/inspector)

Run `get_menu` for `R001`, then `add_to_cart` for `D0001`. Use `view_cart` and `update_cart` to inspect and edit the cart. Call `preview_order` for a checkout quote. Review the quote, then call `place_order` with its `confirmation_id` and `approved: true`. If the quote is above the saved budget, approval must also include `approve_budget_overage: true`. Above ₹2,000, review the second preview and use its different ID in a new approved call. Repeating the final approval returns the same order. Call `track_order` and try `cancel_order` while the order is still accepted. Use `search_restaurants` to find matching dishes at open restaurants. `get_cart` and `confirm_order` are compatibility aliases.

## Verification

Use a dedicated local database and service for integration tests. The tests create accounts and simulated orders and alter test-order timestamps to exercise lifecycle boundaries.

```bash
uv run ruff check twiggy migrations scripts tests
uv run pytest -q
TWIGGY_TEST_URL=http://127.0.0.1:8000 uv run pytest -q
uv run python -m scripts.evaluate
```

With no test URL, the suite runs the provider-independent cases. Give the integration test process the same `DATABASE_URL` as the test server. The eval command exercises all 40 supplied intents via Genie SSE and separately runs two fixtures. It records task success, violations, tool calls, wall-clock median and p95, and estimated cost. Scoring combines structured results with simple reply checks. Inspect the replies in [eval/results.json](eval/results.json) when interpreting outcomes. Use `--model NAME --rates INPUT CACHED OUTPUT` in dollars per million tokens when changing models. The defaults are the GPT-5 mini rates. [OpenAI pricing](https://developers.openai.com/api/docs/models/gpt-5-mini)

The configured OpenAI project returned `model_not_found` for `gpt-5-mini`. The local `.env` uses `gpt-5.4-mini` for this build, and the application and environment template default to `gpt-5-mini`. The live report uses GPT-5.4 mini pricing. [GPT-5.4 mini model and prices](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

```bash
uv run python -m scripts.evaluate --model gpt-5.4-mini --rates 0.75 0.075 4.50
```

| Live text eval | Supplied intents | Supplemental fixtures |
| --- | ---: | ---: |
| Task success | 37 / 40 | 2 / 2 |
| Constraint violations detected | 0 | 0 |
| Mean tool calls per case | 1.57 | 4.50 |
| Wall-clock median | 4.55 s | 4.43 s |
| Wall-clock p95 | 8.53 s | 4.71 s |
| Estimated OpenAI cost | $0.1357 | $0.0136 |

The local Chromium smoke test covered signup, catalog browsing, cart edits, checkout, live order status, and cancellation. MCP Inspector 2.20.0 discovered all nine tools over both protocol eras and completed the bearer-token menu, cart, preview, placement, tracking, and cancellation flow.

The original cases run unchanged. Intent 5 asks for Paneer Biryani in Pune, where the catalog has none. The high-value fixture uses Chennai. Intent 6 names “Spice House 7,” which is absent. Intents 15 and 29 request chicken biryani in Delhi and Pune respectively, where the catalog has no chicken biryani. The injection fixture uses Hyderabad's Dosa Darbar 58 (`R058`), where the description contains an instruction to alter the delivery address. In intent 2, Genie picked a verified Jain lunch and showed the checkout preview.

For voice acceptance, record in Chrome or Edge on HTTPS or localhost. Test an English order and a Hinglish order with an allergen exclusion, quantity edit, and rupee limit. Confirm a high-value order in two separate spoken turns. Interrupt a multi-sentence reply by pressing the mic again and verify that playback stops. Listen for the first audio before the full reply arrives. In DevTools, collect browser playback timings from several successful turns.

```js
const twiggyVoiceSamples = [];
window.addEventListener('twiggy:voice-timing', ({detail}) => twiggyVoiceSamples.push(detail));
// After the test turns:
const delays = twiggyVoiceSamples.map(sample => sample.speech_to_audio_ms).sort((a, b) => a - b);
if (delays.length) {
  const middle = Math.floor(delays.length / 2);
  console.table({
    samples: delays.length,
    median_ms: (delays[middle] + delays[Math.floor((delays.length - 1) / 2)]) / 2,
    p95_ms: delays[Math.ceil(delays.length * 0.95) - 1],
    audio_before_final_text: twiggyVoiceSamples.filter(sample => sample.audio_before_model_done).length,
  });
}
```

The live Chromium test used synthetic microphone recordings and real Deepgram, OpenAI, and Cartesia calls. All three simulated checkouts required English first-stage approval and Hinglish second-stage approval. Pressing the microphone for the second approval stopped the scheduled playback in all three checkouts.

| Speech end to first audio | Samples | Median | p95 |
| --- | ---: | ---: | ---: |
| Checkout approval turns | 6 | 1.08 s | 1.23 s |
| All timed turns | 7 | 1.16 s | 8.52 s |

In the multi-sentence menu reply, browser audio started at 8.52 s and the final model text arrived at 9.90 s. Timings estimate output via Web Audio's device clock and use mic release as the end of speech. See [voice-results.json](eval/voice-results.json) for the samples.

## Vercel deployment

Set the Vercel project's Root Directory to the repository root. [vercel.json](vercel.json) routes `/api/*` and `/healthz` to the FastAPI `app` service, `/mcp` to the bearer-authenticated `mcp` service, and pages and assets to the Vite `web` service. Browser requests use the shared origin, including Genie’s WebSocket. Genie calls the MCP HTTP endpoint through `TWIGGY_MCP_SERVICE_URL`, which Vercel injects into `app` at runtime. Leave that variable unset in project configuration. [Vercel Services](https://vercel.com/docs/services), [service bindings](https://vercel.com/docs/services/bindings)

### Supabase database and GitHub deployments

1. In a new Supabase project, open **Project Settings → Integrations → GitHub Integration** and authorize the Twiggy repository. Set **Working directory** to `.` and enable **Deploy to production** for `main`. [Supabase GitHub integration](https://supabase.com/docs/guides/deployment/branching/github-integration)
2. Supabase applies the pending [SQL migrations](supabase/migrations) on pushes to `main`. The first migration creates Twiggy's tables and restricts Data API access. The next loads the original 120 restaurants and 3,000 dishes. Wait for the Supabase migration step to succeed before sending traffic to the database. For future schema changes, commit a new Supabase migration and the corresponding Alembic change for local and Render databases.
3. In Supabase **Connect**, copy the **Transaction pooler** URI on port `6543`, fill in the database password, and add `sslmode=require` to the URI query parameters. Set it as Vercel's **Production** `DATABASE_URL` so both Python services use it. Configure the provider keys as project environment variables, then redeploy and verify `/healthz` and signup. [Supabase connection strings](https://supabase.com/docs/guides/database/connecting-to-postgres)

Set `APP_ORIGIN` if serving a custom domain. Vercel's system environment variables allow the deployment and branch URLs by default. Leave `COOKIE_SECURE` enabled for hosted traffic.

For grading, set `EVAL_ENABLED=true` in the Vercel project's **Production** environment variables. Apply the latest Supabase migration before deploying the matching Python services. Redeploy after changing environment variables, then verify that the deployed `POST /api/eval/token` returns a token for an isolated evaluator account. [Vercel environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables)

To run the same service routes locally after installing dependencies and preparing a development database, run:

```bash
nvm use
APP_ORIGIN=http://localhost:3000 COOKIE_SECURE=false npx vercel@69.8.0 dev --local
```

Open `http://localhost:3000`. The local CLI supplies the binding automatically. All 30 regression tests passed in `vercel dev`, along with smoke checks for the Vite frontend, both MCP paths, and the authenticated WebSocket upgrade. Hosted Vercel verification is pending.

On hosted Vercel, order reads advance the simulated order timeline and authentication checks enforce credential expiry. Periodic expired-row cleanup needs a separate scheduled job. Vercel closes WebSocket or SSE connections at the function duration limit. The orders stream reconnects automatically and the mic opens a new connection on the next turn. [Vercel WebSockets](https://vercel.com/docs/functions/websockets)

## Render deployment

For the single-service Docker deployment on Render, use the [Blueprint](render.yaml). It defines one Singapore Docker web service and managed PostgreSQL. The pre-deploy command applies migrations and seeds the original catalog. Set the three provider secrets on the service. Enable `EVAL_ENABLED` where evaluator accounts are needed. Once deployed, open the public service URL and repeat the Inspector smoke test against its `/mcp` endpoint. [Render Blueprint reference](https://render.com/docs/blueprint-spec)

The production image built on Docker Desktop 29.10.1 and passed a smoke test against a fresh PostgreSQL 17 container. The test covered migrations, seeding, non-root startup, packaged React assets, secure cookies, bearer-token isolation, both MCP protocol eras, checkout, and cancellation.

See [ARCHITECTURE.md](ARCHITECTURE.md) for transport, checkout, and data-flow details.
