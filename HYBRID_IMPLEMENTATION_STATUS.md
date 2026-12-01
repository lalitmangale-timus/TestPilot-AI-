# Hybrid CPU/GPU + 10,000-test upgrade: status

Branch `feature/hybrid-10000` (checkpoint commit `9df5072` = UX work before this upgrade).
Labels: **verified** (automated test or measured run), **implemented/unverified**, **pending**.

## Changed files
- Backend: `app/services/jobs.py` (new durable queue), `app/services/hardware.py` (new telemetry), `app/workers/pipeline.py` (checkpointed run loop, job drains, budgets, pause/resume), `app/agents/{agents,providers}.py` (AI slot, cache, CPU/GPU mode, OOM fallback, offload), `app/testing/generator.py`, `app/crawler/{crawler,normalize}.py`, `app/schemas/assessment.py`, `app/services/{runs,run_outcome}.py`, `app/api/v1/{projects,cases}.py`, `app/reporting/builder.py`, `app/core/config.py`, `app/main.py`, `app/models/__init__.py`
- Migration: `migrations/versions/20261203_b7e2d9c41a05_durable_run_jobs.py` (`run_jobs`, `ai_cache`, `runs.pause_requested`)
- Frontend: `components/HardwarePanel.tsx` (new), `pages/NewAssessment.tsx` (modes, preflight, budgets), `pages/LiveExecution.tsx` (pause/resume, queue, hardware strip), `pages/Results.tsx`, `pages/Functional.tsx` (server paging), `pages/SettingsPage.tsx` (AI & Hardware tab)
- Tests: `tests/test_scale_jobs.py`, `tests/test_resume.py`, `tests/test_hybrid_ai.py`; `scripts/benchmark_hybrid.py`
- Dependency: `psutil==7.2.2` (requirements.txt / requirements.lock)

## Status matrix
| Requirement | Status | Evidence |
|---|---|---|
| Unique cases 1..10,000; 10,001 rejected; durations >1 h need long-running | verified | test_scale_jobs boundary tests |
| Legacy hard caps raised (pages 5000, depth 10, 72 h) and clamps reported in preflight, not silent | verified (API) | preflight `checks` |
| Generator: max_cases ceiling, priority-kept truncation, scenario dedup, per-URL-pattern cap, no padding | verified | test_generator_* (3,001 synthetic pages) |
| Bulk case persistence in 500-row chunks (no per-case table scans) | verified | pipeline fixture tests |
| Durable jobs: idempotent enqueue, transactional claim, leases, heartbeat, stale-lease recovery, backoff retry for infra only, cancel | verified | test_stale_lease_recovery_retry_backoff_and_cancel |
| 10,000 synthetic jobs through persistence + queue, no loss/duplicates | verified (synthetic) | 10k claim+complete, 4 threads, SQLite: ~63 jobs/s (queue overhead only, not browser throughput) |
| Exactly-once terminal outcome (result + observations + job state in one transaction) | verified | test_resume (both scenarios) |
| Pause -> resume completes without redoing discovery or finished tests (real browser) | verified | test_pause_then_resume_completes_without_redoing_work |
| Worker crash -> interrupted -> resume, no duplicates (real browser) | verified | test_worker_crash_recovery_then_resume |
| Separate budgets: overall/attempt, crawl, test, audit, per-test, per-AI-request; audits run alongside tests | implemented; overall+per-test verified via existing suites | budget-expiry -> partial verified by run_outcome tests; per-stage budgets unverified end-to-end |
| CPU/RAM backpressure, per-origin spacing, bounded browser workers (no task per execution) | implemented/unverified under load | |
| Crawler traps: URL-pattern cap, pagination > 50, duplicate content; counts reported | implemented; existing crawl tests pass | no dedicated trap fixture yet |
| Hardware telemetry: psutil, nvidia-smi (system-wide), Ollama /api/ps offload; unknown = n/a | verified (mocked + live endpoint) | test_hybrid_ai; RTX 5070 8 GB detected live |
| AI: single worker, cache, CPU mode, GPU OOM -> CPU retry, GPU-only explicit fallback, invalid output fallback | verified (mocked) | test_hybrid_ai |
| CPU vs GPU benchmark with real qwen3.5:9b | see below | scripts/benchmark_hybrid.py |
| UI: modes, preflight, budgets, pause/resume, queue, hardware strip + Settings tab, paged executions | build verified; browser e2e see below | |
| Full 10,000-case real-browser run | **pending** | not run: the local fixture has ~13 pages, so 10,000 meaningful cases do not exist; no external site tested |

## Benchmark (real hardware)
_pending: filled from test-results/benchmark/hybrid_benchmark.json_

## Next step
Run `scripts\benchmark_hybrid.py` on a larger authorized staging site for a full-scale browser benchmark (needs approval and a target).
