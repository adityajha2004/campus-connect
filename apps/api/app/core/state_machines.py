"""Authoritative state transition matrices for tasks, orders, payments, deposits, and disputes."""
from __future__ import annotations

from typing import Dict, Set

from fastapi import HTTPException

STATE_MACHINES: Dict[str, Dict[str, Set[str]]] = {
    "task": {
        "DRAFT": {"OPEN", "CANCELLED"},
        "OPEN": {"RESERVED", "CANCELLED", "EXPIRED"},
        "RESERVED": {"BOOKED", "OPEN", "EXPIRED", "CANCELLED"},
        "BOOKED": {"COMPLETED", "CANCELLED"},
        "COMPLETED": set(),
        "CANCELLED": set(),
        "EXPIRED": set(),
    },
    "order": {
        "RESERVED": {"AWAITING_COMMITMENTS", "EXPIRED", "CANCELLED"},
        "AWAITING_COMMITMENTS": {"CONFIRMED", "EXPIRED", "CANCELLED"},
        # A fully committed booking may be mutually cancelled before service starts;
        # settlement transitions it directly to REFUNDED.
        "CONFIRMED": {"IN_PROGRESS", "CANCELLED", "DISPUTED", "REFUNDED"},
        # Provider withdrawal (confirmed default) or admin cancellation settles directly to REFUNDED.
        "IN_PROGRESS": {"COMPLETION_SUBMITTED", "DISPUTED", "CANCELLED", "REFUNDED"},
        "COMPLETION_SUBMITTED": {"COMPLETED", "DISPUTED", "SETTLED"},
        "DISPUTED": {"SETTLEMENT_PENDING", "REFUNDED", "COMPLETED", "SETTLED"},
        "COMPLETED": {"SETTLEMENT_PENDING", "SETTLED"},
        "SETTLEMENT_PENDING": {"SETTLED", "REFUNDED"},
        "SETTLED": set(),
        "CANCELLED": {"REFUNDED"},
        "EXPIRED": {"REFUNDED"},
        "REFUNDED": set(),
    },
    "payment": {
        "PENDING": {"CONFIRMED", "FAILED", "RELEASED"},
        "CONFIRMED": {"RELEASED", "REFUNDED"},
        "FAILED": set(),
        "RELEASED": set(),
        "REFUNDED": set(),
    },
    "deposit": {
        "NOT_REQUIRED": set(),
        "PENDING": {"CONFIRMED", "HELD_IN_SIMULATION", "RELEASED"},
        "CONFIRMED": {"HELD_IN_SIMULATION", "RELEASED"},
        "HELD_IN_SIMULATION": {"RETURN_PENDING", "FORFEITURE_PENDING", "DISPUTED", "RELEASED"},
        "RETURN_PENDING": {"RETURNED"},
        "RETURNED": set(),
        "FORFEITURE_PENDING": {"FORFEITED"},
        "FORFEITED": set(),
        "DISPUTED": {"RETURN_PENDING", "FORFEITURE_PENDING", "RELEASED"},
        "RELEASED": set(),
    },
    "dispute": {
        "OPEN": {
            "UNDER_REVIEW",
            "AWAITING_INFORMATION",
            "RESOLVED_PROVIDER_DEFAULT",
            "RESOLVED_SUCCESS",
            "RESOLVED_NO_FAULT",
        },
        "UNDER_REVIEW": {
            "AWAITING_INFORMATION",
            "RESOLVED_PROVIDER_DEFAULT",
            "RESOLVED_SUCCESS",
            "RESOLVED_NO_FAULT",
        },
        "AWAITING_INFORMATION": {
            "UNDER_REVIEW",
            "RESOLVED_PROVIDER_DEFAULT",
            "RESOLVED_SUCCESS",
            "RESOLVED_NO_FAULT",
        },
        "RESOLVED_PROVIDER_DEFAULT": {"CLOSED"},
        "RESOLVED_SUCCESS": {"CLOSED"},
        "RESOLVED_NO_FAULT": {"CLOSED"},
        "CLOSED": set(),
    },
}


def assert_transition(machine: str, from_state: str, to_state: str) -> None:
    """Validate state transition against authoritative matrix or raise HTTP 409."""
    transitions = STATE_MACHINES.get(machine)
    if not transitions or from_state not in transitions:
        raise HTTPException(status_code=409, detail=f"Unknown {machine} state: {from_state}")
    if to_state not in transitions[from_state]:
        raise HTTPException(
            status_code=409,
            detail=f"Illegal {machine} state transition: {from_state} -> {to_state}",
        )
