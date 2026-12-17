# CLAUDE.md — health-research-agent-api

FastAPI-based multi-project health research agent platform for the University of Vienna Health Research Network. Supports three projects: **vax-study**, **hex_gig**, and **ssc-psych**.

## Commands

### Requirements
```bash
./scripts/generate_requirements.sh           # pin current deps
./scripts/generate_requirements.sh upgrade   # upgrade all deps
./scripts/generate_requirements.sh linux     # Linux-compatible pins
./scripts/generate_requirements.sh linux-upgrade
```

### Dev setup
```bash
./scripts/dev_setup.sh
source .venv/bin/activate
```

### Run
```bash
docker compose up -d                          # recommended
uvicorn api.main:app --reload                 # local without Docker
```

### Load / sync HeX and SSC knowledge
```bash
docker compose run --rm api python -m scripts.sync_hex_gig_knowledge   # local; Azure: job hex-gig-knowledge-sync
docker compose run --rm api python -m scripts.sync_ssc_psych_knowledge # local; Azure: job ssc-psych-knowledge-sync (from Step 9 of #52)
```

### Test
```bash
pytest tests/ -v -m "not integration"   # plain pytest also runs the evals, which call live Azure OpenAI and cost money
```

## Architecture

### Knowledge / RAG
Knowledge ingestion, pgvector layout and the agno v3 hashing gotcha: see `knowledge_base/CLAUDE.md`. HeX and SSC-PSYCH ingestion runs only in their sync jobs (`hex-gig-knowledge-sync`, `ssc-psych-knowledge-sync`), so the API loads no knowledge for them at startup; VAX still loads its own in `load_knowledge()`.

### Budget enforcement
`services/budget_service.py` enforces a daily EUR spend limit per deployment. Timezone is `Europe/Vienna`. Applies to projects with budget env vars configured (HeX-GiG, SSC-PSYCH).

### Public surface
`api/security.py` refuses every request outside `GET /agents`, `POST /agents/{id}/runs`, `/health` and the docs routes. AgentOS mounts a large unauthenticated admin surface (`/sessions`, `/knowledge`, `/metrics`, `/learnings`, `/databases`, …) and these deployments have public ingress with no `OS_SECURITY_KEY`.

It is an **allow-list**, enforced as raw ASGI middleware. Do not turn it back into a prefix deny-list, and do not go back to filtering `app.router.routes`: that earlier approach broke silently when FastAPI 0.141 made `include_router` lazy (routes lost their `.path`, so nothing matched and everything stayed reachable). `tests/api/test_public_surface.py` guards both properties.

### Database
- Lazy initialisation: `get_db_url_cached()` and `_LazySessionLocal` in `db/session.py` defer engine/session creation, so no connection is opened at import time.
- `get_project_db()` in `db/__init__.py` names both `{project}_agentos_sessions` and `{project}_agentos_runs`; Agno auto-provisions those and its own bookkeeping tables in PostgreSQL, all in the `ai` schema.

## Key config & patterns

| Concern | Location |
|---|---|
| Agno DB reset (v3 schema) | `scripts/sql/reset_agno_v3.sql` — run by hand, per database |
| Env files | single `.env` (gitignored, edited directly); `.env.example` documents required keys. Azure Container App env vars are set directly on the resource, independent of any local file |
