# Pharmacy Supply Agent: web app

Next.js (App Router, TypeScript strict), Tailwind v4, shadcn/ui on Base UI, Recharts,
TanStack Query and a client generated from the backend's OpenAPI schema.

## Run it

```sh
# backend first (from the repo root): database, migrations, demo data, API on 8077
docker compose up -d db
make migrate seed
uv run --directory backend uvicorn app.main:app --port 8077
uv run --directory backend python -m app.worker      # jobs (plans, RFQs, sends)

# then the web app
cd frontend
cp .env.example .env.local     # API_BASE_URL defaults to http://localhost:8077
npm install
npm run dev                    # http://localhost:3077
```

Sign in with a demo user from the root `.env.example` (the owner sees everything;
branch staff are locked to their branch). If the dashboard has no plan yet, run one
from the buying-plan page.

The browser only ever calls its own origin: `next.config.ts` rewrites `/api/*` and
`/healthz` to `API_BASE_URL`, so the session cookie stays same-origin.

## Scripts

| Script | What it does |
| --- | --- |
| `npm run dev` / `start` | Dev / production server on port 3077 |
| `npm run lint`, `typecheck`, `build` | The checks; all three must be green |
| `npm run gen:api` | Regenerate `src/lib/api/schema.d.ts` from a running backend (`OPENAPI_URL`, default `http://localhost:8077/openapi.json`) |
| `npm run gen:api:offline` | The same, importing the FastAPI app from `../backend` (no server needed) |
| `npm run smoke -- --email … --password … [--order id] [--supplier id]` | Headless Chrome visits every route at 390 px and 1440 px, light and dark, signed in; fails on console errors, page errors, horizontal overflow or a missing heading. Screenshots go to `smoke-output/` |

## Layout

- `src/app/login`: sign-in.
- `src/app/(app)/…`: the signed-in pages, one folder per route, with the shell in `components/shell`.
- `src/lib/api`: the generated client (`client.ts`), type aliases, TanStack Query hooks (`queries.ts`) and mappers from API shapes to view models.
- `src/lib/format.ts`: money is integer santim from the API and shown in ETB; every date is in Africa/Addis_Ababa.
- `src/lib/status.ts`: the one vocabulary of statuses, labels and tones.
- `src/components`: KPI cards, data table, status badges, action cards, timeline, email thread, chat, states, and `charts/`.
- `/styleguide`: every component with seeded sample data. It is available in dev, and in production only with `NEXT_PUBLIC_ENABLE_STYLEGUIDE=1`.

## What is wired

The following pages run against `/api/v1`:
- sign-in;
- dashboard;
- approvals;
- buying plan, including what-if and explain;
- orders and order detail;
- suppliers;
- chat;
- audit log;
- settings;
- inventory (filters, paging) and the product view with its demand forecast;
- receiving, expiry and recalls, and the backtest.

The chat page reads `POST /api/v1/chat/stream` and falls back to the whole-answer endpoint.
