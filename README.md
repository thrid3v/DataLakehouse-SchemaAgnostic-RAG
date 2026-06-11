# RetailNexus

A retail data lakehouse with an AI analyst that actually adapts to whatever data you throw at it.

You upload a CSV — a Kaggle export, a messy POS dump, whatever — and RetailNexus runs it through a medallion pipeline (Bronze → Silver → Gold), builds a star schema, and gives you a dashboard plus a natural-language analyst on top. No column wrangling in code, no schema migrations. The interesting part is that it's *genuinely* schema-agnostic: columns it doesn't recognise aren't thrown away, they're carried all the way through to the warehouse and become queryable.

Built with Python, DuckDB, FastAPI, React and TypeScript.

---

## What makes it different

Most "upload your data" tools map your columns onto a fixed schema and quietly drop everything that doesn't fit. RetailNexus keeps it all. The upload count is not restricted to one hence if your company maintains seperate records for customers, products, logistics etc. You can upload all of them seperately and RetailNexus can map them to a single star schema that is easily queryable.  

Say you upload a transactions file that — alongside the usual `transaction_id`, `amount`, `user_id` — also has `loyalty_tier`, `weather_condition`, and `demand_forecast`. Those last three don't belong to any predefined table. Instead of discarding them, the pipeline infers their types and passes them straight through Bronze → Silver → Gold. The AI analyst introspects the live warehouse at query time, so the moment they land you can ask:

> *"What's the average amount by loyalty_tier?"*

…and it writes the SQL against a column that didn't exist in any schema definition. That's what "schema-agnostic" means here — not just *tolerant* of unknown columns, but able to analyse them.

A few principles that fall out of that:

- **No fabricated data.** If a row is missing a foreign key (no customer, no store), it isn't collapsed into a fake "U001" mega-record that poisons every aggregate. It resolves to an explicit *unknown* sentinel, and the data-quality panel reports the gap honestly.
- **Config over code.** The active vertical (general retail, bakery, clothing) and all the tunable business rules — delivery SLA bands, the new-vs-returning window, low-stock threshold, supported time granularities — live in one JSON file. Switching verticals is a one-line change with zero Python edits.
- **The AI prompt is generated, not hardcoded.** Table names, join keys, even the worked example in the system prompt are derived from the live schema. Nothing is pinned to a specific machine path or column layout.

---

## Features

- **Upload anything** — CSV, TSV, Excel, Parquet, or JSON. The app scans the headers, suggests a column mapping, and runs the whole pipeline for you.
- **Medallion ETL on DuckDB** — Bronze (raw, append-only CSV) → Silver (cleaned, deduplicated, type-cast Parquet) → Gold (star schema). Mismatched schemas across files are merged with DuckDB's `union_by_name`.
- **Star schema with SCD Type 2** — `fact_transactions`, `fact_inventory`, `fact_shipments` plus `dim_users` (with slowly-changing-dimension history), `dim_products`, `dim_stores`, `dim_dates`.
- **AI Analyst (Text-to-SQL)** — ask in plain English; it sends the runtime schema to an LLM (OpenAI *or* Gemini), generates DuckDB SQL, and runs it against Gold. Optional RAG via ChromaDB sharpens the SQL and degrades gracefully if it isn't installed.
- **Dashboard** — sales, inventory & ops, customer intelligence, logistics, and data-quality views, with skeleton loaders, real error states, and a responsive layout. Built on Shadcn/UI + Recharts.
- **Honest pipeline** — every stage reports what it built, skipped, or failed; fact tables are written atomically (temp-file + rename) so the API never reads a half-written file.
- **Role-based access** — admin vs. customer, enforced through the `X-User-Role` header. Uploads, pipeline runs, and resets are admin-only.

---

## How the data flows

```
data/raw/*.csv   →   data/silver/*.parquet   →   data/gold/*.parquet
   Bronze                  Silver                       Gold
 timestamped,          cleaned, deduped,           star schema:
 append-only           type-cast, all              facts + dimensions
                       columns preserved
```

- **Bronze** (`data/raw/`) — timestamped CSVs written from uploads. Never overwritten.
- **Silver** (`data/silver/`) — cleaned and deduplicated Parquet. Canonical columns are normalised (a `pastry_name` or `item_name` becomes `product_name`, dates get parsed, amounts get derived from `price × quantity` when needed), and every *other* column rides along with its inferred type.
- **Gold** (`data/gold/`) — the queryable star schema. Facts carry their measures, dimension keys, *and* the passed-through columns; the AI analyst discovers the lot at runtime.

Switch verticals by editing `active_context` in `config/business_contexts.json` (or the **Context Switch** action in the admin UI). Bakery and clothing write to their own Gold directories so datasets don't collide.

---

## Tech stack

| Layer          | Technology |
|----------------|------------|
| ETL & storage  | Python, DuckDB, Parquet |
| Backend        | FastAPI, Uvicorn |
| Frontend       | React 18, TypeScript, Vite, Shadcn/UI, Tailwind CSS, Recharts, TanStack Query |
| AI Analyst     | OpenAI or Gemini (Text-to-SQL), ChromaDB + sentence-transformers (optional RAG) |

---

## Quick start

You'll need Python 3.9+ and Node 16+.

```bash
git clone https://github.com/thrid3v/DataLakehouse-SchemaAgnostic-RAG.git
cd RetailNexus
```

**Backend**

```bash
pip install -r requirements.txt
```

The AI Analyst needs an LLM key. Copy `.env.example` to `.env` and set one of:

```env
OPENAI_API_KEY=sk-proj-your-key-here
# or
GEMINI_API_KEY=your-gemini-key-here
```

(Everything else works without a key — you just won't get the natural-language analyst.)

**Frontend**

```bash
cd frontend
npm install
cd ..
```

**Run it**

Start the backend — `orchestrator.py` brings up the API and runs one pipeline cycle:

```bash
python src/orchestrator.py
```

…or just the API with hot reload:

```bash
python -m uvicorn api.main:app --reload --port 8000
```

Then the frontend, in a second terminal:

```bash
cd frontend
npm run dev
```

Open **http://localhost:5173**. Log in as **Admin** for the full experience (uploads, pipeline, reset, every tab) or **Customer** for analytics and the AI Analyst.

- Interactive API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/api/health

---

## Using it

The quickest path is the **Upload** panel in the dashboard (admin only): drop a file, confirm the auto-detected mapping, and the pipeline runs end-to-end. Then head to the **AI Analyst** tab and start asking questions.

Prefer the command line?

```bash
# Load a local / Kaggle CSV
python src/ingestion/kaggle_ingestion.py --csv-file path/to/dataset.csv

# Run the full Bronze → Silver → Gold pipeline
python src/transformation/pipeline.py

# …or one stage at a time
python src/transformation/cleaner.py        # Bronze → Silver
python src/transformation/scd_logic.py      # SCD Type 2 for dim_users
python src/transformation/star_schema.py    # Silver → Gold

# Sanity-check the Gold layer
python src/analytics/kpi_queries.py

# Ask the analyst a question straight from the CLI
python src/analytics/nl_query.py "average amount by category"
```

Frontend scripts:

```bash
cd frontend
npm run dev     # dev server at http://localhost:5173
npm run build   # production build to dist/
npm run lint    # ESLint
npm test        # Vitest
```

---

## API at a glance

Role travels in the `X-User-Role` header (`admin` or `customer`). Full interactive reference at `/docs`.

| Group        | Endpoints |
|--------------|-----------|
| Analytics    | `/api/kpis`, `/api/revenue/timeseries`, `/api/sales/city`, `/api/products/top`, `/api/clv`, `/api/basket`, `/api/customers/segmentation`, `/api/inventory/turnover`, `/api/trends/seasonal`, `/api/delivery/metrics` |
| Data quality | `/api/data-quality/kpis`, `/api/data-quality/trend`, `/api/data-quality/checks` |
| Platform     | `/api/platform/stats`, `/api/context/rules`, `/api/health` |
| Upload       | `/api/upload/scan`, `/api/upload/process` *(admin)* |
| Pipeline     | `/api/pipeline/run`, `/api/data/reset` *(admin)* |
| AI Analyst   | `/api/ask`, `/api/chat/ask` *(needs an LLM key)* |
| Context      | `/api/context/current`, `/api/context/list`, `/api/context/switch` *(admin)* |

---

## Project layout

```text
.
├── api/
│   ├── main.py               # All endpoints + role-based auth
│   └── context_manager.py    # Reads/writes business_contexts.json
├── config/
│   └── business_contexts.json  # Active vertical, table schemas, business rules
├── src/
│   ├── ingestion/            # Kaggle/CSV loaders, schema detection, field generation
│   ├── transformation/       # cleaner → scd_logic → star_schema (+ pipeline orchestrator)
│   ├── analytics/            # KPI queries, Text-to-SQL, schema inspector, RAG vector store
│   └── utils/                # Logging, retry helpers
├── scripts/
│   └── init_rag.py           # One-time RAG vector-store setup
├── frontend/
│   └── src/
│       ├── components/       # Shadcn/UI components + dashboard tabs
│       ├── pages/            # Landing, Login, Dashboard, AskAnalyst
│       └── data/             # API client
└── requirements.txt
```

`data/`, `logs/`, and `node_modules/` are generated at runtime and git-ignored.

---

## The AI Analyst, in a bit more detail

Set `OPENAI_API_KEY` or `GEMINI_API_KEY` in `.env` and restart the backend. At query time the analyst:

1. Introspects the live Gold schema — every table, column, and type, including the ones passed through from your upload.
2. Builds a system prompt with join guidance derived from the actual key columns (no hardcoded relationships).
3. Asks the LLM for a `SELECT`-only DuckDB query, validates it, and runs it against a snapshot of the warehouse.

To preload RAG examples for sharper SQL (optional):

```bash
python scripts/init_rag.py
```

---

## Troubleshooting

- **Frontend can't reach the API** — make sure the backend is up on port 8000; the Vite dev server proxies `/api` there.
- **Empty dashboard** — upload a dataset, or run `python src/transformation/pipeline.py` to (re)build Gold.
- **AI Analyst errors** — check that `OPENAI_API_KEY` or `GEMINI_API_KEY` is set in `.env`, then restart the backend.
- **Want a clean slate** — use the admin **Reset** action, or clear `data/raw/`, `data/silver/`, and `data/gold/` and re-run the pipeline.
- **Low consistency score in Data Quality** — that's usually honest reporting, not a bug: it means a chunk of your rows don't resolve to a matching dimension (e.g. transactions with no customer record), rather than the gaps being papered over with fake keys.
