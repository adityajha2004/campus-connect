# Revalidation Test Results

## Scope

This record covers an independent revalidation of remote commit `719f239b45f346ca0d3a0ce12e99a5981b96bfef` on 2026-11-30. It does not replace the PostgreSQL-backed suites that could not run in the available environment.

## Executed successfully

| Command | Result |
|---|---|
| `pnpm install --frozen-lockfile` | Passed. |
| `python -m pip install -r apps/api/requirements-dev.lock.txt` | Dependencies imported successfully afterward. |
| `pnpm test:unit` | Passed: 10 tests, 0 failures. |
| `pnpm lint` | Passed after the local F841 correction. |
| `pnpm typecheck` | Passed: TypeScript workspaces and mypy (38 Python files). |
| `pnpm build` | Next.js admin completed; Expo export did not return a final result in the session. |

## Confirmed remote failure

[GitHub Actions run 46357344634](https://github.com/adityajha2004/campus-connect/actions/runs/46357344634) failed before build or test execution because Ruff reported F841 for the unused `ticket_a` variable in `tests/realtime/test_realtime_outbox.py`.

The local remediation preserves the test's assertion by checking that the returned SSE ticket is truthy. It also provisions PostgreSQL and the required database URL/environment for the downstream CI suites, which the baseline workflow lacked.

## Not run

The integration, concurrency, security, financial, realtime, and E2E suites reset and query PostgreSQL at `localhost:54322` locally. Docker Desktop's engine was unavailable (`//./pipe/dockerDesktopLinuxEngine`), and no alternative PostgreSQL server was installed. These suites must be run after starting Docker Desktop:

```powershell
pnpm infra:db
pnpm test
pnpm test:e2e
```

Use `pnpm build` afterward to obtain the Expo export result.
