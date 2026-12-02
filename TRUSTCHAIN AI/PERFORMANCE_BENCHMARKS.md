# Performance Benchmarks Report (`PERFORMANCE_BENCHMARKS.md`)

**Status**: `Implemented` & `Tested` (in-process reproducible benchmark suite; external multi-user distributed load testing against PostgreSQL/Redis is `Not yet tested`).

## 1. Test Environment
- **App Version**: `0.9.0-phase9`
- **Runtime Environment**: `development` (Heuristic/Rule-Based Fallback mode, no external LLM API calls)
- **Python**: `3.13.14`
- **OS**: `Windows-11-10.0.26300-SP0`
- **Database**: `sqlite` (`trustchain.db`)
- **Timestamp**: `2026-12-01T12:28:23Z`

## 2. Measured Results vs Configurable Thresholds
| Workload | Iterations | Measured Value | Target Threshold | Within Target |
|---|---|---|---|---|
| `claim_extraction_avg` | 5 | `0.01 ms` | `<= 500.0 ms` | Yes |
| `hybrid_retrieval_avg` (10 chunks) | 10 | `14.06 ms` | `<= 500.0 ms` | Yes |
| `nli_verification_avg` | 10 | `0.19 ms` | `<= 500.0 ms` | Yes |
| `db_query_avg` (`SELECT 1`) | 20 | `0.13 ms` | `<= 100.0 ms` | Yes |
| `peak_traced_memory` (`tracemalloc`) | 1 | `0.233 MB` | `<= 256.0 MB` | Yes |

- **Total Benchmark Elapsed Time**: `145.15 ms`
- **Measured Throughput**: `310.02 ops/sec`
- **Estimated LLM Cost (Heuristic Mode)**: `$0.00`
- **Failure Rate**: `0.0%`

## 3. Re-running Benchmarks
- **UI**: Launch Readiness (`/launch-readiness`) -> **Run Benchmarks**
- **API**: `POST /api/performance/run` (supports custom target thresholds in JSON body)
- **Limitation**: Measurements above reflect local heuristic-mode execution on SQLite; live external LLM latency, token cost, and PostgreSQL/Redis multi-worker concurrency must be benchmarked in staging before production cutover.
