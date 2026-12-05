#!/usr/bin/env python3
"""
CampusConnect PostgreSQL Performance Benchmark.

Seeds 100, 1,000 and 10,000 synthetic verified students (plus open tasks, skills and
reputation rows) into a disposable local PostgreSQL database using set-based SQL, then
measures real p50/p95/p99 latency, throughput and error rate for the hot read paths
through the full FastAPI stack (auth, visibility, matching, serialization).

Usage: DATABASE_URL=postgresql://...@localhost:5432/postgres pnpm benchmark
Refuses to run against non-local databases (it resets the schema).
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from typing import Any, Callable, Dict, List

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DEMO_MODE", "true")
os.environ.setdefault("ALLOW_SYNTHETIC_VERIFICATION", "true")
os.environ.setdefault("DEMO_ADMIN_PASSWORD", "AdminDemo123!")
os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:54322/postgres")
os.environ.setdefault("RATE_LIMIT_API_PER_MIN", "1000000")

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../apps/api"))
sys.path.insert(0, API_DIR)

from fastapi.testclient import TestClient  # noqa: E402

from app.core.logging import RATE_LIMITER  # noqa: E402
from app.core.security import create_jwt  # noqa: E402
from app.database import db  # noqa: E402
from app.database.migrations import reset_local_database  # noqa: E402
from app.main import app  # noqa: E402

COLLEGES = [
    ("11111111-1111-4111-8111-111111111101", 28.6139, 77.2090, "NB-LIB"),
    ("11111111-1111-4111-8111-111111111102", 28.6310, 77.2210, "RV-DES"),
    ("11111111-1111-4111-8111-111111111103", 12.9716, 77.5946, "CW-SCI"),
]
SKILLS = ["python", "calculus", "react", "figma", "video", "dsa", "sql", "writing", "java", "design"]
WORDS = ["algebra", "calculus", "python", "poster", "essay", "react", "figma", "statistics", "physics", "video"]


def percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * pct
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def seed(n_users: int) -> Dict[str, Any]:
    """Set-based synthetic seed (seconds even at 10k users)."""
    reset_local_database()
    n_tasks = max(50, n_users // 2)
    cols = COLLEGES
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO profiles (id, email, password_hash, display_name, college_id, role, verification_status,
                                  availability_status, synthetic_zone_code, synthetic_lat, synthetic_lng, token_version)
            SELECT md5('bench-user-' || g)::uuid,
                   'bench_' || g || '@bench.local',
                   NULL,
                   'Bench Student ' || g,
                   (ARRAY[%s, %s, %s]::uuid[])[1 + (g %% 3)],
                   'STUDENT', 'VERIFIED', 'AVAILABLE',
                   (ARRAY[%s, %s, %s])[1 + (g %% 3)],
                   (ARRAY[%s, %s, %s]::float8[])[1 + (g %% 3)] + ((g %% 100) - 50) / 10000.0,
                   (ARRAY[%s, %s, %s]::float8[])[1 + (g %% 3)] + ((g %% 77) - 38) / 10000.0,
                   1
            FROM generate_series(1, %s) AS g
            """,
            (
                *[c[0] for c in cols], *[c[3] for c in cols], *[c[1] for c in cols], *[c[2] for c in cols], n_users,
            ),
        )
        conn.execute(
            """
            INSERT INTO user_skills (user_id, skill)
            SELECT md5('bench-user-' || g)::uuid, s
            FROM generate_series(1, %s) AS g,
                 LATERAL (SELECT (%s::text[])[1 + ((g + k) %% 10)] AS s FROM generate_series(0, 1) AS k) sk
            ON CONFLICT DO NOTHING
            """,
            (n_users, SKILLS),
        )
        conn.execute(
            """
            INSERT INTO user_preferences (user_id, preferred_category_ids)
            SELECT md5('bench-user-' || g)::uuid,
                   ARRAY[('22222222-2222-4222-8222-2222222222' || lpad((1 + g %% 14)::text, 2, '0'))::uuid]
            FROM generate_series(1, %s) AS g
            """,
            (n_users,),
        )
        conn.execute(
            """
            INSERT INTO provider_category_statistics
              (provider_id, category_id, avg_rating, bayesian_rating, review_count, completed_order_count, completion_reliability)
            SELECT md5('bench-user-' || g)::uuid,
                   ('22222222-2222-4222-8222-2222222222' || lpad((1 + g %% 14)::text, 2, '0'))::uuid,
                   3.5 + (g %% 15) / 10.0,
                   (((g %% 30) * (3.5 + (g %% 15) / 10.0)) + 21) / ((g %% 30) + 5),
                   g %% 30, g %% 30, ((g %% 30) + 4.0) / ((g %% 30) + 5.0)
            FROM generate_series(1, %s) AS g
            """,
            (n_users,),
        )
        conn.execute(
            """
            INSERT INTO tasks (id, requester_id, category_id, college_id, title, description, initial_price_paise,
                               current_price_paise, price_version, preferred_start_at, estimated_duration_minutes,
                               completion_deadline_at, expires_at, service_mode, visibility_scope, synthetic_zone_code,
                               synthetic_lat, synthetic_lng, status)
            SELECT md5('bench-task-' || g)::uuid,
                   md5('bench-user-' || (1 + (g %% %s)))::uuid,
                   '22222222-2222-4222-8222-222222222201'::uuid,
                   (ARRAY[%s, %s, %s]::uuid[])[1 + ((1 + (g %% %s)) %% 3)],
                   'Bench ' || (%s::text[])[1 + (g %% 10)] || ' request #' || g,
                   'Synthetic benchmark description about ' || (%s::text[])[1 + ((g * 7) %% 10)] || ' and more.',
                   10000 + (g %% 10) * 1000, 10000 + (g %% 10) * 1000, 1,
                   NOW() + INTERVAL '3 hours' + (g %% 48) * INTERVAL '1 hour', 60,
                   NOW() + INTERVAL '4 days', NOW() + INTERVAL '2 days',
                   'REMOTE', 'SAME_COLLEGE', 'NB-LIB', 28.6139, 77.2090, 'OPEN'
            FROM generate_series(1, %s) AS g
            """,
            (n_users, *[c[0] for c in cols], n_users, WORDS, WORDS, n_tasks),
        )
        conn.execute(
            """
            INSERT INTO task_required_skills (task_id, skill)
            SELECT md5('bench-task-' || g)::uuid, (%s::text[])[1 + (g %% 10)]
            FROM generate_series(1, %s) AS g
            """,
            (SKILLS, n_tasks),
        )
        conn.execute("ANALYZE")
        # bench-task-1 is owned by bench-user-2 (college index 2); bench-user-5 shares that college.
        ids = conn.execute(
            "SELECT md5('bench-user-2')::uuid AS requester, md5('bench-user-5')::uuid AS provider, "
            "md5('bench-task-1')::uuid AS task"
        ).fetchone()
    assert ids is not None
    return {"requester": str(ids["requester"]), "provider": str(ids["provider"]), "task": str(ids["task"]), "tasks": n_tasks}


def measure(fn: Callable[[], bool], iterations: int) -> Dict[str, float]:
    latencies: List[float] = []
    errors = 0
    fn()  # warm-up (plan cache, pool)
    t0_all = time.perf_counter()
    for _ in range(iterations):
        t0 = time.perf_counter()
        ok = fn()
        latencies.append((time.perf_counter() - t0) * 1000.0)
        if not ok:
            errors += 1
    total = time.perf_counter() - t0_all
    latencies.sort()
    return {
        "median_ms": round(statistics.median(latencies), 2),
        "p95_ms": round(percentile(latencies, 0.95), 2),
        "p99_ms": round(percentile(latencies, 0.99), 2),
        "rps": round(iterations / max(total, 1e-6), 1),
        "error_rate": round(errors / iterations, 4),
    }


def main() -> None:
    url = os.environ["DATABASE_URL"]
    if not any(h in url for h in ("@localhost", "@127.0.0.1", "@postgres:")):
        raise SystemExit("Refusing to benchmark against a non-local DATABASE_URL (schema is reset).")
    report: Dict[str, Any] = {"engine": "postgresql", "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    for scale in (100, 1000, 10000):
        RATE_LIMITER.clear()
        db.reset_pool()
        ids = seed(scale)
        tok = lambda uid: {"Authorization": "Bearer " + create_jwt({"sub": uid, "role": "STUDENT", "tv": 1})}  # noqa: E731
        hdr_prov, hdr_req = tok(ids["provider"]), tok(ids["requester"])
        with TestClient(app) as client:
            ok = lambda r: r.status_code == 200  # noqa: E731
            res = {
                "marketplace_feed": measure(lambda: ok(client.get("/api/v1/matching/feed?limit=20", headers=hdr_prov)), 25),
                "feed_search_fts": measure(
                    lambda: ok(client.get("/api/v1/matching/feed?q=calculus&sort=relevance&limit=20", headers=hdr_prov)), 25
                ),
                "feed_price_sort": measure(
                    lambda: ok(client.get("/api/v1/matching/feed?sort=highest_price&limit=20", headers=hdr_prov)), 25
                ),
                "provider_recommendations": measure(
                    lambda: ok(client.get(f"/api/v1/matching/tasks/{ids['task']}/providers?limit=20", headers=hdr_req)), 25
                ),
                "category_reputation_lookup": measure(
                    lambda: ok(client.get(f"/api/v1/users/{ids['provider']}/reputation", headers=hdr_req)), 30
                ),
                "task_details": measure(lambda: ok(client.get(f"/api/v1/tasks/{ids['task']}", headers=hdr_req)), 30),
            }
        report[f"{scale}_users"] = {"tasks": ids["tasks"], **res}
        print(f"\n=== Benchmark @ {scale:,} synthetic users / {ids['tasks']:,} open tasks (PostgreSQL) ===")
        for op, st in res.items():
            print(
                f"  {op:28s} median={st['median_ms']:7.2f}ms  p95={st['p95_ms']:7.2f}ms  "
                f"p99={st['p99_ms']:7.2f}ms  rps={st['rps']:7.1f}  err={st['error_rate']}"
            )
            if st["error_rate"] > 0:
                raise SystemExit(f"Benchmark operation {op} returned errors at scale {scale}")

    out = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../docs/benchmark_results.json"))
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(f"\nSaved measured results to {out}")


if __name__ == "__main__":
    main()
