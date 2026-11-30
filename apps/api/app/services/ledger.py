"""
Double-entry integer-paise simulated ledger & authoritative reconciliation engine.
All balances live in PostgreSQL (`simulated_accounts` + `simulated_account_balances`).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import psycopg
from fastapi import HTTPException


def ensure_account(
    conn: psycopg.Connection[Any],
    code: str,
    acct_type: str,
    owner_user_id: Optional[str] = None,
    order_id: Optional[str] = None,
) -> str:
    """Create or retrieve a simulated ledger account and its balance row atomically."""
    inserted = conn.execute(
        """
        INSERT INTO simulated_accounts (account_code, owner_user_id, order_id, account_type, is_simulated)
        VALUES (%s, %s, %s, %s, TRUE)
        ON CONFLICT (account_code) DO NOTHING
        RETURNING id
        """,
        (code, owner_user_id, order_id, acct_type),
    ).fetchone()
    if inserted:
        aid = str(inserted["id"])
    else:
        row = conn.execute(
            "SELECT id FROM simulated_accounts WHERE account_code = %s",
            (code,),
        ).fetchone()
        assert row is not None
        aid = str(row["id"])

    conn.execute(
        """
        INSERT INTO simulated_account_balances (account_id, balance_paise, version)
        VALUES (%s, 0, 1)
        ON CONFLICT (account_id) DO NOTHING
        """,
        (aid,),
    )
    return aid


def post_double_entry(
    conn: psycopg.Connection[Any],
    tx_type: str,
    description: str,
    entries: List[Dict[str, Any]],
    order_id: Optional[str] = None,
    policy_version: str = "v1",
    idempotency_key: Optional[str] = None,
) -> str:
    """
    Post a balanced double-entry transaction group into PostgreSQL.
    Strictly validates every entry (no silent skipping of invalid entries), locks all
    involved balance rows in sorted account_id order to avoid deadlocks, and prevents
    negative balances on user-available and order-held escrow accounts.
    """
    if not entries:
        raise HTTPException(status_code=400, detail="Ledger transaction requires at least two entries")

    if idempotency_key:
        existing = conn.execute(
            "SELECT id FROM transaction_groups WHERE idempotency_key = %s",
            (idempotency_key,),
        ).fetchone()
        if existing:
            return str(existing["id"])

    validated: List[Dict[str, Any]] = []
    total_debits = 0
    total_credits = 0
    for e in entries:
        entry_type = e.get("entry_type")
        amt = e.get("amount_paise")
        acct_id = e.get("account_id")
        if entry_type not in ("DEBIT", "CREDIT"):
            raise HTTPException(status_code=500, detail=f"Invalid ledger entry_type: {entry_type}")
        if isinstance(amt, bool) or not isinstance(amt, int) or amt <= 0:
            raise HTTPException(status_code=500, detail=f"Ledger entry amount_paise must be positive integer, got {amt!r}")
        if not acct_id:
            raise HTTPException(status_code=500, detail="Ledger entry missing account_id")
        if entry_type == "DEBIT":
            total_debits += amt
        else:
            total_credits += amt
        validated.append({"account_id": str(acct_id), "entry_type": entry_type, "amount_paise": amt})

    if total_debits <= 0 or total_debits != total_credits:
        raise HTTPException(
            status_code=500,
            detail=f"Unbalanced ledger transaction: debits={total_debits}, credits={total_credits}",
        )

    tg_row = conn.execute(
        """
        INSERT INTO transaction_groups (order_id, transaction_type, policy_version, idempotency_key, description)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (idempotency_key) DO NOTHING
        RETURNING id
        """,
        (order_id, tx_type, policy_version, idempotency_key, description),
    ).fetchone()
    if not tg_row and idempotency_key:
        existing = conn.execute(
            "SELECT id FROM transaction_groups WHERE idempotency_key = %s",
            (idempotency_key,),
        ).fetchone()
        if existing:
            return str(existing["id"])
    assert tg_row is not None
    tg_id = str(tg_row["id"])

    # Lock all affected account balance rows in deterministic sorted UUID order
    account_ids = sorted({e["account_id"] for e in validated})
    locked_rows = conn.execute(
        """
        SELECT ab.account_id, ab.balance_paise, sa.account_type
        FROM simulated_account_balances ab
        JOIN simulated_accounts sa ON sa.id = ab.account_id
        WHERE ab.account_id = ANY(%s::uuid[])
        ORDER BY ab.account_id ASC
        FOR UPDATE
        """,
        (account_ids,),
    ).fetchall()
    balances = {str(r["account_id"]): {"balance": int(r["balance_paise"]), "type": r["account_type"]} for r in locked_rows}

    if len(balances) != len(account_ids):
        missing = set(account_ids) - set(balances.keys())
        raise HTTPException(status_code=500, detail=f"Ledger account missing: {sorted(missing)}")

    for e in validated:
        acct_info = balances[e["account_id"]]
        amt = e["amount_paise"]
        delta = amt if e["entry_type"] == "CREDIT" else -amt
        new_bal = acct_info["balance"] + delta
        if acct_info["type"] != "DEMO_FAUCET" and new_bal < 0:
            if acct_info["type"] == "USER_AVAILABLE":
                raise HTTPException(
                    status_code=400,
                    detail="Insufficient simulated balance (negative balance prevented)",
                )
            raise HTTPException(
                status_code=500,
                detail=f"Held account negative balance prevented ({acct_info['type']}: {new_bal})",
            )
        acct_info["balance"] = new_bal
        conn.execute(
            """
            INSERT INTO ledger_entries (transaction_group_id, order_id, account_id, entry_type, amount_paise)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (tg_id, order_id, e["account_id"], e["entry_type"], amt),
        )

    for acct_id, info in balances.items():
        conn.execute(
            """
            UPDATE simulated_account_balances
            SET balance_paise = %s,
                version = version + 1,
                updated_at = NOW()
            WHERE account_id = %s
            """,
            (info["balance"], acct_id),
        )

    return tg_id


def get_order_financial_reconciliation(conn: psycopg.Connection[Any], order_id: str) -> Dict[str, Any]:
    """
    Compute authoritative financial summary for an order directly from ledger entries,
    held escrow balances, payments, deposits, and settlement records.
    """
    o = conn.execute("SELECT * FROM orders WHERE id = %s", (order_id,)).fetchone()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    terms = conn.execute("SELECT * FROM order_terms_snapshots WHERE order_id = %s", (order_id,)).fetchone()
    if not terms:
        raise HTTPException(status_code=500, detail="Order terms snapshot missing")

    p = conn.execute("SELECT * FROM payments WHERE order_id = %s", (order_id,)).fetchone()
    d = conn.execute("SELECT * FROM security_deposits WHERE order_id = %s", (order_id,)).fetchone()
    s = conn.execute("SELECT * FROM settlements WHERE order_id = %s", (order_id,)).fetchone()

    expected_p = int(terms["accepted_price_paise"])
    expected_d = int(terms["deposit_amount_paise"])
    expected_f = int(terms["success_commission_paise"])
    expected_total = expected_p + expected_d + expected_f

    # Actual committed inflows into order escrow accounts from ledger_entries
    inflow_row = conn.execute(
        """
        SELECT COALESCE(SUM(le.amount_paise), 0)::bigint AS committed
        FROM ledger_entries le
        JOIN transaction_groups tg ON tg.id = le.transaction_group_id
        JOIN simulated_accounts sa ON sa.id = le.account_id
        WHERE le.order_id = %s
          AND le.entry_type = 'CREDIT'
          AND sa.account_type IN ('ORDER_SERVICE_ESCROW', 'ORDER_DEPOSIT_ESCROW', 'ORDER_FEE_ESCROW')
          AND tg.transaction_type IN ('SIMULATED_PAYMENT_COMMITMENT', 'SIMULATED_DEPOSIT_COMMITMENT')
        """,
        (order_id,),
    ).fetchone()
    actual_committed = int(inflow_row["committed"]) if inflow_row else 0

    # Actual remaining held funds in order escrow accounts
    held_row = conn.execute(
        """
        SELECT COALESCE(SUM(ab.balance_paise), 0)::bigint AS held
        FROM simulated_accounts sa
        JOIN simulated_account_balances ab ON ab.account_id = sa.id
        WHERE sa.order_id = %s
          AND sa.account_type IN ('ORDER_SERVICE_ESCROW', 'ORDER_DEPOSIT_ESCROW', 'ORDER_FEE_ESCROW')
        """,
        (order_id,),
    ).fetchone()
    remaining_held = int(held_row["held"]) if held_row else 0

    # Actual pre-settlement releases (expired reservations or incomplete cancellations)
    released_row = conn.execute(
        """
        SELECT
          COALESCE(SUM(le.amount_paise) FILTER (WHERE tg.transaction_type IN ('RELEASE_PAYMENT', 'CANCEL_RELEASE_PAYMENT', 'RESERVATION_EXPIRED_RELEASE_PAYMENT')), 0)::bigint AS rel_pay,
          COALESCE(SUM(le.amount_paise) FILTER (WHERE tg.transaction_type IN ('RELEASE_DEPOSIT', 'CANCEL_RELEASE_DEPOSIT', 'RESERVATION_EXPIRED_RELEASE_DEPOSIT')), 0)::bigint AS rel_dep
        FROM ledger_entries le
        JOIN transaction_groups tg ON tg.id = le.transaction_group_id
        JOIN simulated_accounts sa ON sa.id = le.account_id
        WHERE le.order_id = %s
          AND le.entry_type = 'DEBIT'
          AND sa.account_type IN ('ORDER_SERVICE_ESCROW', 'ORDER_DEPOSIT_ESCROW', 'ORDER_FEE_ESCROW')
        """,
        (order_id,),
    ).fetchone()
    rel_pay = int(released_row["rel_pay"]) if released_row else 0
    rel_dep = int(released_row["rel_dep"]) if released_row else 0

    if s:
        sd = dict(s)
        prov_earn = int(sd["provider_service_earnings_paise"])
        prov_dep_ret = int(sd["provider_deposit_returned_paise"])
        req_ref = int(sd["requester_refund_paise"])
        req_comp = int(sd["requester_compensation_paise"])
        plat_suc = int(sd["platform_success_allocation_paise"])
        plat_def = int(sd["platform_default_allocation_paise"])
        outcome = sd["outcome"]
    else:
        prov_earn = prov_dep_ret = req_comp = plat_suc = plat_def = 0
        req_ref = rel_pay
        prov_dep_ret = rel_dep
        outcome = o["status"]

    distributed_total = (
        prov_earn + prov_dep_ret + req_ref + req_comp + plat_suc + plat_def
    )
    conservation_ok = (distributed_total + remaining_held) == actual_committed
    if s is not None:
        conservation_ok = conservation_ok and (remaining_held == 0)

    return {
        "orderId": order_id,
        "isSimulated": True,
        "orderStatus": o["status"],
        "paymentStatus": p["status"] if p else None,
        "depositStatus": d["status"] if d else None,
        "acceptedPricePaise": expected_p,
        "providerDepositPaise": expected_d,
        "successCommissionPaise": expected_f,
        "expectedCommitmentsPaise": expected_total,
        "totalCommittedPaise": actual_committed,
        "actualCommittedPaise": actual_committed,
        "outcome": outcome,
        "providerServiceEarningsPaise": prov_earn,
        "providerDepositReturnedPaise": prov_dep_ret,
        "providerTotalPayoutPaise": prov_earn + prov_dep_ret,
        "requesterRefundPaise": req_ref,
        "requesterCompensationPaise": req_comp,
        "platformSuccessAllocationPaise": plat_suc,
        "platformDefaultAllocationPaise": plat_def,
        "releasedBeforeSettlementPaise": rel_pay + rel_dep,
        "remainingHeldPaise": remaining_held,
        "conservationVerified": conservation_ok,
    }


def reconcile_system_ledger(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
    """Perform full account-level, transaction-group-level, and terminal-order ledger audit."""
    totals = conn.execute(
        """
        SELECT
          COALESCE(SUM(amount_paise) FILTER (WHERE entry_type = 'DEBIT'), 0)::bigint AS debits,
          COALESCE(SUM(amount_paise) FILTER (WHERE entry_type = 'CREDIT'), 0)::bigint AS credits
        FROM ledger_entries
        """
    ).fetchone()
    debits = int(totals["debits"]) if totals else 0
    credits = int(totals["credits"]) if totals else 0

    unbalanced_groups = conn.execute(
        """
        SELECT transaction_group_id
        FROM ledger_entries
        GROUP BY transaction_group_id
        HAVING COALESCE(SUM(amount_paise) FILTER (WHERE entry_type = 'DEBIT'), 0)
            <> COALESCE(SUM(amount_paise) FILTER (WHERE entry_type = 'CREDIT'), 0)
        """
    ).fetchall()

    mismatched_accounts = conn.execute(
        """
        SELECT sa.id, sa.account_code, ab.balance_paise,
               COALESCE(SUM(le.amount_paise) FILTER (WHERE le.entry_type = 'CREDIT'), 0)
               - COALESCE(SUM(le.amount_paise) FILTER (WHERE le.entry_type = 'DEBIT'), 0) AS computed
        FROM simulated_accounts sa
        JOIN simulated_account_balances ab ON ab.account_id = sa.id
        LEFT JOIN ledger_entries le ON le.account_id = sa.id
        GROUP BY sa.id, sa.account_code, ab.balance_paise
        HAVING ab.balance_paise <> (
               COALESCE(SUM(le.amount_paise) FILTER (WHERE le.entry_type = 'CREDIT'), 0)
               - COALESCE(SUM(le.amount_paise) FILTER (WHERE le.entry_type = 'DEBIT'), 0)
        )
        """
    ).fetchall()

    negative_non_faucet = conn.execute(
        """
        SELECT sa.id, sa.account_code, sa.account_type, ab.balance_paise
        FROM simulated_accounts sa
        JOIN simulated_account_balances ab ON ab.account_id = sa.id
        WHERE sa.account_type <> 'DEMO_FAUCET' AND ab.balance_paise < 0
        """
    ).fetchall()

    terminal_non_zero_escrows = conn.execute(
        """
        SELECT o.id AS order_id, o.status, COALESCE(SUM(ab.balance_paise), 0)::bigint AS held
        FROM orders o
        JOIN simulated_accounts sa ON sa.order_id = o.id
        JOIN simulated_account_balances ab ON ab.account_id = sa.id
        WHERE o.status IN ('SETTLED', 'REFUNDED', 'CANCELLED', 'EXPIRED')
          AND sa.account_type IN ('ORDER_SERVICE_ESCROW', 'ORDER_DEPOSIT_ESCROW', 'ORDER_FEE_ESCROW')
        GROUP BY o.id, o.status
        HAVING COALESCE(SUM(ab.balance_paise), 0) <> 0
        """
    ).fetchall()

    balanced = (
        debits == credits
        and len(unbalanced_groups) == 0
        and len(mismatched_accounts) == 0
        and len(negative_non_faucet) == 0
        and len(terminal_non_zero_escrows) == 0
    )

    return {
        "balanced": balanced,
        "totalDebitsPaise": debits,
        "totalCreditsPaise": credits,
        "unbalancedTransactionGroups": [str(r["transaction_group_id"]) for r in unbalanced_groups],
        "mismatchedAccounts": [
            {"accountCode": r["account_code"], "stored": int(r["balance_paise"]), "computed": int(r["computed"])}
            for r in mismatched_accounts
        ],
        "negativeNonFaucetAccounts": [
            {"accountCode": r["account_code"], "balancePaise": int(r["balance_paise"])}
            for r in negative_non_faucet
        ],
        "terminalNonZeroEscrows": [
            {"orderId": str(r["order_id"]), "status": r["status"], "heldPaise": int(r["held"])}
            for r in terminal_non_zero_escrows
        ],
    }
