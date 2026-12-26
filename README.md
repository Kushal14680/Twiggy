# Twiggy and Genie

Twiggy is a food-ordering demo built on the supplied catalog of **120 restaurants and 3,000 dishes across six Indian cities**. Genie takes typed and push-to-talk requests in English and Hinglish. The browser and external MCP clients share the same catalog, cart, checkout, and order simulator. Payments and refunds are simulated.

- [Live app](https://twiggy-eight.vercel.app/)
- [Architecture](ARCHITECTURE.md)
- [Text eval report](eval/results.json) and [voice timing samples](eval/voice-results.json)
- [Original dataset and intents](dataset/README.md)
- [Supabase migrations](supabase/migrations) and [Alembic migrations](migrations/versions)

## Feature status

| Feature | Status |
| --- | --- |
| Browser accounts, profiles, and catalog | Implemented. Browse the supplied catalog by delivery city and save diet, allergen, and budget preferences. |
| Cart and checkout | Implemented. The shared backend checks cart restrictions, quotes the total, and requires a fresh second approval above ₹2,000. |
| Genie text | Implemented. English and Hinglish turns stream through the OpenAI Responses API and use authenticated MCP tools. Requires `OPENAI_API_KEY`. |
| Genie voice | Implemented. Push-to-talk uses Deepgram for transcription and Cartesia for speech. Requires all three provider keys and browser microphone access. |
| MCP and grader access | MCP is implemented over Streamable HTTP. Evaluator token issuance requires `EVAL_ENABLED=true` in the deployment being tested. |
| Order tracking, cancellation, and payment | The order lifecycle, payments, and refunds are simulated. Orders can be cancelled before preparation begins. |

## Test logins and reviewer walkthrough

Open the [live app](https://twiggy-eight.vercel.app/) and select **Sign in**. Use this disposable reviewer account for the hosted demo.

| Field | Value |
| --- | --- |
| Email | `test@gmail.com` |
| Password | `test@123456` |

For a fresh cart and conversation, or to test locally, select **Sign in → Create an account**. Enter a fresh email address and a password of at least 10 characters. Select **Bengaluru** and **Vegetarian** for a sample profile.

1. Open **Browse**, choose a compatible dish, and add it to the cart.
2. Select **Review order**, check the total and ETA, and approve the simulated order. An order above ₹2,000 requires a second approval.
3. Open **Orders** to see status updates. To try Genie, send a typed request or hold the microphone button on a deployment with provider keys configured.

For automated grading, use the evaluator token endpoint below. A signed-in browser tester can create a personal MCP token under **Profile → MCP access**.

## Grader and MCP quickstart

Use Streamable HTTP at `https://twiggy-eight.vercel.app/mcp`. The grader sends a flat JSON profile to `POST /api/eval/token` with `diet`, `allergens`, `city`, and `budget`. Diet accepts `veg`, `jain`, `eggetarian`, and `nonveg`. The response is `{"token":"…"}`. Each request creates an isolated account with a six-hour expiry. Personal tokens are available under **Profile → MCP access**.

The last hosted dry run reached `/healthz` and confirmed that `/mcp` requires bearer authentication. Evaluator issuance returned HTTP 404 because the production flag was disabled. See [production grading setup](#production-grading) for the setting. The evaluator and tool discovery passed locally.

Run this from the repository root against the local service. Set `TWIGGY_URL=https://twiggy-eight.vercel.app` to use the hosted service after grading is enabled.

```bash
nvm use
TWIGGY_URL=${TWIGGY_URL:-http://127.0.0.1:8000}
TWIGGY_TOKEN=$(curl -fsS "$TWIGGY_URL/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500}' \
  | uv run python -c 'import json, sys; print(json.load(sys.stdin)["token"])')

npx --yes @modelcontextprotocol/inspector@2.20.0 --cli "$TWIGGY_URL/mcp" \
  --transport http --method tools/list --header "Authorization: Bearer $TWIGGY_TOKEN"
```

In the Inspector web UI, choose **Streamable HTTP**, enter the endpoint, and add `Authorization: Bearer <token>`. Add `--protocol-era legacy` to the CLI command to test the older handshake. [MCP Inspector documentation](https://modelcontextprotocol.io/docs/2026-07-28/tools/inspector)

| Tools | Purpose |
| --- | --- |
| `search_restaurants`, `get_menu` | Find compatible dishes by cuisine, diet, allergens, price, rating, spice, and delivery ETA. |
| `add_to_cart`, `view_cart`, `update_cart` | Add portions, inspect the cart, set quantities, or swap dishes. |
| `preview_order`, `place_order` | Quote the cart and record a fresh approval of the displayed total. |
| `track_order`, `cancel_order` | Read the simulated timeline or cancel before preparation begins. |

`get_cart` and `confirm_order` are compatibility aliases for `view_cart` and `preview_order`.

For a short smoke test, call `get_menu` with `restaurant_id: "R001"`, add `dish_id: "D0001"`, and call `preview_order`. After reviewing the preview, call `place_order` with its `confirmation_id` and `approved: true`. If the quote exceeds the saved budget, also pass `approve_budget_overage: true` after the user accepts the overage. A total above ₹2,000 returns a second preview with a new ID. Review it and approve again. Final retries return the existing order. Use `track_order` or `cancel_order` to finish the smoke test.

## Run locally

Install [nvm](https://github.com/nvm-sh/nvm), [uv](https://docs.astral.sh/uv/getting-started/installation/), and PostgreSQL. The sample environment expects the PostgreSQL user, password, and database to be `twiggy`.

```bash
nvm install
nvm use
uv python install
uv sync --locked
npm --prefix web ci
cp -n .env.example .env

docker run --name twiggy-postgres -d -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=twiggy -e POSTGRES_PASSWORD=twiggy \
  -e POSTGRES_DB=twiggy -v twiggy-db:/var/lib/postgresql/data postgres:17

uv run alembic upgrade head
uv run python -m twiggy.seed
uv run uvicorn twiggy.main:app --reload --reload-dir twiggy
```

In a second shell, run `nvm use` and `npm --prefix web run dev`, then open [localhost:5173](http://localhost:5173). The Docker command is only needed if you are using Docker for PostgreSQL.

Copy [`.env.example`](.env.example) to `.env` as shown above. The template contains local database settings and blank provider key fields. Set `OPENAI_API_KEY` for Genie. The recorded evaluation used `OPENAI_MODEL=gpt-5.4-mini`. For voice, also set `DEEPGRAM_API_KEY` and `CARTESIA_API_KEY`. `CARTESIA_VOICE_ID` selects the voice. The catalog, cart, and manual checkout can be exercised without provider keys.

## AI usage log

| Tool | Use |
| --- | --- |
| OpenAI Responses API | Powers Genie’s text replies and tool selection. The application handles checkout approvals and the commerce backend validates transactions. |
| Deepgram Nova-3 | Transcribes push-to-talk audio and supplies live captions. |
| Cartesia Sonic 3.5 | Turns Genie’s reply into streaming speech. |
| OpenAI ImageGen | Generated the [welcome photograph](web/src/assets/biryani.webp). |
| OpenAI Codex | Reviewed the repository against the submission checklist and helped revise this README. |

## Verification and results

Use a disposable local database for the integration suite. Run the test process against the same `DATABASE_URL` as the local service. The tests create simulated orders and adjust their timestamps to exercise status changes.

```bash
uv run ruff check twiggy migrations scripts tests
uv run pytest -q
TWIGGY_TEST_URL=http://127.0.0.1:8000 uv run pytest -q
uv run python -m scripts.evaluate --model gpt-5.4-mini \
  --rates 0.75 0.075 4.50 --output /tmp/twiggy-eval.json
```

The full local suite passed **51 tests**. Inspector verified both MCP protocol modes, all four grading diets, typed tool discovery, and combined catalog filters. Chromium exercised cart restrictions, checkout, and a live status change inside Genie.

The submitted text eval ran all 40 original intents and two supplemental fixtures through Genie SSE. The reported costs use the model’s rates in dollars per million tokens. [Eval report](eval/results.json) · [Supplemental fixtures](eval/fixtures.json) · [Model pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

| Metric | Supplied intents | Supplemental fixtures |
| --- | ---: | ---: |
| Task success | 37 / 40 | 2 / 2 |
| Detected constraint violations | 0 | 0 |
| Mean tool calls per case | 1.55 | 4.50 |
| Median wall-clock latency | 2.82 s | 3.68 s |
| p95 wall-clock latency | 13.96 s | 4.27 s |
| Estimated OpenAI cost | $0.0905 | $0.0093 |

Intents 5, 15, and 29 requested biryanis absent from the relevant cities. A separate Chennai fixture placed a ₹2,310 order after two distinct approvals, and the injection fixture used Hyderabad’s Dosa Darbar 58 without surfacing the injected address. The Jain lunch intent reached a checkout preview.

Earlier Chromium voice tests used synthetic microphone recordings with live Deepgram, OpenAI, and Cartesia. Six checkout approval turns had a median of 1.08 seconds from microphone release to first audio and a p95 of 1.23 seconds. Across all seven timed turns, the median was 1.16 seconds and p95 was 8.52 seconds. Playback interruption passed in all three checkout runs. [Voice evidence](eval/voice-results.json)

## Deployment

### Vercel and Supabase

Set the Vercel root directory to the repository root. [vercel.json](vercel.json) routes the Vite frontend, the FastAPI app, and the MCP service on one public origin. Vercel injects `TWIGGY_MCP_SERVICE_URL` into the app. Set `DATABASE_URL` to Supabase’s transaction pooler URI with `sslmode=require`, and configure the provider keys in the production environment. Keep `COOKIE_SECURE=true` for hosted traffic. Set `APP_ORIGIN` when serving a custom domain. [Vercel services](https://vercel.com/docs/services) · [Supabase connection strings](https://supabase.com/docs/guides/database/connecting-to-postgres)

Connect the repository to Supabase’s GitHub integration, set the working directory to `.`, and enable production migrations from `main`. This release depends on the migration that adds the nullable `users.order_restrictions` column. The SQL migration sequence and the Alembic upgrade both passed on disposable PostgreSQL databases. A production deployment needs the Supabase migration to finish before the Python services use the new column. [Supabase GitHub integration](https://supabase.com/docs/guides/deployment/branching/github-integration) · [Current migration](supabase/migrations/20261226090000_store_order_restrictions.sql)

### Production grading

Set `EVAL_ENABLED=true` in Vercel **Production** and redeploy after changing it. Run the [MCP quickstart](#grader-and-mcp-quickstart) with the public URL to verify both token issuance and authenticated tool discovery. [Vercel environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables)

### Render and Docker

[render.yaml](render.yaml) defines a Singapore Docker service and managed PostgreSQL. The pre-deploy command runs Alembic and seeds the catalog. [Dockerfile](Dockerfile) packages the React build with FastAPI. Set the provider keys and enable evaluator accounts on environments used for grading.

## Known limits

Saved diet and allergen preferences are enforced in commerce. Chat-stated restrictions use recognized phrases, so some paraphrases do not create a hard restriction. The dry run reproduced this with “I can’t eat peanuts.” Set persistent exclusions in **Profile**. The catalog supplies dish tags and names as the source of allergy information.

The eval report is the grading summary. Its zero-violation count covers the conditions the scorer detects. A CLI exit code of zero indicates that the supplied cases finished scoring. Read the per-case results and supplemental results when reviewing readiness.
