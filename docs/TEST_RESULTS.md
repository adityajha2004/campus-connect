# Revalidation Test Results

## Scope

This record covers an independent revalidation of remote commit `719f239b45f346ca0d3a0ce12e99a5981b96bfef` and the delivered remediation through `033523dc86e9b3d807dc19ada066ab7cee9774ed` on 2026-11-30.

## Executed successfully

| Command | Result |
|---|---|
| `pnpm install --frozen-lockfile` | Passed. |
| `python -m pip install -r apps/api/requirements-dev.lock.txt` | Dependencies imported successfully afterward. |
| `pnpm test:unit` | Passed: 10 tests, 0 failures. |
| `pnpm lint` | Passed after the local F841 correction. |
| `pnpm typecheck` | Passed: TypeScript workspaces and mypy (38 Python files). |
| Direct state-machine probe | Passed: `CONFIRMED → REFUNDED` is allowed for no-fault settlement. |

## CI remediation and verification

[GitHub Actions run 46357344634](https://github.com/adityajha2004/campus-connect/actions/runs/46357344634) initially failed before build or test execution because Ruff reported F841 for the unused `ticket_a` variable in `tests/realtime/test_realtime_outbox.py`.

The remediation preserves the test's assertion by checking that the returned SSE ticket is truthy. It also provisions PostgreSQL and the required database URL/environment for the downstream CI suites, which the baseline workflow lacked. The first database-backed run then exposed an illegal `CONFIRMED → REFUNDED` state transition in Scenario D; the state machine and E2E assertions were corrected.

[GitHub Actions run 46359828739](https://github.com/adityajha2004/campus-connect/actions/runs/46359828739) passed the locked installs, lint, typechecking, Next.js and Expo web builds, all configured PostgreSQL suites, and the two-user API E2E workflow in 2m02s.

## Not run

The local Docker Desktop engine was unavailable (`//./pipe/dockerDesktopLinuxEngine`), so the PostgreSQL suites were not rerun from this workstation. They were run successfully by GitHub Actions. To repeat them locally after starting Docker Desktop:

```powershell
pnpm infra:db
pnpm test
pnpm test:e2e
```

Use `pnpm build` afterward to repeat the web builds locally.
