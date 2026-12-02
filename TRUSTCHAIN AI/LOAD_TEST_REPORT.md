# Load & Performance Test Report (`LOAD_TEST_REPORT.md`)

**Status**: `Implemented` & `Tested locally` across `1`, `5`, `10`, and `25` concurrent users executing real end-to-end audit pipelines (`GET /api/dashboard` → `POST /api/audits/upload` → `POST /api/audits/{id}/start` → pipeline completion → `GET /results` → `GET /export/pdf`).

## 1. Environment Metadata
- **App Version**: `0.9.0-phase9` (`ENVIRONMENT=development`)
- **Python**: `3.13.14` | **OS**: `Windows-11-10.0.26300-SP0`
- **Database**: `sqlite` (`trustchain.db`, WAL mode enabled, `DB_POOL_SIZE=20`, `DB_MAX_OVERFLOW=30`)
- **Worker Mode**: `local_asyncio_worker`
- **AI Mode**: `heuristic_fallback` (no live external LLM API calls)
- **Execution Timestamp**: `2026-12-01T14:43:47Z`

## 2. Measured End-to-End Workload Results
| Concurrent Users | Total Workflows | HTTP Ops | Wall Duration (s) | RPS | Worker Throughput (audits/s) | p50 (ms) | p95 (ms) | p99 (ms) | Avg Queue/Proc (ms) | Error % |
|---|---|---|---|---|---|---|---|---|---|---|
| `1` | 1 | 5 | 1.441 | 3.47 | 0.69 | 1440.49 | 1440.49 | 1440.49 | 1013.82 | 0.0% |
| `5` | 5 | 25 | 3.571 | 7.00 | 1.40 | 3288.08 | 3405.31 | 3405.31 | 1638.90 | 0.0% |
| `10` | 10 | 50 | 7.342 | 6.81 | 1.36 | 6548.21 | 7315.30 | 7315.30 | 3317.02 | 0.0% |
| `25` | 25 | 125 | 17.340 | 7.21 | 1.44 | 14877.73 | 17231.26 | 17314.86 | 6856.88 | 0.0% |

- **Total Suite Duration**: `29.961s` | **CPU Time**: `28.781s` | **Peak Traced Memory**: `16.331 MB`
- **Hardening Fix Discovered**: Initial 25-user run hit SQLAlchemy `QueuePool` timeout (`size 5 overflow 10`); fixed by enabling `DB_POOL_SIZE=20`, `DB_MAX_OVERFLOW=30`, and SQLite `WAL` mode in `backend/app/database/session.py`, eliminating errors at 25 concurrent users.
- **Limitation**: Live PostgreSQL, Redis multi-worker, and external LLM API concurrency remain `Not tested` locally.
