# Exception Audit & `SafetyError` Propagation Policy

Every module under `src/` is governed by a fail-closed safety invariant: **`SafetyError` (and its active SSRF subclass `UnsafeRedirectError`) must never be silently swallowed.**

*(Note: After Bottom Pot consolidated onto PostgreSQL-only storage and removed local SQLite operational files, `src/safety/db_safety.py` and `UnsafeDatabasePathError` were retired. The historical Phase 4b audit table below is preserved for context while `SafetyError` / `UnsafeRedirectError` propagation remains enforced across all DB, monitoring, provider, and outbound HTTP boundaries.)*

---

## 1. Current Exception Hierarchy

```
Exception
└── BottomPotError                    (src/core/exceptions.py)
    └── SafetyError                   (src/core/exceptions.py — must never be swallowed)
        └── UnsafeRedirectError       (src/safety/url_safety.py, also subclasses ValueError)
```

### Boundary Handling Rule

- **`SafetyError`:** Must **always** propagate uncaught across `src/` so fail-closed safety violations terminate the operation immediately rather than degrading to an empty result.
- **`UnsafeRedirectError`:** At explicit provider/connector SSRF boundary adapters (`src/providers/*.py` `check_board`, `src/ats/ats_page_enricher.py`, `src/discovery/search_pipeline.py`, `src/discovery/universal_connectors.py`), `except UnsafeRedirectError` **must precede** `except SafetyError: raise` so blocked private/loopback/metadata destinations fail closed into structured results (`FailureKind.UNSAFE_URL`, HTTP `403`, or `None`) without swallowing generic `SafetyError` instances.
- **Database errors on worker leases (`DB_ERRORS` in `src/storage/company_board_registry.py`):** `acquire_lease()` must propagate `DB_ERRORS` rather than returning `False` (`"lease_busy"`), so cron/admin endpoints fail loud with HTTP `503` and CLI workers exit non-zero on PostgreSQL outages.

---

## 2. Specific Silent-Swallowing Bugs Fixed in Phase 4b

| File | Symbol / Site | Prior Bug | Fix Applied |
|---|---|---|---|
| `src/storage/company_board_registry.py` | `search_monitored_jobs` (FTS5 & LIKE fallback) | Caught `Exception` without `except UnsafeDatabasePathError: raise`, silently returning `[]` if an unsafe operational path reached a deferred registry instance | Added `except SafetyError: raise` before narrowed `(sqlite3.Error, OSError, ValueError, TypeError)` handlers |
| `src/storage/company_board_registry.py` | FTS5 table setup & delete helpers | Caught broad `Exception:` around `conn.execute(...)` | Narrowed to `except sqlite3.Error:` (`SafetyError` cannot be trapped) |
| `src/ats/ats_api_client.py` | `enrich_*_board_identity`, `_get_html` | Caught `(CircuitBreakerOpenError, HostRateLimitedError, Exception)` and returned `(None, exc, attempts)` or existing logo without re-raising `SafetyError` / `CancelledError` | Added explicit `except (asyncio.CancelledError, SafetyError): raise` before every catch-all / transport handler |
| `src/providers/recruitee.py` | `parse_and_extract` / identity enrich | Bare `except Exception: pass` around `enrich_recruitee_board_identity` swallowed both `asyncio.CancelledError` and `SafetyError` | Added `except (asyncio.CancelledError, SafetyError): raise` before fallback `pass` |
| `src/providers/*.py` & `detail_hydration.py` | `check_board`, snapshot fetchers, batch hydration | `check_board` and helpers caught broad `Exception` (relying on `classify_exception`) or caught generic network exceptions in `detail_hydration.py` | Re-raises `(asyncio.CancelledError, SafetyError)` inside `detail_hydration.py` and identity enrich helpers; catches `except UnsafeRedirectError` -> `FailureKind.UNSAFE_URL` before `except SafetyError: raise` in every provider `check_board` |
| `src/discovery/search_pipeline.py` | `_run_monitored_store`, `stream_search` task loop, enrichment/probe wrappers | Caught `Exception` around `company_board_registry.search_monitored_jobs` and asyncio task completions, masking `SafetyError` | Added `except (asyncio.CancelledError, SafetyError): raise` on all DB/network/task boundaries while keeping `UnsafeRedirectError` fail-closed |
| `src/core/http_resilience.py` | `throttled_get`, `throttled_stream_bytes`, redirect fetcher | `except Exception:` incremented remote-host circuit breaker failures on local `SafetyError` or task cancellation | Added `except (asyncio.CancelledError, SafetyError): raise` before recording host failure |

---

## 3. Package-by-Package Exception Risk Table (`src/`)

AST scan of all broad `except` handlers (`except:`, `Exception`, `BaseException`, or tuples containing them) across `src/` before vs. after Phase 4b hardening:

| Package | Risk Tier | Before | After | Policy & Disposition |
|---|---|---|---|---|
| `src/safety/` | **Critical** | `1` | `0` | All handlers narrowed (`url_safety.py` `urlsplit` narrowed to `ValueError`); `0` broad handlers allowed. |
| `src/storage/` | **Critical** | `39` | `0` | `cache_store.py` and `company_board_registry.py` narrowed to `(sqlite3.Error, OSError, ValueError, TypeError)` / `(ValueError, TypeError)` (and Postgres equivalents via `db_conn.py`) with explicit `except SafetyError: raise` guards. |
| `src/monitoring/` | **Critical** | `25` | `2` | `cache_repair/engine.py` + 4 strategies have `0` broad handlers. Remaining handlers in `board_monitor.py` (`check_single_board`, `run_loop`) are annotated `# broad-except-ok:` and preceded by `except SafetyError: raise`. |
| `src/providers/` | **High** | `28` | `12` | Pure JSON/XML/float/URL parse handlers narrowed. Remaining network/enrichment/adapter boundaries across all provider modules (`ashby.py`, `greenhouse.py`, `lever.py`, `workable.py`, `recruitee.py`, `smartrecruiters.py`, `teamtailor.py`, `personio.py`, `pinpoint.py`, `detail_hydration.py`) catch `UnsafeRedirectError` explicitly (fail closed) and re-raise `(asyncio.CancelledError, SafetyError)`. |
| `src/ats/` | **High** | `54` | `47` | `ats_api_client.py`, `direct_board_router.py`, and `ats_page_enricher.py` protect `SafetyError` with explicit re-raises; pure URL/JSON parse blocks narrowed; `ats_url_parser.py` is pure URL parsing with no DB/network I/O. |
| `src/discovery/` | **High** | `27` | `19` | `search_pipeline.py` and `nigerian_scrapers.py` protect `SafetyError` on every DB/network/task boundary; pure URL/JSON-LD/CF-email parse blocks narrowed. |
| `src/core/` | **Medium** | `6` | `3` | `http_resilience.py` re-raises `(asyncio.CancelledError, SafetyError)` before recording failure; `retry.py` and header/URL helpers narrowed to `0`. |
| `src/api/` | **Medium** | `2` | `2` | `main.py` SSE `/search` generator re-raises `SafetyError` explicitly; `auth.py` validates stateless HMAC/JSON session tokens without DB/network I/O. |
| `src/extraction/` | **Low** | `12` | `9` | `logo_extractor.py` narrowed; remaining broad handlers across `confidence_policy.py`, `extraction_outcome.py`, `field_normalizer.py`, `salary_parser.py`, and `url_normalizer.py` are pure string/numeric parsers with no DB/network I/O. |
| **Total (`src/`)** | — | **`194`** | **`94`** | **Every critical/high DB & network path propagates `SafetyError`; zero grandfathered safety exemptions remain.** |

Verify current `After` counts directly with a read-only AST scan across `src/`:

```powershell
python -c "import ast, pathlib; counts={d.name: 0 for d in pathlib.Path('src').iterdir() if d.is_dir()}; [counts.__setitem__(p.parts[1], counts[p.parts[1]]+1) for p in pathlib.Path('src').rglob('*.py') for n in ast.walk(ast.parse(p.read_text('utf-8'))) if isinstance(n, ast.ExceptHandler) and (n.type is None or (isinstance(n.type, ast.Name) and n.type.id in ('Exception','BaseException')) or (isinstance(n.type, ast.Tuple) and any(isinstance(e, ast.Name) and e.id in ('Exception','BaseException') for e in n.type.elts)))]; print(counts, 'TOTAL=', sum(counts.values()))"
```

---

## 4. Automated Verification

- **`tests/test_core_invariants.py` (`test_ssrf_url_guard_blocks_internal_and_non_https_targets`):** Verifies fail-closed SSRF / `UnsafeRedirectError` behavior on private, loopback, and non-HTTPS URLs.
- **`tests/test_egress_and_reliability.py` (`test_acquire_lease_fails_loud_on_db_error_and_cron_returns_503`):** Verifies `acquire_lease()` propagates PostgreSQL `DB_ERRORS` loudly and cron routes return HTTP `503` instead of silent `"lease_busy"` `200 OK`.
- **Ruff & static verification:** Run `python -m ruff check src/ tests/ scripts/` and `python -m pytest -v` (against `TEST_DATABASE_URL`) on every PR.
