"""
Database layer for CampusConnect V3.0.
- Authoritative production/staging target: PostgreSQL (via DATABASE_URL + supabase/migrations/0001..0004.sql).
- Local offline fixture: SQLite WAL (BEGIN IMMEDIATE + thread write lock) used when DATABASE_URL is unset or sqlite://.
"""
import json
import os
import sqlite3
import threading
import uuid
from datetime import timedelta
from typing import Optional

from app.config import settings
from app.core.security import hash_password, iso_now, utcnow

DB_WRITE_LOCK = threading.RLock()
DB_PATH = settings.LOCAL_SQLITE_DB_PATH


def get_backend_engine_name() -> str:
    if settings.DATABASE_URL.startswith(("postgres://", "postgresql://")):
        return "postgresql"
    return "sqlite-wal-local-fixture"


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

        CREATE TABLE IF NOT EXISTS demo_invitations (
            code TEXT PRIMARY KEY,
            max_uses INTEGER NOT NULL DEFAULT 1 CHECK (max_uses >= 1),
            used_count INTEGER NOT NULL DEFAULT 0 CHECK (used_count >= 0),
            expires_at TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS revoked_tokens (
            jti TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES profiles(id),
            expires_at TEXT NOT NULL,
            revoked_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES profiles(id),
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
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

        CREATE INDEX IF NOT EXISTS idx_profiles_college_ver_avail ON profiles(college_id, verification_status, availability_status);
        CREATE INDEX IF NOT EXISTS idx_tasks_open_feed ON tasks(status, category_id, visibility_scope, college_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_tasks_open_price ON tasks(status, current_price_paise DESC);
        CREATE INDEX IF NOT EXISTS idx_provider_cat_stats_rank ON provider_category_statistics(category_id, bayesian_rating DESC, completed_order_count DESC);
        CREATE INDEX IF NOT EXISTS idx_orders_provider_window ON orders(provider_id, status, scheduled_start_at, scheduled_end_at);
        CREATE INDEX IF NOT EXISTS idx_messages_conv_created ON messages(conversation_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ledger_group ON ledger_entries(transaction_group_id);
        CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_revoked_tokens_jti ON revoked_tokens(jti);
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
        (settings.PROVIDER_DEPOSIT_BPS, settings.REQUESTER_COMPENSATION_BPS, settings.SUCCESS_COMMISSION_BPS, now),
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
        ("22222222-2222-4222-8222-222222222201", "academic-tutoring", "Academic Tutoring", "1-on-1 concept explanations and exam-prep coaching.", 1, '[{"key":"subject","label":"Subject","required":false}]'),
        ("22222222-2222-4222-8222-222222222202", "doubt-solving", "Doubt Solving", "Quick live walkthroughs for tricky coursework concepts.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222203", "study-material-assistance", "Study-Material Assistance", "Organizing lecture notes, flashcards, and revision guides.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222204", "programming-mentorship", "Programming Mentorship", "Guided coding mentorship, architecture reviews, and DSA practice.", 1, '[{"key":"language","label":"Programming Language","required":true}]'),
        ("22222222-2222-4222-8222-222222222205", "debugging-assistance", "Debugging Assistance", "Pair-debugging build errors and runtime bugs.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222206", "graphic-design", "Graphic Design", "Club posters, social graphics, logos, and layouts.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222207", "video-editing", "Video Editing", "Event reels, project demos, captions, and clean video cuts.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222208", "presentation-design", "Presentation Design", "Pitch decks, seminar slides, and visual polish.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222209", "college-event-volunteering", "College Event Volunteering", "Authorized on-campus fest or club event volunteer support.", 0, '[]'),
        ("22222222-2222-4222-8222-222222222210", "event-organization-assistance", "Event Organization Assistance", "Scheduling, logistics planning, and registration desk coordination.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222211", "photography", "Photography", "Campus events, club headshots, and portfolio photo sessions.", 0, '[]'),
        ("22222222-2222-4222-8222-222222222212", "technical-assistance", "Technical Assistance", "Laptop setup, Git/IDE troubleshooting, and AV setup.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222213", "career-mentorship", "Career Mentorship", "Resume reviews, mock interviews, and internship preparation.", 1, '[]'),
        ("22222222-2222-4222-8222-222222222214", "other-approved-services", "Other Approved Student Services", "Other policy-compliant peer assistance.", 1, '[]'),
    ]
    for cat in categories:
        conn.execute(
            "INSERT OR IGNORE INTO categories (id, slug, name, description, supports_remote, fields_json) VALUES (?,?,?,?,?,?)",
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

    admin_id = "00000000-0000-4000-8000-000000000001"
    admin_pw = os.getenv("DEMO_ADMIN_PASSWORD", "AdminDemo123!")
    conn.execute(
        """INSERT OR IGNORE INTO profiles
           (id, email, password_hash, display_name, college_id, role, verification_status, availability_status, created_at, updated_at)
           VALUES (?, 'admin@campusconnect.demo', ?, 'CampusConnect Admin', '11111111-1111-4111-8111-111111111101', 'ADMIN', 'VERIFIED', 'UNAVAILABLE', ?, ?)""",
        (admin_id, hash_password(admin_pw), now, now),
    )

    # Seed bootstrap invitation ONLY if explicitly configured via env or in local dev/test mode
    if settings.DEMO_MODE and settings.BOOTSTRAP_INVITE_CODE:
        exp = (utcnow() + timedelta(days=30)).isoformat()
        conn.execute(
            "INSERT OR IGNORE INTO demo_invitations (code, max_uses, used_count, expires_at, is_active, created_by, created_at) VALUES (?, 50, 0, ?, 1, ?, ?)",
            (settings.BOOTSTRAP_INVITE_CODE, exp, admin_id, now),
        )
