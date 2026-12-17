# Market Dashboard

Local-first market monitoring dashboard. Bloomberg morning stack concept built from free data sources.

## Current Runtime

The private runtime is the owner's own server. The `deploy/*.service`, `deploy/*.timer`
and `deploy/setup.sh` files are kept only as VPS rollback artifacts; do not infer the
active scheduler from them. There is no public instance: the one on Render was retired on 2026-12-17.

## Running Locally

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 9215 --reload
```

Local dashboard: http://localhost:9215 (8060 is the live instance)

## Health Check

```bash
curl http://localhost:9215/api/sources
```

This returns source freshness and whether each data source currently has real data.
