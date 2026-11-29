#!/usr/bin/env python3
"""
CampusConnect — Complete Executable Local Runtime Server
FastAPI + SQLite (WAL mode, BEGIN IMMEDIATE atomic locking, indexed schema)

Implements 100% of the CampusConnect REST API (/api/v1/*), OpenAPI/Swagger (/docs),
double-entry integer-paise simulated financial ledger, 5-stage bidirectional matching,
synthetic proximity, interval-overlap availability, Bayesian category reputation,
dual-sided security deposits, all 6 settlement scenarios, private messaging,
persistent notifications, realtime SSE delivery, disputes, and admin dashboard APIs.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# ==============================================================================
# CONFIGURATION
# ==============================================================================
APP_ENV = os.getenv("APP_ENV", "development")
DEMO_MODE = os.getenv("DEMO_MODE", "true").lower() == "true"
ALLOW_SYNTHETIC_VERIFICATION = os.getenv("ALLOW_SYNTHETIC_VERIFICATION", "true").lower() == "true"
DEMO_INVITE_CODE = os.getenv("DEMO_INVITE_CODE", "FOUNDERS-2026")
JWT_SECRET = os.getenv("JWT_SECRET", "campus-connect-local-dev-secret-key-min-32-chars")
DB_PATH = os.getenv("LOCAL_SQLITE_DB_PATH", os.path.join(os.path.dirname(__file__), "campus_connect.db"))

if APP_ENV == "production" and (DEMO_MODE or ALLOW_SYNTHETIC_VERIFICATION):
    raise RuntimeError("FATAL: DEMO_MODE and ALLOW_SYNTHETIC_VERIFICATION must be false in production.")

PROVIDER_DEPOSIT_BPS = int(os.getenv("PROVIDER_DEPOSIT_BPS", "1000"))       # 10%
REQUESTER_COMPENSATION_BPS = int(os.getenv("REQUESTER_COMPENSATION_BPS", "5000"))  # 50% of deposit
SUCCESS_COMMISSION_BPS = int(os.getenv("SUCCESS_COMMISSION_BPS", "0"))      # 0%
INITIAL_DEMO_CREDIT_PAISE = int(os.getenv("INITIAL_DEMO_CREDIT_PAISE", "500000"))  # INR 5,000
MIN_PRICE_PAISE = int(os.getenv("MIN_TASK_PRICE_PAISE", "2000"))
MAX_PRICE_PAISE = int(os.getenv("MAX_TASK_PRICE_PAISE", "5000000"))
RESERVATION_TIMEOUT_SEC = int(os.getenv("RESERVATION_TIMEOUT_SECONDS", "900"))
BAYESIAN_M = float(os.getenv("BAYESIAN_PRIOR_WEIGHT_M", "5"))
BAYESIAN_C = float(os.getenv("BAYESIAN_DEFAULT_GLOBAL_MEAN_C", "4.2"))
RELIABILITY_ALPHA = float(os.getenv("RELIABILITY_PRIOR_ALPHA", "4"))
RELIABILITY_BETA = float(os.getenv("RELIABILITY_PRIOR_BETA", "1"))
PROXIMITY_SCALE_KM = float(os.getenv("PROXIMITY_DISTANCE_SCALE_KM", "2.5"))

PROHIBITED_KEYWORDS = [
    "exam impersonation", "proxy attendance", "attendance falsification",
    "take my exam", "write my graded assignment", "homework outsourcing",
    "login credentials", "campus gate pass", "unauthorized campus access",
]

# Thread-safe write lock + SQLite BEGIN IMMEDIATE ensures strict serializability
DB_WRITE_LOCK = threading.RLock()

# Realtime SSE subscribers per user_id
SSE_QUEUES: Dict[str, List[asyncio.Queue]] = {}
SSE_LOOP: Optional[asyncio.AbstractEventLoop] = None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utcnow().isoformat()


def round_half_up_bps(amount_paise: int, bps: int) -> int:
    if not isinstance(amount_paise, int) or amount_paise < 0:
        raise ValueError("amount_paise must be a non-negative integer")
    if not isinstance(bps, int) or not (0 <= bps <= 10000):
        raise ValueError("bps must be integer in [0, 10000]")
    return (amount_paise * bps + 5000) // 10000


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 50_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 50_000)
        return hmac.compare_digest(dk.hex(), expected)
    except Exception:
        return False


def create_jwt(payload: Dict[str, Any], expires_sec: int = 86400 * 7) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    body_obj = {**payload, "iat": int(time.time()), "exp": int(time.time()) + expires_sec}
    body = base64.urlsafe_b64encode(json.dumps(body_obj).encode()).rstrip(b"=").decode()
    sig = hmac.new(JWT_SECRET.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode()
    return f"{header}.{body}.{sig_b64}"


def decode_jwt(token: str) -> Dict[str, Any]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Invalid token")
        header, body, sig = parts
        expected = base64.urlsafe_b64encode(
            hmac.new(JWT_SECRET.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()
        ).rstrip(b"=").decode()
        if not hmac.compare_digest(sig, expected):
            raise ValueError("Invalid signature")
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        if payload.get("exp", 0) < time.time():
            raise ValueError("Token expired")
        return payload
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Authentication failed: {exc}")


# ==============================================================================
# DATABASE INITIALIZATION & SEEDING
# ==============================================================================
def get_conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=15000;")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    conn = get_conn(db_path)
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS colleges (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            short_name TEXT NOT NULL UNIQUE,
            city TEXT NOT NULL,
            state TEXT NOT NULL,
            approved_domains TEXT NOT NULL DEFAULT '[]',
            is_active INTEGER NOT NULL DEFAULT 1,
            synthetic_zones TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS profiles (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            college_id TEXT NOT NULL REFERENCES colleges(id),
            department TEXT,
            graduation_year INTEGER,
            role TEXT NOT NULL DEFAULT 'STUDENT' CHECK (role IN ('STUDENT', 'ADMIN')),
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED'
                CHECK (verification_status IN ('UNVERIFIED', 'PENDING', 'VERIFIED', 'REJECTED', 'EXPIRED')),
            availability_status TEXT NOT NULL DEFAULT 'AVAILABLE'
                CHECK (availability_status IN ('AVAILABLE', 'BUSY', 'UNAVAILABLE', 'REMOTE_ONLY')),
            synthetic_zone_code TEXT,
            synthetic_lat REAL,
            synthetic_lng REAL,
            is_active INTEGER NOT NULL DEFAULT 1,
            marketplace_restricted INTEGER NOT NULL DEFAULT 0,
            max_concurrent_commitments INTEGER NOT NULL DEFAULT 2,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS student_verifications (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES profiles(id),
            method TEXT NOT NULL,
            status TEXT NOT NULL,
            institutional_email TEXT,
            reviewer_id TEXT,
            reason TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_skills (
            user_id TEXT NOT NULL REFERENCES profiles(id),
            skill TEXT NOT NULL,
            PRIMARY KEY (user_id, skill)
        );

        CREATE TABLE IF NOT EXISTS user_preferences (
            user_id TEXT PRIMARY KEY REFERENCES profiles(id),
            preferred_category_ids TEXT NOT NULL DEFAULT '[]',
            preferred_service_modes TEXT NOT NULL DEFAULT '["REMOTE"]',
            min_preferred_price_paise INTEGER NOT NULL DEFAULT 2000,
            max_discovery_radius_km REAL NOT NULL DEFAULT 10.0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_availability (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES profiles(id),
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS blocked_users (
            blocker_id TEXT NOT NULL REFERENCES profiles(id),
            blocked_id TEXT NOT NULL REFERENCES profiles(id),
            reason TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (blocker_id, blocked_id)
        );

        CREATE TABLE IF NOT EXISTS categories (
            id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL,
            supports_remote INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 1,
            fields_json TEXT NOT NULL DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS financial_policy_versions (
            version TEXT PRIMARY KEY,
            provider_deposit_bps INTEGER NOT NULL,
            requester_compensation_bps INTEGER NOT NULL,
            success_commission_bps INTEGER NOT NULL,
            rounding_rule TEXT NOT NULL DEFAULT 'HALF_UP_INTEGER_PAISE',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            requester_id TEXT NOT NULL REFERENCES profiles(id),
            category_id TEXT NOT NULL REFERENCES categories(id),
            college_id TEXT NOT NULL REFERENCES colleges(id),
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            initial_price_paise INTEGER NOT NULL,
            current_price_paise INTEGER NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            price_version INTEGER NOT NULL DEFAULT 1,
            preferred_start_at TEXT NOT NULL,
            estimated_duration_minutes INTEGER NOT NULL,
            completion_deadline_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            service_mode TEXT NOT NULL DEFAULT 'REMOTE',
            visibility_scope TEXT NOT NULL DEFAULT 'SAME_COLLEGE',
            selected_college_ids TEXT NOT NULL DEFAULT '[]',
            synthetic_zone_code TEXT,
            synthetic_lat REAL,
            synthetic_lng REAL,
            category_fields TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'DRAFT'
                CHECK (status IN ('DRAFT','OPEN','RESERVED','BOOKED','COMPLETED','CANCELLED','EXPIRED')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS task_required_skills (
            task_id TEXT NOT NULL REFERENCES tasks(id),
            skill TEXT NOT NULL,
            PRIMARY KEY (task_id, skill)
        );

        CREATE TABLE IF NOT EXISTS task_price_history (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(id),
            previous_price_paise INTEGER NOT NULL,
            new_price_paise INTEGER NOT NULL,
            revision_number INTEGER NOT NULL,
            author_id TEXT NOT NULL REFERENCES profiles(id),
            created_at TEXT NOT NULL,
            UNIQUE (task_id, revision_number)
        );

        CREATE TABLE IF NOT EXISTS task_invitations (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(id),
            requester_id TEXT NOT NULL REFERENCES profiles(id),
            provider_id TEXT NOT NULL REFERENCES profiles(id),
            status TEXT NOT NULL DEFAULT 'SENT',
            created_at TEXT NOT NULL,
            UNIQUE (task_id, provider_id)
        );

        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(id),
            requester_id TEXT NOT NULL REFERENCES profiles(id),
            provider_id TEXT NOT NULL REFERENCES profiles(id),
            category_id TEXT NOT NULL REFERENCES categories(id),
            status TEXT NOT NULL DEFAULT 'AWAITING_COMMITMENTS',
            reservation_expires_at TEXT NOT NULL,
            scheduled_start_at TEXT NOT NULL,
            scheduled_end_at TEXT NOT NULL,
            started_at TEXT,
            completion_submitted_at TEXT,
            completion_notes TEXT,
            completed_at TEXT,
            settled_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_orders_one_active_per_task
            ON orders(task_id) WHERE status NOT IN ('CANCELLED', 'EXPIRED', 'REFUNDED');

        CREATE TABLE IF NOT EXISTS order_terms_snapshots (
            order_id TEXT PRIMARY KEY REFERENCES orders(id),
            accepted_price_paise INTEGER NOT NULL,
            deposit_bps INTEGER NOT NULL,
            deposit_amount_paise INTEGER NOT NULL,
            success_commission_bps INTEGER NOT NULL,
            success_commission_paise INTEGER NOT NULL,
            compensation_bps INTEGER NOT NULL,
            financial_policy_version TEXT NOT NULL,
            service_title TEXT NOT NULL,
            service_description TEXT NOT NULL,
            completion_deadline_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS order_status_history (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            from_status TEXT,
            to_status TEXT NOT NULL,
            actor_id TEXT,
            reason TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS simulated_accounts (
            id TEXT PRIMARY KEY,
            account_code TEXT NOT NULL UNIQUE,
            owner_user_id TEXT,
            order_id TEXT,
            account_type TEXT NOT NULL,
            balance_paise INTEGER NOT NULL DEFAULT 0,
            is_simulated INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS transaction_groups (
            id TEXT PRIMARY KEY,
            order_id TEXT,
            transaction_type TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            idempotency_key TEXT UNIQUE,
            description TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ledger_entries (
            id TEXT PRIMARY KEY,
            transaction_group_id TEXT NOT NULL REFERENCES transaction_groups(id),
            order_id TEXT,
            account_id TEXT NOT NULL REFERENCES simulated_accounts(id),
            entry_type TEXT NOT NULL CHECK (entry_type IN ('DEBIT', 'CREDIT')),
            amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS payments (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
            payer_id TEXT NOT NULL REFERENCES profiles(id),
            amount_paise INTEGER NOT NULL,
            fee_paise INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'PENDING',
            transaction_group_id TEXT,
            confirmed_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS security_deposits (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
            provider_id TEXT NOT NULL REFERENCES profiles(id),
            amount_paise INTEGER NOT NULL,
            deposit_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            transaction_group_id TEXT,
            confirmed_at TEXT,
            resolved_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS settlements (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
            outcome TEXT NOT NULL,
            provider_service_earnings_paise INTEGER NOT NULL DEFAULT 0,
            provider_deposit_returned_paise INTEGER NOT NULL DEFAULT 0,
            requester_refund_paise INTEGER NOT NULL DEFAULT 0,
            requester_compensation_paise INTEGER NOT NULL DEFAULT 0,
            platform_success_allocation_paise INTEGER NOT NULL DEFAULT 0,
            platform_default_allocation_paise INTEGER NOT NULL DEFAULT 0,
            transaction_group_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS idempotency_keys (
            key TEXT PRIMARY KEY,
            actor_id TEXT,
            operation TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reviews (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            reviewer_id TEXT NOT NULL REFERENCES profiles(id),
            reviewed_user_id TEXT NOT NULL REFERENCES profiles(id),
            category_id TEXT NOT NULL REFERENCES categories(id),
            rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
            comment TEXT,
            moderation_status TEXT NOT NULL DEFAULT 'PUBLISHED',
            created_at TEXT NOT NULL,
            UNIQUE (order_id, reviewer_id)
        );

        CREATE TABLE IF NOT EXISTS provider_category_statistics (
            provider_id TEXT NOT NULL REFERENCES profiles(id),
            category_id TEXT NOT NULL REFERENCES categories(id),
            avg_rating REAL NOT NULL DEFAULT 0,
            bayesian_rating REAL NOT NULL DEFAULT 4.2,
            review_count INTEGER NOT NULL DEFAULT 0,
            completed_order_count INTEGER NOT NULL DEFAULT 0,
            confirmed_default_count INTEGER NOT NULL DEFAULT 0,
            dispute_count INTEGER NOT NULL DEFAULT 0,
            completion_reliability REAL NOT NULL DEFAULT 0.8,
            response_reliability REAL NOT NULL DEFAULT 0.8,
            last_service_at TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (provider_id, category_id)
        );

        CREATE TABLE IF NOT EXISTS provider_reputation_statistics (
            provider_id TEXT PRIMARY KEY REFERENCES profiles(id),
            overall_avg_rating REAL NOT NULL DEFAULT 0,
            overall_review_count INTEGER NOT NULL DEFAULT 0,
            total_completed_orders INTEGER NOT NULL DEFAULT 0,
            total_confirmed_defaults INTEGER NOT NULL DEFAULT 0,
            overall_reliability REAL NOT NULL DEFAULT 0.8,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS conversation_members (
            conversation_id TEXT NOT NULL REFERENCES conversations(id),
            user_id TEXT NOT NULL REFERENCES profiles(id),
            last_read_at TEXT,
            PRIMARY KEY (conversation_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL REFERENCES conversations(id),
            sender_id TEXT NOT NULL REFERENCES profiles(id),
            client_message_id TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (conversation_id, sender_id, client_message_id)
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES profiles(id),
            event_type TEXT NOT NULL,
            dedupe_key TEXT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (user_id, dedupe_key)
        );

        CREATE TABLE IF NOT EXISTS disputes (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
            opened_by TEXT NOT NULL REFERENCES profiles(id),
            status TEXT NOT NULL DEFAULT 'OPEN',
            reason TEXT NOT NULL,
            evidence_summary TEXT,
            resolution_outcome TEXT,
            resolution_reason TEXT,
            resolved_by TEXT,
            resolved_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY,
            reporter_id TEXT NOT NULL REFERENCES profiles(id),
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            actor_id TEXT,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        -- Performance indexes mirroring PostgreSQL 0002_indexes.sql
        CREATE INDEX IF NOT EXISTS idx_profiles_college_ver_avail ON profiles(college_id, verification_status, availability_status);
        CREATE INDEX IF NOT EXISTS idx_tasks_open_feed ON tasks(status, category_id, visibility_scope, college_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_tasks_open_price ON tasks(status, current_price_paise DESC);
        CREATE INDEX IF NOT EXISTS idx_provider_cat_stats_rank ON provider_category_statistics(category_id, bayesian_rating DESC, completed_order_count DESC);
        CREATE INDEX IF NOT EXISTS idx_orders_provider_window ON orders(provider_id, status, scheduled_start_at, scheduled_end_at);
        CREATE INDEX IF NOT EXISTS idx_messages_conv_created ON messages(conversation_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ledger_group ON ledger_entries(transaction_group_id);
        CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read, created_at DESC);
        """)
        seed_initial_data(conn)
    finally:
        conn.close()


def seed_initial_data(conn: sqlite3.Connection) -> None:
    now = iso_now()
    conn.execute(
        """INSERT OR IGNORE INTO financial_policy_versions
           (version, provider_deposit_bps, requester_compensation_bps, success_commission_bps, is_active, created_at)
           VALUES ('v1', ?, ?, ?, 1, ?)""",
        (PROVIDER_DEPOSIT_BPS, REQUESTER_COMPENSATION_BPS, SUCCESS_COMMISSION_BPS, now),
    )

    colleges = [
        ("11111111-1111-4111-8111-111111111101", "Northbridge Institute of Technology (Demo)", "NIT-Demo", "New Delhi", "Delhi",
         '["nit-demo.edu.in"]', '[{"code":"NB-LIB","name":"Central Library Zone","lat":28.6139,"lng":77.2090},{"code":"NB-ENG","name":"Engineering Block Zone","lat":28.6165,"lng":77.2115},{"code":"NB-HST","name":"North Hostel Zone","lat":28.6190,"lng":77.2060}]'),
        ("11111111-1111-4111-8111-111111111102", "Riverview School of Design & Computing (Demo)", "RSDC-Demo", "New Delhi", "Delhi",
         '["rsdc-demo.edu.in"]', '[{"code":"RV-DES","name":"Design Studio Zone","lat":28.6310,"lng":77.2210},{"code":"RV-HUB","name":"Student Hub Zone","lat":28.6335,"lng":77.2245}]'),
        ("11111111-1111-4111-8111-111111111103", "Crestwood College of Sciences & Arts (Demo)", "CCSA-Demo", "Bengaluru", "Karnataka",
         '["ccsa-demo.edu.in"]', '[{"code":"CW-SCI","name":"Science Quad Zone","lat":12.9716,"lng":77.5946},{"code":"CW-AUD","name":"Auditorium Plaza Zone","lat":12.9742,"lng":77.5975}]'),
    ]
    for c in colleges:
        conn.execute(
            "INSERT OR IGNORE INTO colleges (id, name, short_name, city, state, approved_domains, synthetic_zones, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (*c, now),
        )

    categories = [
        ("22222222-2222-4222-8222-222222222201", "academic-tutoring", "Academic Tutoring", "1-on-1 concept explanations and exam-prep coaching.", 1),
        ("22222222-2222-4222-8222-222222222202", "doubt-solving", "Doubt Solving", "Quick live walkthroughs for tricky coursework concepts.", 1),
        ("22222222-2222-4222-8222-222222222203", "study-material-assistance", "Study-Material Assistance", "Organizing lecture notes, flashcards, and revision guides.", 1),
        ("22222222-2222-4222-8222-222222222204", "programming-mentorship", "Programming Mentorship", "Guided coding mentorship, architecture reviews, and DSA practice.", 1),
        ("22222222-2222-4222-8222-222222222205", "debugging-assistance", "Debugging Assistance", "Pair-debugging build errors and runtime bugs.", 1),
        ("22222222-2222-4222-8222-222222222206", "graphic-design", "Graphic Design", "Club posters, social graphics, logos, and layouts.", 1),
        ("22222222-2222-4222-8222-222222222207", "video-editing", "Video Editing", "Event reels, project demos, captions, and clean video cuts.", 1),
        ("22222222-2222-4222-8222-222222222208", "presentation-design", "Presentation Design", "Pitch decks, seminar slides, and visual polish.", 1),
        ("22222222-2222-4222-8222-222222222209", "college-event-volunteering", "College Event Volunteering", "Authorized on-campus fest or club event volunteer support.", 0),
        ("22222222-2222-4222-8222-222222222210", "event-organization-assistance", "Event Organization Assistance", "Scheduling, logistics planning, and registration desk coordination.", 1),
        ("22222222-2222-4222-8222-222222222211", "photography", "Photography", "Campus events, club headshots, and portfolio photo sessions.", 0),
        ("22222222-2222-4222-8222-222222222212", "technical-assistance", "Technical Assistance", "Laptop setup, Git/IDE troubleshooting, and AV setup.", 1),
        ("22222222-2222-4222-8222-222222222213", "career-mentorship", "Career Mentorship", "Resume reviews, mock interviews, and internship preparation.", 1),
        ("22222222-2222-4222-8222-222222222214", "other-approved-services", "Other Approved Student Services", "Other policy-compliant peer assistance.", 1),
    ]
    for cat in categories:
        conn.execute(
            "INSERT OR IGNORE INTO categories (id, slug, name, description, supports_remote) VALUES (?,?,?,?,?)",
            cat,
        )

    for code, acct_type in [
        ("PLATFORM:DEMO_FAUCET", "DEMO_FAUCET"),
        ("PLATFORM:SUCCESS_FEE", "PLATFORM_SUCCESS_FEE"),
        ("PLATFORM:DEFAULT_ALLOCATION", "PLATFORM_DEFAULT_ALLOCATION"),
    ]:
        conn.execute(
            "INSERT OR IGNORE INTO simulated_accounts (id, account_code, account_type, balance_paise, is_simulated, created_at) VALUES (?,?,?,0,1,?)",
            (str(uuid.uuid4()), code, acct_type, now),
        )

    # Seed default demo admin account
    admin_id = "00000000-0000-4000-8000-000000000001"
    conn.execute(
        """INSERT OR IGNORE INTO profiles
           (id, email, password_hash, display_name, college_id, role, verification_status, availability_status, created_at, updated_at)
           VALUES (?, 'admin@campusconnect.demo', ?, 'CampusConnect Admin', '11111111-1111-4111-8111-111111111101', 'ADMIN', 'VERIFIED', 'UNAVAILABLE', ?, ?)""",
        (admin_id, hash_password("AdminDemo123!"), now, now),
    )


# ==============================================================================
# DOUBLE-ENTRY LEDGER ENGINE (INTEGER PAISE, STRICT CONSERVATION)
# ==============================================================================
def ensure_account(conn: sqlite3.Connection, code: str, acct_type: str, owner_user_id: Optional[str] = None, order_id: Optional[str] = None) -> str:
    row = conn.execute("SELECT id FROM simulated_accounts WHERE account_code = ?", (code,)).fetchone()
    if row:
        return row["id"]
    aid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO simulated_accounts (id, account_code, owner_user_id, order_id, account_type, balance_paise, is_simulated, created_at) VALUES (?,?,?,?,?,0,1,?)",
        (aid, code, owner_user_id, order_id, acct_type, iso_now()),
    )
    return aid


def post_double_entry(
    conn: sqlite3.Connection,
    tx_type: str,
    description: str,
    entries: List[Dict[str, Any]],
    order_id: Optional[str] = None,
    policy_version: str = "v1",
    idempotency_key: Optional[str] = None,
) -> str:
    """
    Records an immutable balanced transaction group.
    Convention: CREDIT increases account balance; DEBIT decreases account balance.
    USER_AVAILABLE accounts are strictly prohibited from going negative.
    Total DEBITS MUST equal Total CREDITS in integer paise.
    """
    if idempotency_key:
        existing = conn.execute("SELECT id FROM transaction_groups WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        if existing:
            return existing["id"]

    total_debits = sum(e["amount_paise"] for e in entries if e["entry_type"] == "DEBIT")
    total_credits = sum(e["amount_paise"] for e in entries if e["entry_type"] == "CREDIT")
    if total_debits <= 0 or total_debits != total_credits:
        raise HTTPException(status_code=500, detail=f"Unbalanced ledger transaction: debits={total_debits}, credits={total_credits}")

    tg_id = str(uuid.uuid4())
    now = iso_now()
    conn.execute(
        "INSERT INTO transaction_groups (id, order_id, transaction_type, policy_version, idempotency_key, description, created_at) VALUES (?,?,?,?,?,?,?)",
        (tg_id, order_id, tx_type, policy_version, idempotency_key, description, now),
    )

    for e in entries:
        amt = int(e["amount_paise"])
        if amt <= 0:
            continue
        acct = conn.execute("SELECT id, account_type, balance_paise FROM simulated_accounts WHERE id = ?", (e["account_id"],)).fetchone()
        if not acct:
            raise HTTPException(status_code=500, detail="Ledger account missing")
        delta = amt if e["entry_type"] == "CREDIT" else -amt
        new_bal = acct["balance_paise"] + delta
        if acct["account_type"] == "USER_AVAILABLE" and new_bal < 0:
            raise HTTPException(status_code=400, detail="Insufficient simulated balance (negative balance prevented)")
        conn.execute("UPDATE simulated_accounts SET balance_paise = ? WHERE id = ?", (new_bal, acct["id"]))
        conn.execute(
            "INSERT INTO ledger_entries (id, transaction_group_id, order_id, account_id, entry_type, amount_paise, created_at) VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), tg_id, order_id, acct["id"], e["entry_type"], amt, now),
        )
    return tg_id


def emit_notification(conn: sqlite3.Connection, user_id: str, event_type: str, title: str, body: str, payload: Dict[str, Any], dedupe_key: Optional[str] = None) -> None:
    nid = str(uuid.uuid4())
    now = iso_now()
    conn.execute(
        "INSERT OR IGNORE INTO notifications (id, user_id, event_type, dedupe_key, title, body, payload, is_read, created_at) VALUES (?,?,?,?,?,?,?,0,?)",
        (nid, user_id, event_type, dedupe_key, title, body, json.dumps(payload), now),
    )
    # Push to active SSE subscribers if any
    event = {"id": nid, "eventType": event_type, "title": title, "body": body, "payload": payload, "createdAt": now}
    if SSE_LOOP and user_id in SSE_QUEUES:
        for q in list(SSE_QUEUES.get(user_id, [])):
            SSE_LOOP.call_soon_threadsafe(q.put_nowait, event)


def update_reputation_stats(conn: sqlite3.Connection, provider_id: str, category_id: str) -> None:
    now = iso_now()
    row = conn.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(AVG(rating), 0) AS avg_r FROM reviews WHERE reviewed_user_id = ? AND category_id = ? AND moderation_status = 'PUBLISHED'",
        (provider_id, category_id),
    ).fetchone()
    v = int(row["cnt"])
    r = float(row["avg_r"])
    bayesian = (v * r + BAYESIAN_M * BAYESIAN_C) / (v + BAYESIAN_M) if v > 0 else BAYESIAN_C

    comp_cnt = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND category_id = ? AND status = 'SETTLED' AND id IN (SELECT order_id FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION')",
        (provider_id, category_id),
    ).fetchone()["c"])
    def_cnt = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND category_id = ? AND id IN (SELECT order_id FROM settlements WHERE outcome = 'PROVIDER_DEFAULT')",
        (provider_id, category_id),
    ).fetchone()["c"])
    disp_cnt = int(conn.execute(
        "SELECT COUNT(*) AS c FROM disputes d JOIN orders o ON o.id = d.order_id WHERE o.provider_id = ? AND o.category_id = ?",
        (provider_id, category_id),
    ).fetchone()["c"])
    reliability = (comp_cnt + RELIABILITY_ALPHA) / (comp_cnt + def_cnt + RELIABILITY_ALPHA + RELIABILITY_BETA)

    conn.execute(
        """INSERT INTO provider_category_statistics
           (provider_id, category_id, avg_rating, bayesian_rating, review_count, completed_order_count, confirmed_default_count, dispute_count, completion_reliability, last_service_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(provider_id, category_id) DO UPDATE SET
             avg_rating=excluded.avg_rating, bayesian_rating=excluded.bayesian_rating,
             review_count=excluded.review_count, completed_order_count=excluded.completed_order_count,
             confirmed_default_count=excluded.confirmed_default_count, dispute_count=excluded.dispute_count,
             completion_reliability=excluded.completion_reliability, last_service_at=excluded.last_service_at,
             updated_at=excluded.updated_at""",
        (provider_id, category_id, round(r, 4), round(bayesian, 4), v, comp_cnt, def_cnt, disp_cnt, round(reliability, 4), now, now),
    )

    ov = conn.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(AVG(rating), 0) AS avg_r FROM reviews WHERE reviewed_user_id = ? AND moderation_status = 'PUBLISHED'",
        (provider_id,),
    ).fetchone()
    tot_comp = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND id IN (SELECT order_id FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION')",
        (provider_id,),
    ).fetchone()["c"])
    tot_def = int(conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE provider_id = ? AND id IN (SELECT order_id FROM settlements WHERE outcome = 'PROVIDER_DEFAULT')",
        (provider_id,),
    ).fetchone()["c"])
    ov_rel = (tot_comp + RELIABILITY_ALPHA) / (tot_comp + tot_def + RELIABILITY_ALPHA + RELIABILITY_BETA)
    conn.execute(
        """INSERT INTO provider_reputation_statistics
           (provider_id, overall_avg_rating, overall_review_count, total_completed_orders, total_confirmed_defaults, overall_reliability, updated_at)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(provider_id) DO UPDATE SET
             overall_avg_rating=excluded.overall_avg_rating, overall_review_count=excluded.overall_review_count,
             total_completed_orders=excluded.total_completed_orders, total_confirmed_defaults=excluded.total_confirmed_defaults,
             overall_reliability=excluded.overall_reliability, updated_at=excluded.updated_at""",
        (provider_id, round(float(ov["avg_r"]), 4), int(ov["cnt"]), tot_comp, tot_def, round(ov_rel, 4), now),
    )


# ==============================================================================
# FASTAPI APP & AUTH DEPENDENCIES
# ==============================================================================
app = FastAPI(
    title="CampusConnect API (Local Executable Runtime)",
    version="1.0.0",
    description="Complete executable REST API implementing the CampusConnect MVP specification.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup():
    global SSE_LOOP
    SSE_LOOP = asyncio.get_running_loop()
    init_db()


def get_current_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    payload = decode_jwt(authorization[7:])
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM profiles WHERE id = ? AND is_active = 1", (payload["sub"],)).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="User not found or inactive")
        return dict(row)
    finally:
        conn.close()


def require_admin(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if user["role"] != "ADMIN":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user


# ==============================================================================
# PYDANTIC REQUEST SCHEMAS
# ==============================================================================
class RegisterReq(BaseModel):
    email: str
    password: str = Field(min_length=8)
    displayName: str = Field(min_length=2, max_length=80)
    collegeId: str
    department: Optional[str] = None
    graduationYear: Optional[int] = None
    inviteCode: Optional[str] = None
    skills: List[str] = []
    categoryIds: List[str] = []


class LoginReq(BaseModel):
    email: str
    password: str


class VerifyReq(BaseModel):
    method: str = "DEMO_SYNTHETIC"
    institutionalEmail: Optional[str] = None


class CreateTaskReq(BaseModel):
    categoryId: str
    title: str = Field(min_length=5, max_length=140)
    description: str = Field(min_length=10, max_length=2000)
    requiredSkills: List[str] = []
    initialPricePaise: int = Field(ge=MIN_PRICE_PAISE, le=MAX_PRICE_PAISE)
    preferredStartAt: str
    estimatedDurationMinutes: int = Field(ge=15, le=480)
    completionDeadlineAt: str
    expiresAt: Optional[str] = None
    serviceMode: str = "REMOTE"
    visibilityScope: str = "SAME_COLLEGE"
    selectedCollegeIds: List[str] = []
    categoryFields: Dict[str, Any] = {}


class IncreasePriceReq(BaseModel):
    newPricePaise: int = Field(ge=MIN_PRICE_PAISE, le=MAX_PRICE_PAISE)
    expectedPriceVersion: int = Field(ge=1)


class AcceptTaskReq(BaseModel):
    expectedPriceVersion: int = Field(ge=1)
    idempotencyKey: str = Field(min_length=6, max_length=128)


class CommitReq(BaseModel):
    idempotencyKey: str = Field(min_length=6, max_length=128)
    acceptedTerms: bool = True


class CompleteOrderReq(BaseModel):
    completionNotes: str = Field(min_length=3, max_length=1500)


class ReviewReq(BaseModel):
    orderId: str
    rating: int = Field(ge=1, le=5)
    comment: Optional[str] = None


class MessageReq(BaseModel):
    clientMessageId: str = Field(min_length=4, max_length=128)
    body: str = Field(min_length=1, max_length=2000)


class DisputeReq(BaseModel):
    reason: str = Field(min_length=5, max_length=1500)
    evidenceSummary: Optional[str] = None


class ResolveDisputeReq(BaseModel):
    outcome: str  # RESOLVED_PROVIDER_DEFAULT | RESOLVED_SUCCESS | RESOLVED_NO_FAULT
    resolutionReason: str = Field(min_length=5, max_length=1500)
    idempotencyKey: str = Field(min_length=6, max_length=128)


# ==============================================================================
# SYSTEM HEALTH & REALTIME SSE
# ==============================================================================
@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "campus-connect-api", "demoMode": DEMO_MODE, "timestamp": iso_now()}


@app.get("/api/v1/health/ready")
def health_ready():
    conn = get_conn()
    try:
        conn.execute("SELECT 1").fetchone()
        return {"status": "ready", "database": "sqlite-wal", "timestamp": iso_now()}
    finally:
        conn.close()


@app.get("/api/v1/realtime/events")
async def realtime_events(request: Request, token: str = Query(...)):
    payload = decode_jwt(token)
    user_id = payload["sub"]
    q: asyncio.Queue = asyncio.Queue()
    SSE_QUEUES.setdefault(user_id, []).append(q)

    async def event_stream():
        try:
            yield f"data: {json.dumps({'eventType': 'CONNECTED', 'userId': user_id})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            if user_id in SSE_QUEUES and q in SSE_QUEUES[user_id]:
                SSE_QUEUES[user_id].remove(q)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ==============================================================================
# AUTH, USERS, COLLEGES, VERIFICATION, CATEGORIES
# ==============================================================================
@app.post("/api/v1/auth/register")
def register(req: RegisterReq):
    if DEMO_MODE and req.inviteCode and req.inviteCode != DEMO_INVITE_CODE:
        raise HTTPException(status_code=403, detail="Invalid demonstration invite code")
    uid = str(uuid.uuid4())
    now = iso_now()
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            college = conn.execute("SELECT * FROM colleges WHERE id = ? AND is_active = 1", (req.collegeId,)).fetchone()
            if not college:
                raise HTTPException(status_code=400, detail="Invalid collegeId")
            zones = json.loads(college["synthetic_zones"])
            z0 = zones[0] if zones else {"code": None, "lat": None, "lng": None}
            try:
                conn.execute(
                    """INSERT INTO profiles (id, email, password_hash, display_name, college_id, department, graduation_year,
                       role, verification_status, availability_status, synthetic_zone_code, synthetic_lat, synthetic_lng, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,'STUDENT','UNVERIFIED','AVAILABLE',?,?,?,?,?)""",
                    (uid, req.email.lower().strip(), hash_password(req.password), req.displayName.strip(), req.collegeId,
                     req.department, req.graduationYear, z0["code"], z0["lat"], z0["lng"], now, now),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(status_code=409, detail="Email already registered")

            for s in req.skills[:15]:
                conn.execute("INSERT OR IGNORE INTO user_skills (user_id, skill) VALUES (?,?)", (uid, s.strip().lower()))
            conn.execute(
                "INSERT INTO user_preferences (user_id, preferred_category_ids, updated_at) VALUES (?,?,?)",
                (uid, json.dumps(req.categoryIds), now),
            )
            conn.execute(
                "INSERT INTO provider_reputation_statistics (provider_id, updated_at) VALUES (?,?)",
                (uid, now),
            )
            # Provision simulated balance via double-entry from DEMO_FAUCET
            faucet_id = ensure_account(conn, "PLATFORM:DEMO_FAUCET", "DEMO_FAUCET")
            user_acct_id = ensure_account(conn, f"USER:{uid}:AVAILABLE", "USER_AVAILABLE", owner_user_id=uid)
            post_double_entry(
                conn,
                tx_type="DEMO_INITIAL_CREDIT",
                description="Initial synthetic demonstration credit",
                entries=[
                    {"account_id": faucet_id, "entry_type": "DEBIT", "amount_paise": INITIAL_DEMO_CREDIT_PAISE},
                    {"account_id": user_acct_id, "entry_type": "CREDIT", "amount_paise": INITIAL_DEMO_CREDIT_PAISE},
                ],
                idempotency_key=f"demo-credit-{uid}",
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    token = create_jwt({"sub": uid, "email": req.email.lower().strip(), "role": "STUDENT"})
    return {"userId": uid, "token": token, "verificationStatus": "UNVERIFIED", "simulatedBalancePaise": INITIAL_DEMO_CREDIT_PAISE}


@app.post("/api/v1/auth/login")
def login(req: LoginReq):
    conn = get_conn()
    try:
        user = conn.execute("SELECT * FROM profiles WHERE email = ? AND is_active = 1", (req.email.lower().strip(),)).fetchone()
        if not user or not verify_password(req.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        token = create_jwt({"sub": user["id"], "email": user["email"], "role": user["role"]})
        return {"userId": user["id"], "token": token, "role": user["role"], "verificationStatus": user["verification_status"]}
    finally:
        conn.close()


@app.get("/api/v1/colleges")
def list_colleges(q: Optional[str] = None):
    conn = get_conn()
    try:
        if q:
            rows = conn.execute("SELECT * FROM colleges WHERE is_active = 1 AND (name LIKE ? OR short_name LIKE ? OR city LIKE ?) ORDER BY name", (f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
        else:
            rows = conn.execute("SELECT * FROM colleges WHERE is_active = 1 ORDER BY name").fetchall()
        return {"items": [{**dict(r), "approvedDomains": json.loads(r["approved_domains"]), "syntheticZones": json.loads(r["synthetic_zones"])} for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/categories")
def list_categories():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM categories WHERE is_active = 1 ORDER BY name").fetchall()
        return {"items": [{**dict(r), "supportsRemote": bool(r["supports_remote"]), "fields": json.loads(r["fields_json"])} for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/categories/{category_id}")
def get_category(category_id: str):
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Category not found")
        return {**dict(r), "supportsRemote": bool(r["supports_remote"]), "fields": json.loads(r["fields_json"])}
    finally:
        conn.close()


@app.get("/api/v1/users/me")
def get_me(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        college = conn.execute("SELECT name, short_name, city FROM colleges WHERE id = ?", (user["college_id"],)).fetchone()
        skills = [r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = ?", (user["id"],)).fetchall()]
        acct = conn.execute("SELECT balance_paise FROM simulated_accounts WHERE account_code = ?", (f"USER:{user['id']}:AVAILABLE",)).fetchone()
        rep = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = ?", (user["id"],)).fetchone()
        return {
            "id": user["id"],
            "displayName": user["display_name"],
            "collegeId": user["college_id"],
            "collegeName": college["name"] if college else None,
            "department": user["department"],
            "graduationYear": user["graduation_year"],
            "role": user["role"],
            "verificationStatus": user["verification_status"],
            "availabilityStatus": user["availability_status"],
            "syntheticZoneCode": user["synthetic_zone_code"],
            "skills": skills,
            "simulatedBalancePaise": acct["balance_paise"] if acct else 0,
            "overallRating": rep["overall_avg_rating"] if rep else 0,
            "overallReviewCount": rep["overall_review_count"] if rep else 0,
            "completedOrdersCount": rep["total_completed_orders"] if rep else 0,
        }
    finally:
        conn.close()


@app.patch("/api/v1/users/me")
def update_me(body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    # Security: prevent self-escalation of role or verification_status
    for forbidden in ("role", "verificationStatus", "verification_status", "simulatedBalancePaise"):
        if forbidden in body:
            raise HTTPException(status_code=403, detail=f"Field '{forbidden}' is server-controlled")
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """UPDATE profiles SET display_name = COALESCE(?, display_name),
                   department = COALESCE(?, department), graduation_year = COALESCE(?, graduation_year),
                   synthetic_zone_code = COALESCE(?, synthetic_zone_code),
                   synthetic_lat = COALESCE(?, synthetic_lat), synthetic_lng = COALESCE(?, synthetic_lng),
                   updated_at = ? WHERE id = ?""",
                (body.get("displayName"), body.get("department"), body.get("graduationYear"),
                 body.get("syntheticZoneCode"), body.get("syntheticLat"), body.get("syntheticLng"), iso_now(), user["id"]),
            )
            if "skills" in body and isinstance(body["skills"], list):
                conn.execute("DELETE FROM user_skills WHERE user_id = ?", (user["id"],))
                for s in body["skills"][:15]:
                    conn.execute("INSERT OR IGNORE INTO user_skills (user_id, skill) VALUES (?,?)", (user["id"], str(s).strip().lower()))
            if "categoryIds" in body and isinstance(body["categoryIds"], list):
                conn.execute("UPDATE user_preferences SET preferred_category_ids = ?, updated_at = ? WHERE user_id = ?", (json.dumps(body["categoryIds"]), iso_now(), user["id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    return get_me(user)


@app.patch("/api/v1/users/me/availability")
def update_availability(body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    status = body.get("availabilityStatus")
    if status and status not in ("AVAILABLE", "BUSY", "UNAVAILABLE", "REMOTE_ONLY"):
        raise HTTPException(status_code=400, detail="Invalid availabilityStatus")
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if status:
                conn.execute("UPDATE profiles SET availability_status = ?, updated_at = ? WHERE id = ?", (status, iso_now(), user["id"]))
            if "windows" in body and isinstance(body["windows"], list):
                conn.execute("DELETE FROM user_availability WHERE user_id = ?", (user["id"],))
                for w in body["windows"]:
                    conn.execute("INSERT INTO user_availability (id, user_id, start_at, end_at) VALUES (?,?,?,?)", (str(uuid.uuid4()), user["id"], w["startAt"], w["endAt"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    return {"status": "updated", "availabilityStatus": status or user["availability_status"]}


@app.get("/api/v1/verification/status")
def verification_status(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM student_verifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 5", (user["id"],)).fetchall()
        return {"status": user["verification_status"], "history": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/verification/submit")
def verification_submit(req: VerifyReq, user: Dict[str, Any] = Depends(get_current_user)):
    next_status = "PENDING"
    if req.method == "DEMO_SYNTHETIC":
        if not (DEMO_MODE and ALLOW_SYNTHETIC_VERIFICATION):
            raise HTTPException(status_code=403, detail="Synthetic demo verification disabled outside demonstration mode")
        next_status = "VERIFIED"
    now = iso_now()
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO student_verifications (id, user_id, method, status, institutional_email, created_at) VALUES (?,?,?,?,?,?)",
                (str(uuid.uuid4()), user["id"], req.method, next_status, req.institutionalEmail, now),
            )
            conn.execute("UPDATE profiles SET verification_status = ?, updated_at = ? WHERE id = ?", (next_status, now, user["id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    return {"status": next_status, "method": req.method}


@app.post("/api/v1/users/{target_id}/block")
def block_user(target_id: str, body: Dict[str, Any] = {}, user: Dict[str, Any] = Depends(get_current_user)):
    if target_id == user["id"]:
        raise HTTPException(status_code=400, detail="Cannot block yourself")
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR IGNORE INTO blocked_users (blocker_id, blocked_id, reason, created_at) VALUES (?,?,?,?)", (user["id"], target_id, body.get("reason"), iso_now()))
            conn.execute("COMMIT")
        finally:
            conn.close()
    return {"blocked": True, "targetId": target_id}


# ==============================================================================
# MARKETPLACE TASKS, DYNAMIC PRICING & ATOMIC ACCEPTANCE
# ==============================================================================
@app.post("/api/v1/tasks")
def create_task(req: CreateTaskReq, user: Dict[str, Any] = Depends(get_current_user)):
    if user["verification_status"] != "VERIFIED":
        raise HTTPException(status_code=403, detail="Only verified students can create service requests")
    combined = f"{req.title} {req.description}".lower()
    for kw in PROHIBITED_KEYWORDS:
        if kw in combined:
            raise HTTPException(status_code=400, detail=f"Prohibited service request content: '{kw}'")
    tid = str(uuid.uuid4())
    now = iso_now()
    expires_at = req.expiresAt or (utcnow() + timedelta(hours=24)).isoformat()
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cat = conn.execute("SELECT id FROM categories WHERE id = ? AND is_active = 1", (req.categoryId,)).fetchone()
            if not cat:
                raise HTTPException(status_code=400, detail="Invalid or inactive categoryId")
            conn.execute(
                """INSERT INTO tasks (id, requester_id, category_id, college_id, title, description, initial_price_paise,
                   current_price_paise, currency, price_version, preferred_start_at, estimated_duration_minutes,
                   completion_deadline_at, expires_at, service_mode, visibility_scope, selected_college_ids,
                   synthetic_zone_code, synthetic_lat, synthetic_lng, category_fields, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'INR',1,?,?,?,?,?,?,?,?,?,?,?,'DRAFT',?,?)""",
                (tid, user["id"], req.categoryId, user["college_id"], req.title, req.description,
                 req.initialPricePaise, req.initialPricePaise, req.preferredStartAt, req.estimatedDurationMinutes,
                 req.completionDeadlineAt, expires_at, req.serviceMode, req.visibilityScope,
                 json.dumps(req.selectedCollegeIds), user["synthetic_zone_code"], user["synthetic_lat"], user["synthetic_lng"],
                 json.dumps(req.categoryFields), now, now),
            )
            for s in req.requiredSkills[:15]:
                conn.execute("INSERT OR IGNORE INTO task_required_skills (task_id, skill) VALUES (?,?)", (tid, s.strip().lower()))
            conn.execute("COMMIT")
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            return dict(row)
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/tasks/{task_id}/publish")
def publish_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can publish")
            if task["status"] != "DRAFT":
                raise HTTPException(status_code=409, detail=f"Cannot publish task in status {task['status']}")
            conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = ? WHERE id = ?", (iso_now(), task_id))
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/tasks")
def list_tasks(categoryId: Optional[str] = None, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        sql = "SELECT * FROM tasks WHERE status = 'OPEN' AND expires_at > ?"
        params: List[Any] = [iso_now()]
        if categoryId:
            sql += " AND category_id = ?"
            params.append(categoryId)
        sql += " ORDER BY created_at DESC LIMIT 50"
        return {"items": [dict(r) for r in conn.execute(sql, params).fetchall()]}
    finally:
        conn.close()


@app.get("/api/v1/tasks/{task_id}")
def get_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        t = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Task not found")
        skills = [r["skill"] for r in conn.execute("SELECT skill FROM task_required_skills WHERE task_id = ?", (task_id,)).fetchall()]
        return {**dict(t), "requiredSkills": skills}
    finally:
        conn.close()


@app.post("/api/v1/tasks/{task_id}/increase-price")
def increase_price(task_id: str, req: IncreasePriceReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can increase price")
            if task["status"] != "OPEN":
                raise HTTPException(status_code=409, detail="Price can only be increased while OPEN")
            if task["price_version"] != req.expectedPriceVersion:
                raise HTTPException(status_code=409, detail={"message": "Stale price version", "currentPriceVersion": task["price_version"], "currentPricePaise": task["current_price_paise"]})
            if req.newPricePaise <= task["current_price_paise"]:
                raise HTTPException(status_code=400, detail="New price must be strictly greater than current price")

            next_ver = task["price_version"] + 1
            now = iso_now()
            conn.execute("UPDATE tasks SET current_price_paise = ?, price_version = ?, updated_at = ? WHERE id = ?", (req.newPricePaise, next_ver, now, task_id))
            conn.execute(
                "INSERT INTO task_price_history (id, task_id, previous_price_paise, new_price_paise, revision_number, author_id, created_at) VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), task_id, task["current_price_paise"], req.newPricePaise, next_ver, user["id"], now),
            )
            # Notify invited providers in realtime
            invited = conn.execute("SELECT provider_id FROM task_invitations WHERE task_id = ?", (task_id,)).fetchall()
            for inv in invited:
                emit_notification(conn, inv["provider_id"], "TASK_PRICE_INCREASED", "Price Increased", f"Offered price updated to ₹{req.newPricePaise/100:.0f}", {"taskId": task_id, "newPricePaise": req.newPricePaise, "priceVersion": next_ver}, dedupe_key=f"price-{task_id}-v{next_ver}")
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/tasks/{task_id}/price-history")
def get_price_history(task_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM task_price_history WHERE task_id = ? ORDER BY revision_number ASC", (task_id,)).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/tasks/{task_id}/invitations")
def invite_provider(task_id: str, body: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    provider_id = body.get("providerId")
    if not provider_id or provider_id == user["id"]:
        raise HTTPException(status_code=400, detail="Valid providerId required")
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task or task["requester_id"] != user["id"] or task["status"] != "OPEN":
                raise HTTPException(status_code=403, detail="Cannot invite for this task")
            inv_id = str(uuid.uuid4())
            conn.execute(
                "INSERT OR IGNORE INTO task_invitations (id, task_id, requester_id, provider_id, status, created_at) VALUES (?,?,?,?,'SENT',?)",
                (inv_id, task_id, user["id"], provider_id, iso_now()),
            )
            emit_notification(conn, provider_id, "PROVIDER_INVITATION", "New Service Invitation", f"You were invited to '{task['title']}'", {"taskId": task_id}, dedupe_key=f"inv-{task_id}-{provider_id}")
            conn.execute("COMMIT")
            return {"invitationId": inv_id, "taskId": task_id, "providerId": provider_id, "status": "SENT"}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/tasks/{task_id}/accept")
def accept_task(task_id: str, req: AcceptTaskReq, user: Dict[str, Any] = Depends(get_current_user)):
    if user["verification_status"] != "VERIFIED":
        raise HTTPException(status_code=403, detail="Only verified students can accept tasks")
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Idempotency check
            idem = conn.execute("SELECT response_json FROM idempotency_keys WHERE key = ?", (req.idempotencyKey,)).fetchone()
            if idem:
                conn.execute("ROLLBACK")
                return json.loads(idem["response_json"])

            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise HTTPException(status_code=404, detail="Task not found")
            if task["requester_id"] == user["id"]:
                raise HTTPException(status_code=403, detail="Cannot accept your own request")
            if task["status"] != "OPEN":
                raise HTTPException(status_code=409, detail="Task has already been reserved or is no longer open")
            if task["expires_at"] <= iso_now():
                raise HTTPException(status_code=409, detail="Task has expired")
            if task["price_version"] != req.expectedPriceVersion:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "Stale price version", "currentPricePaise": task["current_price_paise"], "currentPriceVersion": task["price_version"]},
                )

            # Check blocked relationship
            blk = conn.execute(
                "SELECT 1 FROM blocked_users WHERE (blocker_id = ? AND blocked_id = ?) OR (blocker_id = ? AND blocked_id = ?)",
                (user["id"], task["requester_id"], task["requester_id"], user["id"]),
            ).fetchone()
            if blk:
                raise HTTPException(status_code=403, detail="Blocked relationship prevents acceptance")

            # Server-side scheduling conflict detection (interval overlap)
            start_dt = datetime.fromisoformat(task["preferred_start_at"].replace("Z", "+00:00"))
            end_dt = start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))
            start_iso, end_iso = start_dt.isoformat(), end_dt.isoformat()
            overlap = conn.execute(
                """SELECT id FROM orders WHERE provider_id = ?
                   AND status IN ('RESERVED','AWAITING_COMMITMENTS','CONFIRMED','IN_PROGRESS','COMPLETION_SUBMITTED')
                   AND scheduled_start_at < ? AND scheduled_end_at > ?""",
                (user["id"], end_iso, start_iso),
            ).fetchone()
            if overlap:
                raise HTTPException(status_code=409, detail="Provider has an overlapping active booking")

            policy = conn.execute("SELECT * FROM financial_policy_versions WHERE is_active = 1 LIMIT 1").fetchone()
            deposit_paise = round_half_up_bps(int(task["current_price_paise"]), int(policy["provider_deposit_bps"]))
            commission_paise = round_half_up_bps(int(task["current_price_paise"]), int(policy["success_commission_bps"]))
            res_exp = (utcnow() + timedelta(seconds=RESERVATION_TIMEOUT_SEC)).isoformat()
            now = iso_now()

            # Atomic conditional update
            cur = conn.execute(
                "UPDATE tasks SET status = 'RESERVED', updated_at = ? WHERE id = ? AND status = 'OPEN' AND price_version = ?",
                (now, task_id, req.expectedPriceVersion),
            )
            if cur.rowcount != 1:
                raise HTTPException(status_code=409, detail="Concurrent acceptance conflict")

            oid = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO orders (id, task_id, requester_id, provider_id, category_id, status, reservation_expires_at,
                   scheduled_start_at, scheduled_end_at, created_at, updated_at)
                   VALUES (?,?,?,?,?,'AWAITING_COMMITMENTS',?,?,?,?,?)""",
                (oid, task_id, task["requester_id"], user["id"], task["category_id"], res_exp, start_iso, end_iso, now, now),
            )
            conn.execute(
                """INSERT INTO order_terms_snapshots (order_id, accepted_price_paise, deposit_bps, deposit_amount_paise,
                   success_commission_bps, success_commission_paise, compensation_bps, financial_policy_version,
                   service_title, service_description, completion_deadline_at, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (oid, task["current_price_paise"], policy["provider_deposit_bps"], deposit_paise,
                 policy["success_commission_bps"], commission_paise, policy["requester_compensation_bps"],
                 policy["version"], task["title"], task["description"], task["completion_deadline_at"], now),
            )
            conn.execute(
                "INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), oid, None, "AWAITING_COMMITMENTS", user["id"], "Provider accepted request", now),
            )
            conn.execute(
                "INSERT INTO payments (id, order_id, payer_id, amount_paise, fee_paise, status, created_at) VALUES (?,?,?,?,?,'PENDING',?)",
                (str(uuid.uuid4()), oid, task["requester_id"], task["current_price_paise"], commission_paise, now),
            )
            conn.execute(
                "INSERT INTO security_deposits (id, order_id, provider_id, amount_paise, deposit_bps, status, created_at) VALUES (?,?,?,?,?,'PENDING',?)",
                (str(uuid.uuid4()), oid, user["id"], deposit_paise, policy["provider_deposit_bps"], now),
            )
            emit_notification(conn, task["requester_id"], "TASK_ACCEPTED", "Request Accepted", f"{user['display_name']} accepted '{task['title']}'. Confirm simulated payment.", {"orderId": oid, "taskId": task_id}, dedupe_key=f"acc-{oid}")
            emit_notification(conn, user["id"], "DEPOSIT_REQUIRED", "Confirm Security Deposit", f"Confirm ₹{deposit_paise/100:.0f} simulated security deposit to activate booking.", {"orderId": oid}, dedupe_key=f"dep-req-{oid}")

            resp = {
                "orderId": oid,
                "taskId": task_id,
                "status": "AWAITING_COMMITMENTS",
                "acceptedPricePaise": task["current_price_paise"],
                "depositAmountPaise": deposit_paise,
                "successCommissionPaise": commission_paise,
                "reservationExpiresAt": res_exp,
            }
            conn.execute("INSERT INTO idempotency_keys (key, actor_id, operation, response_json, created_at) VALUES (?,?,?,?,?)", (req.idempotencyKey, user["id"], "ACCEPT_TASK", json.dumps(resp), now))
            conn.execute("COMMIT")
            return resp
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


# ==============================================================================
# 5-STAGE BIDIRECTIONAL MATCHING ENGINE
# ==============================================================================
@app.get("/api/v1/matching/feed")
def matching_feed(
    sort: str = Query("recommended"),
    categoryId: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
):
    conn = get_conn()
    try:
        # Stage A: Indexed SQL candidate generation
        user_skills = {r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = ?", (user["id"],)).fetchall()}
        pref = conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user["id"],)).fetchone()
        pref_cats = set(json.loads(pref["preferred_category_ids"])) if pref else set()
        min_pref_price = pref["min_preferred_price_paise"] if pref else 2000
        user_city = conn.execute("SELECT city FROM colleges WHERE id = ?", (user["college_id"],)).fetchone()["city"]

        sql = """
            SELECT t.*, c.name AS category_name, col.city AS task_city
            FROM tasks t
            JOIN categories c ON c.id = t.category_id
            JOIN colleges col ON col.id = t.college_id
            WHERE t.status = 'OPEN' AND t.expires_at > ? AND t.requester_id != ?
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users b
                  WHERE (b.blocker_id = ? AND b.blocked_id = t.requester_id)
                     OR (b.blocker_id = t.requester_id AND b.blocked_id = ?)
              )
        """
        params: List[Any] = [iso_now(), user["id"], user["id"], user["id"]]
        if categoryId:
            sql += " AND t.category_id = ?"
            params.append(categoryId)
        sql += " ORDER BY t.created_at DESC LIMIT 200"
        candidates = conn.execute(sql, params).fetchall()

        results = []
        now_dt = utcnow()
        for t in candidates:
            # Visibility scope eligibility
            scope = t["visibility_scope"]
            if scope == "SAME_COLLEGE" and t["college_id"] != user["college_id"]:
                continue
            if scope == "SELECTED_COLLEGES":
                sel = set(json.loads(t["selected_college_ids"]))
                if user["college_id"] not in sel and t["college_id"] != user["college_id"]:
                    continue
            if scope == "CITY_WIDE" and t["task_city"] != user_city:
                continue

            # Stage B & C: Feature computation & weighted scoring
            req_skills = {r["skill"] for r in conn.execute("SELECT skill FROM task_required_skills WHERE task_id = ?", (t["id"],)).fetchall()}
            cat_rel = 1.0 if (t["category_id"] in pref_cats or not pref_cats) else 0.4
            skill_rel = (len(user_skills & req_skills) / len(req_skills)) if req_skills else 0.5
            avail_comp = 1.0 if user["availability_status"] in ("AVAILABLE", "REMOTE_ONLY") else 0.3
            age_hours = max(0.0, (now_dt - datetime.fromisoformat(t["created_at"].replace("Z", "+00:00"))).total_seconds() / 3600.0)
            freshness = math.exp(-age_hours / 24.0)
            price_comp = min(1.0, t["current_price_paise"] / max(1, min_pref_price)) if min_pref_price else 0.5

            dist_km = None
            prox_score = 0.5
            if t["service_mode"] != "REMOTE" and user["synthetic_lat"] is not None and t["synthetic_lat"] is not None:
                dist_km = haversine_km(user["synthetic_lat"], user["synthetic_lng"], t["synthetic_lat"], t["synthetic_lng"])
                prox_score = math.exp(-dist_km / PROXIMITY_SCALE_KM)

            if t["service_mode"] == "REMOTE":
                # Redistribute 0.15 proximity weight proportionally across remaining 0.85
                score = (0.25 * cat_rel + 0.20 * skill_rel + 0.20 * avail_comp + 0.10 * freshness + 0.10 * price_comp) / 0.85
            else:
                score = 0.25 * cat_rel + 0.20 * skill_rel + 0.20 * avail_comp + 0.15 * prox_score + 0.10 * freshness + 0.10 * price_comp

            results.append({
                **dict(t),
                "requiredSkills": sorted(req_skills),
                "matchScore": round(score, 6),
                "distanceKm": round(dist_km, 3) if dist_km is not None else None,
            })

        # Stage D: Deterministic sorting
        if sort == "newest":
            results.sort(key=lambda x: (x["created_at"], x["id"]), reverse=True)
        elif sort == "highest_price":
            results.sort(key=lambda x: (x["current_price_paise"], x["created_at"], x["id"]), reverse=True)
        elif sort == "lowest_price":
            results.sort(key=lambda x: (x["current_price_paise"], x["created_at"], x["id"]))
        else:
            results.sort(key=lambda x: (x["matchScore"], x["created_at"], x["id"]), reverse=True)

        return {"sort": sort, "items": results[:limit]}
    finally:
        conn.close()


@app.get("/api/v1/matching/tasks/{task_id}/providers")
def recommended_providers(
    task_id: str,
    sort: str = Query("recommended"),
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
):
    conn = get_conn()
    try:
        task = conn.execute("SELECT t.*, col.city AS task_city FROM tasks t JOIN colleges col ON col.id = t.college_id WHERE t.id = ?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        req_skills = {r["skill"] for r in conn.execute("SELECT skill FROM task_required_skills WHERE task_id = ?", (task_id,)).fetchall()}
        start_dt = datetime.fromisoformat(task["preferred_start_at"].replace("Z", "+00:00"))
        end_iso = (start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))).isoformat()
        start_iso = start_dt.isoformat()

        # Stage A: Indexed candidate generation (bounded)
        sql = """
            SELECT p.id, p.display_name, p.verification_status, p.college_id, col.name AS college_name, col.city AS college_city,
                   p.availability_status, p.synthetic_zone_code, p.synthetic_lat, p.synthetic_lng,
                   COALESCE(pcs.avg_rating, 0.0) AS avg_rating,
                   COALESCE(pcs.bayesian_rating, ?) AS bayesian_rating,
                   COALESCE(pcs.review_count, 0) AS review_count,
                   COALESCE(pcs.completed_order_count, 0) AS completed_count,
                   COALESCE(pcs.completion_reliability, 0.8) AS completion_reliability,
                   COALESCE(pcs.response_reliability, 0.8) AS response_reliability
            FROM profiles p
            JOIN colleges col ON col.id = p.college_id
            LEFT JOIN provider_category_statistics pcs ON pcs.provider_id = p.id AND pcs.category_id = ?
            WHERE p.id != ? AND p.is_active = 1 AND p.marketplace_restricted = 0
              AND p.verification_status = 'VERIFIED' AND p.role = 'STUDENT'
              AND p.availability_status != 'UNAVAILABLE'
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users b
                  WHERE (b.blocker_id = ? AND b.blocked_id = p.id) OR (b.blocker_id = p.id AND b.blocked_id = ?)
              )
              AND NOT EXISTS (
                  SELECT 1 FROM orders o
                  WHERE o.provider_id = p.id
                    AND o.status IN ('RESERVED','AWAITING_COMMITMENTS','CONFIRMED','IN_PROGRESS','COMPLETION_SUBMITTED')
                    AND o.scheduled_start_at < ? AND o.scheduled_end_at > ?
              )
            ORDER BY COALESCE(pcs.bayesian_rating, ?) DESC
            LIMIT 250
        """
        candidates = conn.execute(sql, (BAYESIAN_C, task["category_id"], task["requester_id"], task["requester_id"], task["requester_id"], end_iso, start_iso, BAYESIAN_C)).fetchall()

        scored = []
        for p in candidates:
            scope = task["visibility_scope"]
            if scope == "SAME_COLLEGE" and p["college_id"] != task["college_id"]:
                continue
            if scope == "CITY_WIDE" and p["college_city"] != task["task_city"]:
                continue
            if scope == "SELECTED_COLLEGES":
                sel = set(json.loads(task["selected_college_ids"]))
                if p["college_id"] not in sel and p["college_id"] != task["college_id"]:
                    continue

            p_skills = {r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = ?", (p["id"],)).fetchall()}
            cat_rep_norm = max(0.0, min(1.0, p["bayesian_rating"] / 5.0))
            skill_rel = (len(p_skills & req_skills) / len(req_skills)) if req_skills else 0.5
            avail_comp = 1.0 if p["availability_status"] == "AVAILABLE" else (0.9 if p["availability_status"] == "REMOTE_ONLY" and task["service_mode"] == "REMOTE" else 0.4)
            comp_rel = float(p["completion_reliability"])
            resp_rel = float(p["response_reliability"])

            dist_km = 999.0
            prox_band = "Remote / Cross-College"
            prox_score = 0.5
            if p["synthetic_lat"] is not None and task["synthetic_lat"] is not None:
                dist_km = haversine_km(task["synthetic_lat"], task["synthetic_lng"], p["synthetic_lat"], p["synthetic_lng"])
                prox_score = math.exp(-dist_km / PROXIMITY_SCALE_KM)
                if p["synthetic_zone_code"] and p["synthetic_zone_code"] == task["synthetic_zone_code"]:
                    prox_band = "Same Campus Zone (<350m)"
                elif p["college_id"] == task["college_id"]:
                    prox_band = "Same Campus (<1.5 km)"
                elif dist_km <= 5.0:
                    prox_band = "Nearby College Zone (<5 km)"

            if task["service_mode"] == "REMOTE":
                # Redistribute 0.20 proximity weight proportionally over remaining 0.80
                match_score = (0.25 * cat_rep_norm + 0.20 * avail_comp + 0.15 * skill_rel + 0.15 * comp_rel + 0.05 * resp_rel) / 0.80
            else:
                match_score = 0.25 * cat_rep_norm + 0.20 * prox_score + 0.20 * avail_comp + 0.15 * skill_rel + 0.15 * comp_rel + 0.05 * resp_rel

            scored.append({
                "providerId": p["id"],
                "displayName": p["display_name"],
                "verificationStatus": p["verification_status"],
                "collegeId": p["college_id"],
                "collegeName": p["college_name"],
                "categoryId": task["category_id"],
                "categoryRating": round(float(p["avg_rating"]), 2),
                "bayesianRating": round(float(p["bayesian_rating"]), 4),
                "categoryReviewCount": int(p["review_count"]),
                "categoryCompletedCount": int(p["completed_count"]),
                "skills": sorted(p_skills),
                "availabilityStatus": p["availability_status"],
                "proximityBand": prox_band,
                "syntheticDistanceKm": round(dist_km, 3),
                "completionReliability": round(comp_rel, 4),
                "matchScore": round(match_score, 6),
            })

        if sort == "nearest":
            scored.sort(key=lambda x: (x["syntheticDistanceKm"], -x["matchScore"], x["providerId"]))
        elif sort == "highest_rating":
            scored.sort(key=lambda x: (-x["bayesianRating"], -x["categoryCompletedCount"], x["providerId"]))
        elif sort == "most_reliable":
            scored.sort(key=lambda x: (-x["completionReliability"], -x["matchScore"], x["providerId"]))
        else:
            scored.sort(key=lambda x: (-x["matchScore"], -x["bayesianRating"], x["providerId"]))

        return {"taskId": task_id, "sort": sort, "items": scored[:limit]}
    finally:
        conn.close()


# ==============================================================================
# ORDERS, SIMULATED DUAL COMMITMENTS, SETTLEMENTS & LEDGER
# ==============================================================================
def _check_activate_order(conn: sqlite3.Connection, order_id: str) -> bool:
    p = conn.execute("SELECT status FROM payments WHERE order_id = ?", (order_id,)).fetchone()
    d = conn.execute("SELECT status FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
    if p and d and p["status"] == "CONFIRMED" and d["status"] == "HELD_IN_SIMULATION":
        now = iso_now()
        o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if o["status"] == "AWAITING_COMMITMENTS":
            conn.execute("UPDATE orders SET status = 'CONFIRMED', updated_at = ? WHERE id = ?", (now, order_id))
            conn.execute("UPDATE tasks SET status = 'BOOKED', updated_at = ? WHERE id = ?", (now, o["task_id"]))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, reason, created_at) VALUES (?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, "AWAITING_COMMITMENTS", "CONFIRMED", "Both simulated commitments confirmed", now))
            # Create authorized private conversation
            cid = str(uuid.uuid4())
            conn.execute("INSERT OR IGNORE INTO conversations (id, order_id, created_at) VALUES (?,?,?)", (cid, order_id, now))
            conv = conn.execute("SELECT id FROM conversations WHERE order_id = ?", (order_id,)).fetchone()
            conn.execute("INSERT OR IGNORE INTO conversation_members (conversation_id, user_id) VALUES (?,?)", (conv["id"], o["requester_id"]))
            conn.execute("INSERT OR IGNORE INTO conversation_members (conversation_id, user_id) VALUES (?,?)", (conv["id"], o["provider_id"]))
            emit_notification(conn, o["requester_id"], "BOTH_COMMITMENTS_CONFIRMED", "Order Confirmed", "Both simulated commitments confirmed. Chat is now open.", {"orderId": order_id, "conversationId": conv["id"]}, dedupe_key=f"conf-req-{order_id}")
            emit_notification(conn, o["provider_id"], "BOTH_COMMITMENTS_CONFIRMED", "Order Confirmed", "Both simulated commitments confirmed. You can now start the service.", {"orderId": order_id, "conversationId": conv["id"]}, dedupe_key=f"conf-prov-{order_id}")
            return True
    return False


def _execute_settlement(conn: sqlite3.Connection, order_id: str, outcome: str, idempotency_key: str) -> Dict[str, Any]:
    existing = conn.execute("SELECT * FROM settlements WHERE order_id = ?", (order_id,)).fetchone()
    if existing:
        return dict(existing)

    o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
    P = int(terms["accepted_price_paise"])
    D = int(terms["deposit_amount_paise"])
    F = int(terms["success_commission_paise"])
    comp_bps = int(terms["compensation_bps"])

    req_acct = ensure_account(conn, f"USER:{o['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["requester_id"])
    prov_acct = ensure_account(conn, f"USER:{o['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["provider_id"])
    svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
    dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)
    fee_esc = ensure_account(conn, f"ORDER:{order_id}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=order_id)
    plat_suc = ensure_account(conn, "PLATFORM:SUCCESS_FEE", "PLATFORM_SUCCESS_FEE")
    plat_def = ensure_account(conn, "PLATFORM:DEFAULT_ALLOCATION", "PLATFORM_DEFAULT_ALLOCATION")

    entries: List[Dict[str, Any]] = []
    prov_earn = prov_dep_ret = req_ref = req_comp = plat_s = plat_d = 0

    if outcome == "SUCCESSFUL_COMPLETION":
        prov_earn = P
        prov_dep_ret = D
        plat_s = F
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": P})
        if D > 0:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": D})
        if F > 0:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": plat_suc, "entry_type": "CREDIT", "amount_paise": F})
        dep_next = "RETURNED"
        ord_next = "SETTLED"
        task_next = "COMPLETED"

    elif outcome == "PROVIDER_DEFAULT":
        req_ref = P + F
        req_comp = round_half_up_bps(D, comp_bps)
        plat_d = D - req_comp
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": P})
        if F > 0:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": F})
        if D > 0:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            if req_comp > 0:
                entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": req_comp})
            if plat_d > 0:
                entries.append({"account_id": plat_def, "entry_type": "CREDIT", "amount_paise": plat_d})
        dep_next = "FORFEITED"
        ord_next = "REFUNDED"
        task_next = "CANCELLED"

    elif outcome in ("NO_FAULT_CANCELLATION", "REQUESTER_CANCELLATION"):
        req_ref = P + F
        prov_dep_ret = D
        entries.append({"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": P})
        entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": P})
        if F > 0:
            entries.append({"account_id": fee_esc, "entry_type": "DEBIT", "amount_paise": F})
            entries.append({"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": F})
        if D > 0:
            entries.append({"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": D})
            entries.append({"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": D})
        dep_next = "RETURNED"
        ord_next = "REFUNDED"
        task_next = "CANCELLED"
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported settlement outcome: {outcome}")

    # Strict conservation check before writing
    assert (P + D + F) == (prov_earn + prov_dep_ret + req_ref + req_comp + plat_s + plat_d), "Conservation invariant failed"

    tg_id = post_double_entry(
        conn,
        tx_type=f"SETTLEMENT_{outcome}",
        description=f"Order {order_id} settlement: {outcome}",
        entries=entries,
        order_id=order_id,
        policy_version=terms["financial_policy_version"],
        idempotency_key=idempotency_key,
    )
    now = iso_now()
    sid = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO settlements (id, order_id, outcome, provider_service_earnings_paise, provider_deposit_returned_paise,
           requester_refund_paise, requester_compensation_paise, platform_success_allocation_paise, platform_default_allocation_paise,
           transaction_group_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (sid, order_id, outcome, prov_earn, prov_dep_ret, req_ref, req_comp, plat_s, plat_d, tg_id, now),
    )
    conn.execute("UPDATE security_deposits SET status = ?, resolved_at = ? WHERE order_id = ?", (dep_next, now, order_id))
    conn.execute("UPDATE payments SET status = ? WHERE order_id = ?", ("CONFIRMED" if outcome == "SUCCESSFUL_COMPLETION" else "REFUNDED", order_id))
    conn.execute("UPDATE orders SET status = ?, settled_at = ?, updated_at = ? WHERE id = ?", (ord_next, now, now, order_id))
    conn.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?", (task_next, now, o["task_id"]))
    conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, reason, created_at) VALUES (?,?,?,?,?,?)",
                 (str(uuid.uuid4()), order_id, o["status"], ord_next, f"Settled via {outcome}", now))

    # Update provider reputation stats if completion or confirmed provider default
    if outcome in ("SUCCESSFUL_COMPLETION", "PROVIDER_DEFAULT"):
        update_reputation_stats(conn, o["provider_id"], o["category_id"])

    emit_notification(conn, o["requester_id"], "SETTLEMENT_COMPLETED", "Simulated Settlement Complete", f"Outcome: {outcome}", {"orderId": order_id, "outcome": outcome}, dedupe_key=f"set-req-{order_id}")
    emit_notification(conn, o["provider_id"], "SETTLEMENT_COMPLETED", "Simulated Settlement Complete", f"Outcome: {outcome}", {"orderId": order_id, "outcome": outcome}, dedupe_key=f"set-prov-{order_id}")
    return dict(conn.execute("SELECT * FROM settlements WHERE id = ?", (sid,)).fetchone())


@app.post("/api/v1/orders/{order_id}/simulate-payment")
def simulate_payment(order_id: str, req: CommitReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only the requester can confirm simulated payment")
            p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
            if p["status"] == "CONFIRMED":
                conn.execute("ROLLBACK")
                return {"orderId": order_id, "paymentStatus": "CONFIRMED", "idempotentReplay": True}
            if o["status"] != "AWAITING_COMMITMENTS":
                raise HTTPException(status_code=409, detail=f"Order not awaiting commitments (status={o['status']})")

            terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
            req_acct = ensure_account(conn, f"USER:{user['id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=user["id"])
            svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
            fee_esc = ensure_account(conn, f"ORDER:{order_id}:FEE_ESCROW", "ORDER_FEE_ESCROW", order_id=order_id)

            entries = [
                {"account_id": req_acct, "entry_type": "DEBIT", "amount_paise": p["amount_paise"] + p["fee_paise"]},
                {"account_id": svc_esc, "entry_type": "CREDIT", "amount_paise": p["amount_paise"]},
            ]
            if p["fee_paise"] > 0:
                entries.append({"account_id": fee_esc, "entry_type": "CREDIT", "amount_paise": p["fee_paise"]})

            tg_id = post_double_entry(
                conn, "SIMULATED_PAYMENT_COMMITMENT", f"Requester payment for order {order_id}",
                entries, order_id=order_id, policy_version=terms["financial_policy_version"], idempotency_key=f"pay-{order_id}",
            )
            conn.execute("UPDATE payments SET status = 'CONFIRMED', transaction_group_id = ?, confirmed_at = ? WHERE order_id = ?", (tg_id, iso_now(), order_id))
            activated = _check_activate_order(conn, order_id)
            conn.execute("COMMIT")
            return {"orderId": order_id, "paymentStatus": "CONFIRMED", "orderActivated": activated, "transactionGroupId": tg_id}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/simulate-deposit")
def simulate_deposit(order_id: str, req: CommitReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["provider_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only the provider can confirm security deposit")
            d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
            if d["status"] == "HELD_IN_SIMULATION":
                conn.execute("ROLLBACK")
                return {"orderId": order_id, "depositStatus": "HELD_IN_SIMULATION", "idempotentReplay": True}
            if o["status"] != "AWAITING_COMMITMENTS":
                raise HTTPException(status_code=409, detail=f"Order not awaiting commitments (status={o['status']})")

            terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
            prov_acct = ensure_account(conn, f"USER:{user['id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=user["id"])
            dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)

            tg_id = post_double_entry(
                conn, "SIMULATED_DEPOSIT_COMMITMENT", f"Provider security deposit for order {order_id}",
                [
                    {"account_id": prov_acct, "entry_type": "DEBIT", "amount_paise": d["amount_paise"]},
                    {"account_id": dep_esc, "entry_type": "CREDIT", "amount_paise": d["amount_paise"]},
                ],
                order_id=order_id, policy_version=terms["financial_policy_version"], idempotency_key=f"dep-{order_id}",
            )
            conn.execute("UPDATE security_deposits SET status = 'HELD_IN_SIMULATION', transaction_group_id = ?, confirmed_at = ? WHERE order_id = ?", (tg_id, iso_now(), order_id))
            activated = _check_activate_order(conn, order_id)
            conn.execute("COMMIT")
            return {"orderId": order_id, "depositStatus": "HELD_IN_SIMULATION", "orderActivated": activated, "transactionGroupId": tg_id}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/orders")
def list_orders(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        rows = conn.execute(
            """SELECT o.*, s.accepted_price_paise, s.deposit_amount_paise, s.service_title,
                      p.status AS payment_status, d.status AS deposit_status, c.id AS conversation_id
               FROM orders o
               JOIN order_terms_snapshots s ON s.order_id = o.id
               LEFT JOIN payments p ON p.order_id = o.id
               LEFT JOIN security_deposits d ON d.order_id = o.id
               LEFT JOIN conversations c ON c.order_id = o.id
               WHERE o.requester_id = ? OR o.provider_id = ?
               ORDER BY o.created_at DESC""",
            (user["id"], user["id"]),
        ).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/orders/{order_id}")
def get_order(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if o["requester_id"] != user["id"] and o["provider_id"] != user["id"] and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized order access")
        terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
        p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
        d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
        conv = conn.execute("SELECT id FROM conversations WHERE order_id = ?", (order_id,)).fetchone()
        return {
            **dict(o),
            "terms": dict(terms) if terms else None,
            "payment": dict(p) if p else None,
            "deposit": dict(d) if d else None,
            "conversationId": conv["id"] if conv else None,
        }
    finally:
        conn.close()


@app.post("/api/v1/orders/{order_id}/start")
def start_order(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["provider_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only assigned provider can start service")
            if o["status"] != "CONFIRMED":
                raise HTTPException(status_code=409, detail=f"Cannot start order in status {o['status']}")
            now = iso_now()
            conn.execute("UPDATE orders SET status = 'IN_PROGRESS', started_at = ?, updated_at = ? WHERE id = ?", (now, now, order_id))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, "CONFIRMED", "IN_PROGRESS", user["id"], "Provider started service", now))
            emit_notification(conn, o["requester_id"], "SERVICE_STARTED", "Service Started", "Provider has started your service.", {"orderId": order_id}, dedupe_key=f"start-{order_id}")
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "IN_PROGRESS"}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/complete")
def submit_completion(order_id: str, req: CompleteOrderReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["provider_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only assigned provider can submit completion")
            if o["status"] != "IN_PROGRESS":
                raise HTTPException(status_code=409, detail=f"Cannot submit completion in status {o['status']}")
            now = iso_now()
            conn.execute("UPDATE orders SET status = 'COMPLETION_SUBMITTED', completion_submitted_at = ?, completion_notes = ?, updated_at = ? WHERE id = ?",
                         (now, req.completionNotes, now, order_id))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, "IN_PROGRESS", "COMPLETION_SUBMITTED", user["id"], req.completionNotes, now))
            emit_notification(conn, o["requester_id"], "COMPLETION_SUBMITTED", "Completion Submitted", "Please review and confirm completion.", {"orderId": order_id}, dedupe_key=f"comp-sub-{order_id}")
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "COMPLETION_SUBMITTED"}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/confirm")
def confirm_completion(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only requester can confirm completion")
            if o["status"] == "SETTLED":
                s = conn.execute("SELECT * FROM settlements WHERE order_id = ?", (order_id,)).fetchone()
                conn.execute("ROLLBACK")
                return {"orderId": order_id, "status": "SETTLED", "settlement": dict(s), "idempotentReplay": True}
            if o["status"] != "COMPLETION_SUBMITTED":
                raise HTTPException(status_code=409, detail=f"Cannot confirm completion in status {o['status']}")
            conn.execute("UPDATE orders SET completed_at = ? WHERE id = ?", (iso_now(), order_id))
            settlement = _execute_settlement(conn, order_id, "SUCCESSFUL_COMPLETION", f"settle-success-{order_id}")
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "SETTLED", "settlement": settlement}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/cancel")
def cancel_order(order_id: str, body: Dict[str, Any] = {}, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["requester_id"] != user["id"] and o["provider_id"] != user["id"] and user["role"] != "ADMIN":
                raise HTTPException(status_code=403, detail="Unauthorized cancellation")
            if o["status"] in ("SETTLED", "REFUNDED", "DISPUTED"):
                raise HTTPException(status_code=409, detail=f"Cannot cancel order in status {o['status']}")
            if o["status"] in ("CONFIRMED", "IN_PROGRESS"):
                outcome = "NO_FAULT_CANCELLATION" if body.get("noFault", True) else "REQUESTER_CANCELLATION"
                settlement = _execute_settlement(conn, order_id, outcome, f"settle-cancel-{order_id}")
                conn.execute("COMMIT")
                return {"orderId": order_id, "status": "REFUNDED", "settlement": settlement}
            # AWAITING_COMMITMENTS: release whichever side committed, reopen task
            p = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
            d = conn.execute("SELECT * FROM security_deposits WHERE order_id = ?", (order_id,)).fetchone()
            if p["status"] == "CONFIRMED":
                req_acct = ensure_account(conn, f"USER:{o['requester_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["requester_id"])
                svc_esc = ensure_account(conn, f"ORDER:{order_id}:SERVICE_ESCROW", "ORDER_SERVICE_ESCROW", order_id=order_id)
                post_double_entry(conn, "RELEASE_PAYMENT", "Release payment on incomplete commitment", [
                    {"account_id": svc_esc, "entry_type": "DEBIT", "amount_paise": p["amount_paise"]},
                    {"account_id": req_acct, "entry_type": "CREDIT", "amount_paise": p["amount_paise"]},
                ], order_id=order_id, idempotency_key=f"rel-pay-{order_id}")
                conn.execute("UPDATE payments SET status = 'RELEASED' WHERE order_id = ?", (order_id,))
            if d["status"] == "HELD_IN_SIMULATION":
                prov_acct = ensure_account(conn, f"USER:{o['provider_id']}:AVAILABLE", "USER_AVAILABLE", owner_user_id=o["provider_id"])
                dep_esc = ensure_account(conn, f"ORDER:{order_id}:DEPOSIT_ESCROW", "ORDER_DEPOSIT_ESCROW", order_id=order_id)
                post_double_entry(conn, "RELEASE_DEPOSIT", "Release deposit on incomplete commitment", [
                    {"account_id": dep_esc, "entry_type": "DEBIT", "amount_paise": d["amount_paise"]},
                    {"account_id": prov_acct, "entry_type": "CREDIT", "amount_paise": d["amount_paise"]},
                ], order_id=order_id, idempotency_key=f"rel-dep-{order_id}")
                conn.execute("UPDATE security_deposits SET status = 'RELEASED' WHERE order_id = ?", (order_id,))
            now = iso_now()
            conn.execute("UPDATE orders SET status = 'CANCELLED', updated_at = ? WHERE id = ?", (now, order_id))
            conn.execute("UPDATE tasks SET status = 'OPEN', updated_at = ? WHERE id = ?", (now, o["task_id"]))
            conn.execute("COMMIT")
            return {"orderId": order_id, "status": "CANCELLED", "taskReopened": True}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/orders/{order_id}/financial-summary")
def financial_summary(order_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not o or (o["requester_id"] != user["id"] and o["provider_id"] != user["id"] and user["role"] != "ADMIN"):
            raise HTTPException(status_code=403, detail="Unauthorized financial summary access")
        t = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = ?", (order_id,)).fetchone()
        s = conn.execute("SELECT * FROM settlements WHERE order_id = ?", (order_id,)).fetchone()
        total_committed = int(t["accepted_price_paise"]) + int(t["deposit_amount_paise"]) + int(t["success_commission_paise"])
        if s:
            s_dict = dict(s)
            prov_payout = s_dict["provider_service_earnings_paise"] + s_dict["provider_deposit_returned_paise"]
            req_total = s_dict["requester_refund_paise"] + s_dict["requester_compensation_paise"]
            plat_total = s_dict["platform_success_allocation_paise"] + s_dict["platform_default_allocation_paise"]
            return {
                "orderId": order_id,
                "isSimulated": True,
                "acceptedPricePaise": t["accepted_price_paise"],
                "providerDepositPaise": t["deposit_amount_paise"],
                "successCommissionPaise": t["success_commission_paise"],
                "totalCommittedPaise": total_committed,
                "outcome": s_dict["outcome"],
                "providerServiceEarningsPaise": s_dict["provider_service_earnings_paise"],
                "providerDepositReturnedPaise": s_dict["provider_deposit_returned_paise"],
                "providerTotalPayoutPaise": prov_payout,
                "requesterRefundPaise": s_dict["requester_refund_paise"],
                "requesterCompensationPaise": s_dict["requester_compensation_paise"],
                "platformSuccessAllocationPaise": s_dict["platform_success_allocation_paise"],
                "platformDefaultAllocationPaise": s_dict["platform_default_allocation_paise"],
                "remainingHeldPaise": 0,
                "conservationVerified": (prov_payout + req_total + plat_total) == total_committed,
            }
        return {
            "orderId": order_id,
            "isSimulated": True,
            "acceptedPricePaise": t["accepted_price_paise"],
            "providerDepositPaise": t["deposit_amount_paise"],
            "successCommissionPaise": t["success_commission_paise"],
            "totalCommittedPaise": total_committed,
            "remainingHeldPaise": total_committed if o["status"] in ("CONFIRMED", "IN_PROGRESS", "COMPLETION_SUBMITTED", "DISPUTED") else 0,
            "conservationVerified": True,
        }
    finally:
        conn.close()


@app.get("/api/v1/simulated-balance")
def get_simulated_balance(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        acct = conn.execute("SELECT balance_paise FROM simulated_accounts WHERE account_code = ?", (f"USER:{user['id']}:AVAILABLE",)).fetchone()
        return {"userId": user["id"], "isSimulated": True, "availableBalancePaise": acct["balance_paise"] if acct else 0}
    finally:
        conn.close()


@app.get("/api/v1/transactions")
def list_transactions(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        acct = conn.execute("SELECT id FROM simulated_accounts WHERE account_code = ?", (f"USER:{user['id']}:AVAILABLE",)).fetchone()
        if not acct:
            return {"items": []}
        rows = conn.execute(
            """SELECT le.id, le.transaction_group_id, le.order_id, le.entry_type, le.amount_paise,
                      tg.transaction_type, tg.description, le.created_at
               FROM ledger_entries le
               JOIN transaction_groups tg ON tg.id = le.transaction_group_id
               WHERE le.account_id = ?
               ORDER BY le.created_at DESC LIMIT 100""",
            (acct["id"],),
        ).fetchall()
        return {"isSimulated": True, "items": [dict(r) for r in rows]}
    finally:
        conn.close()


# ==============================================================================
# DISPUTES, MESSAGING, REVIEWS, NOTIFICATIONS & REPUTATION
# ==============================================================================
@app.post("/api/v1/orders/{order_id}/disputes")
def open_dispute(order_id: str, req: DisputeReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or (o["requester_id"] != user["id"] and o["provider_id"] != user["id"]):
                raise HTTPException(status_code=403, detail="Only order participants can open a dispute")
            if o["status"] not in ("CONFIRMED", "IN_PROGRESS", "COMPLETION_SUBMITTED"):
                raise HTTPException(status_code=409, detail=f"Cannot open dispute in status {o['status']}")
            did = str(uuid.uuid4())
            now = iso_now()
            conn.execute(
                "INSERT INTO disputes (id, order_id, opened_by, status, reason, evidence_summary, created_at) VALUES (?,?,?,'OPEN',?,?,?)",
                (did, order_id, user["id"], req.reason, req.evidenceSummary, now),
            )
            # Freeze settlement & preserve original financial terms
            conn.execute("UPDATE orders SET status = 'DISPUTED', updated_at = ? WHERE id = ?", (now, order_id))
            conn.execute("UPDATE security_deposits SET status = 'DISPUTED' WHERE order_id = ?", (order_id,))
            conn.execute("INSERT INTO order_status_history (id, order_id, from_status, to_status, actor_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), order_id, o["status"], "DISPUTED", user["id"], req.reason, now))
            conn.execute("COMMIT")
            return {"disputeId": did, "orderId": order_id, "status": "OPEN", "settlementFrozen": True}
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Dispute already exists for this order")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.post("/api/v1/reviews")
def create_review(req: ReviewReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (req.orderId,)).fetchone()
            if not o:
                raise HTTPException(status_code=404, detail="Order not found")
            if o["requester_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="Only the order requester can review the provider")
            if o["status"] != "SETTLED":
                raise HTTPException(status_code=409, detail="Reviews allowed only on settled orders")
            rid = str(uuid.uuid4())
            now = iso_now()
            try:
                conn.execute(
                    "INSERT INTO reviews (id, order_id, reviewer_id, reviewed_user_id, category_id, rating, comment, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (rid, o["id"], user["id"], o["provider_id"], o["category_id"], req.rating, req.comment, now),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(status_code=409, detail="Duplicate review for this order")
            update_reputation_stats(conn, o["provider_id"], o["category_id"])
            emit_notification(conn, o["provider_id"], "REVIEW_RECEIVED", "New Review Received", f"You received a {req.rating}-star review!", {"orderId": o["id"], "rating": req.rating}, dedupe_key=f"rev-{rid}")
            conn.execute("COMMIT")
            return {"reviewId": rid, "orderId": o["id"], "categoryId": o["category_id"], "rating": req.rating}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/users/{target_id}/reputation")
def get_user_reputation(target_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        overall = conn.execute("SELECT * FROM provider_reputation_statistics WHERE provider_id = ?", (target_id,)).fetchone()
        cats = conn.execute(
            """SELECT pcs.*, c.name AS category_name, c.slug AS category_slug
               FROM provider_category_statistics pcs JOIN categories c ON c.id = pcs.category_id
               WHERE pcs.provider_id = ?""",
            (target_id,),
        ).fetchall()
        return {"overall": dict(overall) if overall else None, "categories": [dict(r) for r in cats]}
    finally:
        conn.close()


@app.get("/api/v1/conversations")
def list_conversations(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        rows = conn.execute(
            """SELECT c.id, c.order_id, c.created_at, o.status AS order_status
               FROM conversations c
               JOIN conversation_members cm ON cm.conversation_id = c.id
               JOIN orders o ON o.id = c.order_id
               WHERE cm.user_id = ? ORDER BY c.created_at DESC""",
            (user["id"],),
        ).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/v1/conversations/{conversation_id}/messages")
def list_messages(conversation_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        mem = conn.execute("SELECT 1 FROM conversation_members WHERE conversation_id = ? AND user_id = ?", (conversation_id, user["id"])).fetchone()
        if not mem and user["role"] != "ADMIN":
            raise HTTPException(status_code=403, detail="Unauthorized conversation access")
        rows = conn.execute("SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC LIMIT 200", (conversation_id,)).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, req: MessageReq, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            mem = conn.execute("SELECT 1 FROM conversation_members WHERE conversation_id = ? AND user_id = ?", (conversation_id, user["id"])).fetchone()
            if not mem:
                raise HTTPException(status_code=403, detail="Unauthorized conversation access")
            existing = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND sender_id = ? AND client_message_id = ?",
                (conversation_id, user["id"], req.clientMessageId),
            ).fetchone()
            if existing:
                conn.execute("ROLLBACK")
                return {**dict(existing), "idempotentReplay": True}
            mid = str(uuid.uuid4())
            now = iso_now()
            conn.execute(
                "INSERT INTO messages (id, conversation_id, sender_id, client_message_id, body, created_at) VALUES (?,?,?,?,?,?)",
                (mid, conversation_id, user["id"], req.clientMessageId, req.body, now),
            )
            others = conn.execute("SELECT user_id FROM conversation_members WHERE conversation_id = ? AND user_id != ?", (conversation_id, user["id"])).fetchall()
            for o in others:
                emit_notification(conn, o["user_id"], "NEW_MESSAGE", "New Message", req.body[:80], {"conversationId": conversation_id, "messageId": mid}, dedupe_key=f"msg-{mid}")
            conn.execute("COMMIT")
            return dict(conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone())
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@app.get("/api/v1/notifications")
def list_notifications(user: Dict[str, Any] = Depends(get_current_user)):
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 50", (user["id"],)).fetchall()
        unread = conn.execute("SELECT COUNT(*) AS c FROM notifications WHERE user_id = ? AND is_read = 0", (user["id"],)).fetchone()["c"]
        return {"unreadCount": unread, "items": [{**dict(r), "payload": json.loads(r["payload"]), "isRead": bool(r["is_read"])} for r in rows]}
    finally:
        conn.close()


@app.post("/api/v1/notifications/{notification_id}/read")
def read_notification(notification_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?", (notification_id, user["id"]))
            conn.execute("COMMIT")
        finally:
            conn.close()
    return {"id": notification_id, "isRead": True}


# ==============================================================================
# PROTECTED ADMINISTRATIVE ENDPOINTS
# ==============================================================================
@app.get("/api/v1/admin/metrics")
def admin_metrics(admin: Dict[str, Any] = Depends(require_admin)):
    conn = get_conn()
    try:
        total_users = conn.execute("SELECT COUNT(*) AS c FROM profiles WHERE role = 'STUDENT'").fetchone()["c"]
        verified_users = conn.execute("SELECT COUNT(*) AS c FROM profiles WHERE role = 'STUDENT' AND verification_status = 'VERIFIED'").fetchone()["c"]
        active_reqs = conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE status = 'OPEN'").fetchone()["c"]
        accepted_reqs = conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"]
        completed_svcs = conn.execute("SELECT COUNT(*) AS c FROM settlements WHERE outcome = 'SUCCESSFUL_COMPLETION'").fetchone()["c"]
        confirmed_defaults = conn.execute("SELECT COUNT(*) AS c FROM settlements WHERE outcome = 'PROVIDER_DEFAULT'").fetchone()["c"]
        unresolved_disputes = conn.execute("SELECT COUNT(*) AS c FROM disputes WHERE status IN ('OPEN','UNDER_REVIEW','AWAITING_INFORMATION')").fetchone()["c"]
        sums = conn.execute("""
            SELECT COALESCE(SUM(provider_service_earnings_paise),0) AS earnings,
                   COALESCE(SUM(platform_success_allocation_paise),0) AS success_comm,
                   COALESCE(SUM(platform_default_allocation_paise),0) AS default_alloc
            FROM settlements
        """).fetchone()
        outstanding_dep = conn.execute("SELECT COALESCE(SUM(amount_paise),0) AS s FROM security_deposits WHERE status IN ('HELD_IN_SIMULATION','DISPUTED')").fetchone()["s"]
        debits = conn.execute("SELECT COALESCE(SUM(amount_paise),0) AS s FROM ledger_entries WHERE entry_type = 'DEBIT'").fetchone()["s"]
        credits = conn.execute("SELECT COALESCE(SUM(amount_paise),0) AS s FROM ledger_entries WHERE entry_type = 'CREDIT'").fetchone()["s"]
        return {
            "totalRegisteredUsers": total_users,
            "verifiedUsers": verified_users,
            "activeServiceRequests": active_reqs,
            "acceptedRequests": accepted_reqs,
            "completedServices": completed_svcs,
            "confirmedDefaults": confirmed_defaults,
            "unresolvedDisputes": unresolved_disputes,
            "simulatedProviderEarningsPaise": sums["earnings"],
            "simulatedSuccessCommissionPaise": sums["success_comm"],
            "simulatedDefaultAllocationsPaise": sums["default_alloc"],
            "outstandingSimulatedDepositsPaise": outstanding_dep,
            "ledgerReconciliation": {
                "balanced": debits == credits,
                "totalDebitsPaise": debits,
                "totalCreditsPaise": credits,
            },
        }
    finally:
        conn.close()


@app.post("/api/v1/admin/disputes/{dispute_id}/resolve")
def admin_resolve_dispute(dispute_id: str, req: ResolveDisputeReq, admin: Dict[str, Any] = Depends(require_admin)):
    outcome_map = {
        "RESOLVED_PROVIDER_DEFAULT": "PROVIDER_DEFAULT",
        "RESOLVED_SUCCESS": "SUCCESSFUL_COMPLETION",
        "RESOLVED_NO_FAULT": "NO_FAULT_CANCELLATION",
    }
    if req.outcome not in outcome_map:
        raise HTTPException(status_code=400, detail="Invalid dispute resolution outcome")
    with DB_WRITE_LOCK:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            disp = conn.execute("SELECT * FROM disputes WHERE id = ?", (dispute_id,)).fetchone()
            if not disp:
                raise HTTPException(status_code=404, detail="Dispute not found")
            if disp["status"] not in ("OPEN", "UNDER_REVIEW", "AWAITING_INFORMATION"):
                raise HTTPException(status_code=409, detail="Dispute already resolved")
            settlement = _execute_settlement(conn, disp["order_id"], outcome_map[req.outcome], req.idempotencyKey)
            now = iso_now()
            conn.execute(
                "UPDATE disputes SET status = ?, resolution_outcome = ?, resolution_reason = ?, resolved_by = ?, resolved_at = ? WHERE id = ?",
                (req.outcome, req.outcome, req.resolutionReason, admin["id"], now, dispute_id),
            )
            conn.execute(
                "INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, metadata, created_at) VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), admin["id"], "DISPUTE_RESOLVED", "DISPUTE", dispute_id, json.dumps({"outcome": req.outcome, "reason": req.resolutionReason}), now),
            )
            conn.execute("COMMIT")
            return {"disputeId": dispute_id, "status": req.outcome, "settlement": settlement}
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


if __name__ == "__main__":
    import uvicorn
    init_db()
    uvicorn.run(app, host=os.getenv("API_HOST", "0.0.0.0"), port=int(os.getenv("API_PORT", "4000")))
