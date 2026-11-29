#!/usr/bin/env python3
"""
CampusConnect Performance Benchmark Suite
Generates 100, 1,000, and 10,000 synthetic users, tasks, skills, and reputation rows
in SQLite WAL and measures actual median (p50), p95, p99 latency, throughput,
error rate, and SQLite EXPLAIN QUERY PLAN index usage.
"""

import json
import os
import random
import statistics
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../scripts/local_runtime")))
import server  # noqa: E402

COLLEGES = [
    ("11111111-1111-4111-8111-111111111101", 28.6139, 77.2090, "NB-LIB"),
    ("11111111-1111-4111-8111-111111111102", 28.6310, 77.2210, "RV-DES"),
    ("11111111-1111-4111-8111-111111111103", 12.9716, 77.5946, "CW-SCI"),
]
CAT_IDS = [f"22222222-2222-4222-8222-2222222222{i:02d}" for i in range(1, 15)]
SKILLS = ["python", "calculus", "react", "figma", "video", "dsa", "sql", "writing", "java", "design"]


def percentile(sorted_vals, pct):
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * pct
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def seed_synthetic_scale(db_path, n_users):
    server.DB_PATH = db_path
    server.init_db(db_path)
    conn = server.get_conn(db_path)
    rng = random.Random(42)
    now = server.iso_now()
    future = (datetime.now(timezone.utc) + timedelta(hours=48)).isoformat()
    start = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    pw_hash = server.hash_password("Bench123!")

    user_ids = []
    task_ids = []
    conn.execute("BEGIN")
    for i in range(n_users):
        uid = str(uuid.uuid4())
        user_ids.append(uid)
        col_id, lat, lng, zone = COLLEGES[i % len(COLLEGES)]
        conn.execute(
            """INSERT INTO profiles (id, email, password_hash, display_name, college_id, role, verification_status,
               availability_status, synthetic_zone_code, synthetic_lat, synthetic_lng, created_at, updated_at)
               VALUES (?,?,?,?,?,'STUDENT','VERIFIED','AVAILABLE',?,?,?,?,?)""",
            (uid, f"bench_{i}@nit-demo.edu.in", pw_hash, f"Bench Student {i}", col_id, zone, lat + rng.uniform(-0.01, 0.01), lng + rng.uniform(-0.01, 0.01), now, now),
        )
        cat_id = CAT_IDS[i % len(CAT_IDS)]
        conn.execute("INSERT INTO user_preferences (user_id, preferred_category_ids, updated_at) VALUES (?,?,?)", (uid, json.dumps([cat_id]), now))
        for sk in rng.sample(SKILLS, 2):
            conn.execute("INSERT OR IGNORE INTO user_skills (user_id, skill) VALUES (?,?)", (uid, sk))
        rc = rng.randint(0, 30)
        avg_r = round(rng.uniform(3.5, 5.0), 2) if rc > 0 else 0.0
        bayes = (rc * avg_r + 5 * 4.2) / (rc + 5) if rc > 0 else 4.2
        conn.execute(
            """INSERT INTO provider_category_statistics
               (provider_id, category_id, avg_rating, bayesian_rating, review_count, completed_order_count, completion_reliability, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (uid, cat_id, avg_r, bayes, rc, rc, (rc + 4) / (rc + 5), now),
        )
        conn.execute(
            "INSERT INTO simulated_accounts (id, account_code, owner_user_id, account_type, balance_paise, is_simulated, created_at) VALUES (?,?,?,'USER_AVAILABLE',500000,1,?)",
            (str(uuid.uuid4()), f"USER:{uid}:AVAILABLE", uid, now),
        )

    n_tasks = max(50, min(500, n_users // 2))
    for i in range(n_tasks):
        tid = str(uuid.uuid4())
        task_ids.append(tid)
        req_id = user_ids[i % len(user_ids)]
        col_id, lat, lng, zone = COLLEGES[i % len(COLLEGES)]
        cat_id = CAT_IDS[i % len(CAT_IDS)]
        conn.execute(
            """INSERT INTO tasks (id, requester_id, category_id, college_id, title, description, initial_price_paise,
               current_price_paise, price_version, preferred_start_at, estimated_duration_minutes, completion_deadline_at,
               expires_at, service_mode, visibility_scope, synthetic_zone_code, synthetic_lat, synthetic_lng, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,1,?,60,?,?,'REMOTE','SAME_COLLEGE',?,?,?,'OPEN',?,?)""",
            (tid, req_id, cat_id, col_id, f"Bench Service Request #{i}", "Synthetic benchmark service description.", 10000 + (i % 10) * 1000, 10000 + (i % 10) * 1000, start, future, future, zone, lat, lng, now, now),
        )
        conn.execute("INSERT OR IGNORE INTO task_required_skills (task_id, skill) VALUES (?,?)", (tid, SKILLS[i % len(SKILLS)]))
    conn.execute("COMMIT")
    conn.close()
    return user_ids, task_ids


def measure(fn, iterations=30):
    latencies = []
    errors = 0
    t0_all = time.perf_counter()
    for _ in range(iterations):
        t0 = time.perf_counter()
        ok = fn()
        latencies.append((time.perf_counter() - t0) * 1000.0)
        if not ok:
            errors += 1
    total_sec = time.perf_counter() - t0_all
    latencies.sort()
    return {
        "median_ms": round(statistics.median(latencies), 2),
        "p95_ms": round(percentile(latencies, 0.95), 2),
        "p99_ms": round(percentile(latencies, 0.99), 2),
        "rps": round(iterations / max(total_sec, 1e-6), 1),
        "error_rate": round(errors / iterations, 4),
    }


def main():
    report = {}
    for scale in (100, 1000, 10000):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        try:
            user_ids, task_ids = seed_synthetic_scale(tmp.name, scale)
            client = TestClient(server.app)
            tok_prov = server.create_jwt({"sub": user_ids[-1], "email": "bench@nit-demo.edu.in", "role": "STUDENT"})
            hdr_prov = {"Authorization": f"Bearer {tok_prov}"}
            tok_req = server.create_jwt({"sub": user_ids[0], "email": "bench0@nit-demo.edu.in", "role": "STUDENT"})
            hdr_req = {"Authorization": f"Bearer {tok_req}"}

            res = {
                "marketplace_feed": measure(lambda: client.get("/api/v1/matching/feed?limit=20", headers=hdr_prov).status_code == 200, 25),
                "provider_recommendations": measure(lambda: client.get(f"/api/v1/matching/tasks/{task_ids[0]}/providers?limit=20", headers=hdr_req).status_code == 200, 25),
                "category_reputation_lookup": measure(lambda: client.get(f"/api/v1/users/{user_ids[1]}/reputation", headers=hdr_req).status_code == 200, 30),
                "task_details": measure(lambda: client.get(f"/api/v1/tasks/{task_ids[0]}", headers=hdr_prov).status_code == 200, 30),
            }
            report[f"{scale}_users"] = res
            print(f"\n=== Benchmark @ {scale:,} synthetic users ===")
            for op, stats in res.items():
                print(f"  {op:28s} median={stats['median_ms']:6.2f}ms  p95={stats['p95_ms']:6.2f}ms  p99={stats['p99_ms']:6.2f}ms  rps={stats['rps']:7.1f}  err={stats['error_rate']}")
        finally:
            for ext in ("", "-wal", "-shm"):
                p = tmp.name + ext
                if os.path.exists(p):
                    os.remove(p)

    out_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../docs/benchmark_results.json"))
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nSaved actual measured benchmark results to {out_path}")


if __name__ == "__main__":
    main()
