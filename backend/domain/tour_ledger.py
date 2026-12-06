"""Persistent tour-day ledger: catalogue, locked tiers, settled refunds and
quota-driven replanning.  All decision logic lives in the dependency-free
:mod:`domain.tour_lighting`; this module only loads rows, serializes the
day with a per-day advisory-style row lock and persists the resulting state.
"""
from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.tour_lighting import (
    PlanningPolicy,
    Tier,
    TourSession,
    allocate,
    report_from_dict,
    session_from_dict,
    tier_from_dict,
    _num,
    _pick,
)


def _policy(row: dict[str, Any]) -> PlanningPolicy:
    return PlanningPolicy(
        visibility_threshold=float(row["visibility_threshold"]),
        popular_booked=int(row["popular_booked"]),
        small_booked=int(row["small_booked"]),
        fair_upgrades=bool(row["fair_upgrades"]),
    )


def _spec(row: dict[str, Any]) -> TourSession:
    return TourSession(
        code=row["code"],
        duration_min=int(row["duration_min"]),
        booked_count=int(row["booked_count"]),
        start_minute=int(row["start_minute"]),
        title=row["title"],
        capacity=row["capacity"],
        popular=row["popular_override"],
        small=row["small_override"],
        priority=row["priority"],
    )


def _tier_view(row: dict[str, Any]) -> dict[str, Any]:
    return Tier(
        code=row["code"], label=row["label"], flux_lm=float(row["flux_lm"]),
        lux_cap=float(row["lux_cap"]), visibility_p10=float(row["visibility_p10"]),
        visibility_p50=None if row["visibility_p50"] is None else float(row["visibility_p50"]),
        visibility_p90=None if row["visibility_p90"] is None else float(row["visibility_p90"]),
        shade_ref=row["shade_ref"], ordinal=int(row["ordinal"]),
    ).to_dict()


def _session_view(row: dict[str, Any]) -> dict[str, Any]:
    start = int(row["start_minute"])
    return {
        "code": row["code"],
        "title": row["title"],
        "start_minute": start,
        "start_at": f"{start // 60:02d}:{start % 60:02d}",
        "duration_min": int(row["duration_min"]),
        "booked_count": int(row["booked_count"]),
        "capacity": row["capacity"],
        "popular": row["popular_override"],
        "small": row["small_override"],
        "priority": row["priority"],
        "status": row["status"],
        "tier_code": row["tier_code"],
        "lights_off": bool(row["lights_off"]),
        "reserved_exposure": float(row["reserved_exposure"]),
        "plan_reason": row["plan_reason"],
        "plan_detail": row["plan_detail"] if isinstance(row["plan_detail"], dict) else {},
        "locked_at": row["locked_at"],
        "settled_at": row["settled_at"],
        "measured_exposure": None if row["measured_exposure"] is None else float(row["measured_exposure"]),
        "refund_exposure": float(row["refund_exposure"]),
        "report_ref": row["report_ref"],
    }


def _refund_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "report_ref": row["report_ref"],
        "session_code": row["session_code"],
        "tier_code": row["tier_code"],
        "reserved_exposure": float(row["reserved_exposure"]),
        "measured_exposure": float(row["measured_exposure"]),
        "refund_exposure": float(row["refund_exposure"]),
        "overrun_exposure": float(row["overrun_exposure"]),
        "created_at": row["created_at"],
    }


def _accounting(conn, code: str) -> dict[str, float]:
    day = conn.execute("SELECT exposure_quota FROM tour_days WHERE code=%s", (code,)).fetchone()
    quota = float(day["exposure_quota"]) if day else 0.0
    locked = conn.execute(
        "SELECT coalesce(sum(reserved_exposure),0) AS v FROM tour_sessions "
        "WHERE day_code=%s AND status='locked'", (code,)).fetchone()["v"]
    planned = conn.execute(
        "SELECT coalesce(sum(reserved_exposure),0) AS v FROM tour_sessions "
        "WHERE day_code=%s AND status='planned'", (code,)).fetchone()["v"]
    consumed = conn.execute(
        "SELECT coalesce(sum(measured_exposure),0) AS v FROM tour_sessions "
        "WHERE day_code=%s AND status='settled'", (code,)).fetchone()["v"]
    refunded = conn.execute(
        "SELECT coalesce(sum(refund_exposure),0) AS v FROM tour_refund_events WHERE day_code=%s",
        (code,)).fetchone()["v"]
    locked, planned, consumed, refunded = map(float, (locked, planned, consumed, refunded))
    return {
        "quota": quota,
        "locked_reserved": round(locked, 6),
        "planned_reserved": round(planned, 6),
        "held_reserved": round(locked + planned, 6),
        "consumed_exposure": round(consumed, 6),
        "refunded_exposure": round(refunded, 6),
        "upcoming_budget": round(max(0.0, quota - locked - consumed), 6),
        "free_balance": round(quota - locked - planned - consumed, 6),
    }


def day_row(conn, code: str, *, lock: bool = False):
    sql = "SELECT * FROM tour_days WHERE code=%s" + (" FOR UPDATE" if lock else "")
    row = conn.execute(sql, (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Tour lighting day not found")
    return row


def day_view(conn, code: str) -> dict[str, Any]:
    day = day_row(conn, code)
    tiers = conn.execute(
        "SELECT * FROM tour_tiers WHERE day_code=%s ORDER BY ordinal, code", (code,)).fetchall()
    sessions = conn.execute(
        "SELECT * FROM tour_sessions WHERE day_code=%s ORDER BY start_minute, code",
        (code,)).fetchall()
    refunds = conn.execute(
        "SELECT * FROM tour_refund_events WHERE day_code=%s ORDER BY id", (code,)).fetchall()
    reports = conn.execute(
        "SELECT report_ref, session_code, measured_exposure, avg_lux, lit_minutes, "
        "arrived_at, received_at FROM tour_measurement_reports WHERE day_code=%s ORDER BY id",
        (code,)).fetchall()
    replans = conn.execute(
        "SELECT id, kind, available_exposure, changes, reserved_total, created_at "
        "FROM tour_replan_events WHERE day_code=%s ORDER BY id", (code,)).fetchall()
    policy = _policy(day)
    return {
        "day_code": code,
        "label": day["label"],
        "quota": float(day["exposure_quota"]),
        "policy": policy.to_dict(),
        "tiers": [_tier_view(row) for row in tiers],
        "accounting": _accounting(conn, code),
        "sessions": [_session_view(row) for row in sessions],
        "settlements": [_refund_view(row) for row in refunds],
        "reports": [dict(row) for row in reports],
        "replan_events": [
            {"id": ev["id"], "kind": ev["kind"],
             "available_exposure": float(ev["available_exposure"]),
             "changes": ev["changes"] if isinstance(ev["changes"], list) else [],
             "reserved_total": float(ev["reserved_total"]), "created_at": ev["created_at"]}
            for ev in replans
        ],
    }


def list_days(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT d.code, d.label, d.exposure_quota, d.created_at, "
        "(SELECT count(*) FROM tour_sessions s WHERE s.day_code=d.code) AS session_count, "
        "(SELECT count(*) FROM tour_tiers t WHERE t.day_code=d.code) AS tier_count "
        "FROM tour_days d ORDER BY d.created_at, d.code").fetchall()
    return [dict(row) for row in rows]


def _persist_allocation(conn, code: str, specs: list[TourSession],
                        tier_objs: list[Tier], quota: float, policy: PlanningPolicy,
                        kind: str) -> dict[str, Any]:
    assignments = allocate(specs, tier_objs, quota, policy)
    reserved_total = 0.0
    for spec in specs:
        assignment = assignments[spec.code]
        reserved_total += assignment.reservation
        detail = {
            "menu": list(assignment.menu),
            "tier_index": assignment.tier_index,
            "label": assignment.label,
            "flux_lm": assignment.flux_lm,
            "lux_cap": assignment.lux_cap,
            "visibility_p10": assignment.visibility_p10,
            "upgraded": assignment.upgraded,
            **assignment.detail,
        }
        conn.execute(
            "UPDATE tour_sessions SET tier_code=%s, lights_off=%s, reserved_exposure=%s, "
            "plan_reason=%s, plan_detail=%s WHERE day_code=%s AND code=%s",
            (assignment.tier_code, assignment.off, assignment.reservation,
             assignment.reason, Jsonb(detail), code, spec.code))
    conn.execute(
        "INSERT INTO tour_replan_events(day_code, kind, available_exposure, changes, reserved_total) "
        "VALUES (%s,%s,%s,%s,%s)",
        (code, kind, quota, Jsonb([] if kind == "initial" else []), reserved_total))
    return {"assignments": assignments, "reserved_total": reserved_total}


def create_day(conn, body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise DomainError(422, "Request body must be a JSON object")
    code = str(_pick(body, ("code", "day_code", "id", "day"), "") or "").strip()
    if not code:
        raise DomainError(422, "Tour day code is required")
    label = str(_pick(body, ("label", "name", "title"), code) or code)
    quota = _num(_pick(body, ("exposure_quota", "quota", "budget", "daily_quota", "exposure_budget",
                              "曝光额度")))
    if quota < 0:
        raise DomainError(422, "Exposure quota must be non-negative")
    policy = PlanningPolicy(
        visibility_threshold=float(_num(_pick(
            body, ("visibility_threshold", "threshold", "p10_threshold", "visibility_line",
                   "可见率门槛", "过线门槛"), 0.40))),
        popular_booked=int(_num(_pick(
            body, ("popular_booked", "popular_threshold", "popular_count", "热门人数", "热门阈值"), 20))),
        small_booked=int(_num(_pick(
            body, ("small_booked", "small_threshold", "small_count", "小场人数", "小场阈值"), 8))),
        fair_upgrades=bool(_pick(body, ("fair_upgrades", "fair_fill", "轮询补升"), True)),
    )
    if not 0 <= policy.visibility_threshold <= 1:
        raise DomainError(422, "visibility_threshold must be between 0 and 1")
    if policy.popular_booked < 0 or policy.small_booked < 0:
        raise DomainError(422, "Attendance thresholds must be non-negative")

    conn.execute(
        "INSERT INTO tour_days(code, label, exposure_quota, visibility_threshold, "
        "popular_booked, small_booked, fair_upgrades) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (code, label, quota, policy.visibility_threshold, policy.popular_booked,
         policy.small_booked, policy.fair_upgrades))

    tier_payloads = body.get("tiers") or body.get("tier_catalogue") or body.get("gear") or []
    tier_objs: list[Tier] = []
    for raw in tier_payloads:
        tier = tier_from_dict(raw)
        tier_objs.append(tier)
        conn.execute(
            "INSERT INTO tour_tiers(day_code, code, label, shade_ref, ordinal, flux_lm, "
            "lux_cap, visibility_p10, visibility_p50, visibility_p90) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (code, tier.code, tier.label, tier.shade_ref, tier.ordinal, tier.flux_lm,
             tier.lux_cap, tier.visibility_p10, tier.visibility_p50, tier.visibility_p90))

    session_payloads = (body.get("sessions") or body.get("tour_sessions")
                        or body.get("events") or body.get("talks") or [])
    specs: list[TourSession] = []
    for raw in session_payloads:
        spec = session_from_dict(raw)
        specs.append(spec)
        # Insert as dark/pending: the allocation UPDATE below sets the chosen
        # tier and lights_off flag together (keeps the table CHECK invariant).
        conn.execute(
            "INSERT INTO tour_sessions(day_code, code, title, start_minute, duration_min, "
            "booked_count, capacity, priority, popular_override, small_override, lights_off) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, TRUE)",
            (code, spec.code, spec.title, spec.start_minute, spec.duration_min,
             spec.booked_count, spec.capacity, spec.priority, spec.popular, spec.small))

    # Initial allocation: gate, baseline floor, popularity upgrades and fair fill.
    assignments = allocate(specs, tier_objs, quota, policy)
    reserved_total = 0.0
    for spec in specs:
        assignment = assignments[spec.code]
        reserved_total += assignment.reservation
        detail = {
            "menu": list(assignment.menu), "tier_index": assignment.tier_index,
            "label": assignment.label, "flux_lm": assignment.flux_lm,
            "lux_cap": assignment.lux_cap, "visibility_p10": assignment.visibility_p10,
            "upgraded": assignment.upgraded, **assignment.detail,
        }
        conn.execute(
            "UPDATE tour_sessions SET tier_code=%s, lights_off=%s, reserved_exposure=%s, "
            "plan_reason=%s, plan_detail=%s WHERE day_code=%s AND code=%s",
            (assignment.tier_code, assignment.off, assignment.reservation,
             assignment.reason, Jsonb(detail), code, spec.code))
    conn.execute(
        "INSERT INTO tour_replan_events(day_code, kind, available_exposure, changes, reserved_total) "
        "VALUES (%s,'initial',%s,'[]'::jsonb,%s)", (code, quota, reserved_total))
    return day_view(conn, code)


def add_tier(conn, code: str, body: dict[str, Any]) -> dict[str, Any]:
    day_row(conn, code, lock=True)
    tier = tier_from_dict(body)
    conn.execute(
        "INSERT INTO tour_tiers(day_code, code, label, shade_ref, ordinal, flux_lm, "
        "lux_cap, visibility_p10, visibility_p50, visibility_p90) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (code, tier.code, tier.label, tier.shade_ref, tier.ordinal, tier.flux_lm,
         tier.lux_cap, tier.visibility_p10, tier.visibility_p50, tier.visibility_p90))
    return _tier_view(conn.execute(
        "SELECT * FROM tour_tiers WHERE day_code=%s AND code=%s", (code, tier.code)).fetchone())


def add_session(conn, code: str, body: dict[str, Any]) -> dict[str, Any]:
    day_row(conn, code, lock=True)
    spec = session_from_dict(body)
    conn.execute(
        "INSERT INTO tour_sessions(day_code, code, title, start_minute, duration_min, "
        "booked_count, capacity, priority, popular_override, small_override, lights_off) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, TRUE)",
        (code, spec.code, spec.title, spec.start_minute, spec.duration_min,
         spec.booked_count, spec.capacity, spec.priority, spec.popular, spec.small))
    replan = replan_day(conn, code)
    return {"session": _session_view(conn.execute(
        "SELECT * FROM tour_sessions WHERE day_code=%s AND code=%s", (code, spec.code)).fetchone()),
        "replan": replan}


def get_session(conn, code: str, session_code: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tour_sessions WHERE day_code=%s AND code=%s",
                       (code, session_code)).fetchone()
    if row is None:
        raise DomainError(404, "Tour session not found")
    return _session_view(row)


def lock_session(conn, code: str, session_code: str) -> dict[str, Any]:
    day_row(conn, code, lock=True)
    row = conn.execute(
        "SELECT * FROM tour_sessions WHERE day_code=%s AND code=%s FOR UPDATE",
        (code, session_code)).fetchone()
    if row is None:
        raise DomainError(404, "Tour session not found")
    if row["status"] != "planned":
        raise DomainError(409, {
            "code": "session_not_planned",
            "detail": f"Session {session_code} is already {row['status']}; the opening tier is locked",
            "session": _session_view(row)})
    conn.execute("UPDATE tour_sessions SET status='locked', locked_at=now() "
                "WHERE day_code=%s AND code=%s", (code, session_code))
    updated = conn.execute("SELECT * FROM tour_sessions WHERE day_code=%s AND code=%s",
                          (code, session_code)).fetchone()
    return {
        "lock": {
            "session_code": session_code,
            "at": updated["locked_at"],
            "tier_code": updated["tier_code"],
            "lights_off": bool(updated["lights_off"]),
            "reserved_exposure": float(updated["reserved_exposure"]),
            "reason": updated["plan_reason"],
        },
        "session": _session_view(updated),
        "ledger": _accounting(conn, code),
    }


def _replan_locked(conn, code: str, kind: str = "replan") -> dict[str, Any]:
    """Re-allocate planned sessions; caller must hold the tour_days row lock."""
    day = day_row(conn, code)
    policy = _policy(day)
    tier_rows = conn.execute("SELECT * FROM tour_tiers WHERE day_code=%s ORDER BY ordinal, code",
                             (code,)).fetchall()
    tiers = [tier_from_dict(row) for row in tier_rows]
    rows = conn.execute(
        "SELECT * FROM tour_sessions WHERE day_code=%s AND status='planned' "
        "ORDER BY start_minute, code FOR UPDATE", (code,)).fetchall()
    specs = [_spec(row) for row in rows]
    locked_res = float(conn.execute(
        "SELECT coalesce(sum(reserved_exposure),0) AS v FROM tour_sessions "
        "WHERE day_code=%s AND status='locked'", (code,)).fetchone()["v"])
    consumed = float(conn.execute(
        "SELECT coalesce(sum(measured_exposure),0) AS v FROM tour_sessions "
        "WHERE day_code=%s AND status='settled'", (code,)).fetchone()["v"])
    budget = max(0.0, float(day["exposure_quota"]) - locked_res - consumed)
    assignments = allocate(specs, tiers, budget, policy) if specs else {}
    changes: list[dict[str, Any]] = []
    reserved_total = 0.0
    for row, spec in zip(rows, specs, strict=True):
        assignment = assignments[spec.code]
        reserved_total += assignment.reservation
        old_tier = row["tier_code"]
        old_res = float(row["reserved_exposure"])
        if old_tier != assignment.tier_code or abs(old_res - assignment.reservation) > 1e-9:
            changes.append({
                "session_code": spec.code,
                "from_tier": old_tier,
                "to_tier": assignment.tier_code,
                "from_reservation": round(old_res, 6),
                "to_reservation": round(assignment.reservation, 6),
                "reason": assignment.reason,
            })
        detail = {
            "menu": list(assignment.menu), "tier_index": assignment.tier_index,
            "label": assignment.label, "flux_lm": assignment.flux_lm,
            "lux_cap": assignment.lux_cap, "visibility_p10": assignment.visibility_p10,
            "upgraded": assignment.upgraded, **assignment.detail,
        }
        conn.execute(
            "UPDATE tour_sessions SET tier_code=%s, lights_off=%s, reserved_exposure=%s, "
            "plan_reason=%s, plan_detail=%s WHERE day_code=%s AND code=%s",
            (assignment.tier_code, assignment.off, assignment.reservation,
             assignment.reason, Jsonb(detail), code, spec.code))
    event = conn.execute(
        "INSERT INTO tour_replan_events(day_code, kind, available_exposure, changes, reserved_total) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING id, created_at",
        (code, kind, budget, Jsonb(changes), reserved_total)).fetchone()
    return {
        "kind": kind,
        "available": round(budget, 6),
        "changes": changes,
        "reserved_total": round(reserved_total, 6),
        "event_id": event["id"],
        "created_at": event["created_at"],
    }


def replan_day(conn, code: str) -> dict[str, Any]:
    day_row(conn, code, lock=True)
    replan = _replan_locked(conn, code)
    return {"replan": replan, "day": day_view(conn, code), "ledger": _accounting(conn, code)}


def submit_report(conn, code: str, session_code: str, body: dict[str, Any],
                  idempotency_key: str | None = None) -> dict[str, Any]:
    if not isinstance(body, dict):
        body = {}
    alias_keys = ("report_ref", "idempotency_key", "idempotency-key", "report_id",
                  "client_ref", "receipt_ref", "callback_ref", "event_id", "回传编号")
    if idempotency_key and not _pick(body, alias_keys):
        body = {**body, "report_ref": idempotency_key}

    day_row(conn, code, lock=True)
    row = conn.execute(
        "SELECT * FROM tour_sessions WHERE day_code=%s AND code=%s FOR UPDATE",
        (code, session_code)).fetchone()
    if row is None:
        raise DomainError(404, "Tour session not found")

    report = report_from_dict(body, _spec(row))
    ref = report.report_ref

    # Retried callback: return the original settlement without refunding again.
    existing = conn.execute(
        "SELECT * FROM tour_refund_events WHERE day_code=%s AND report_ref=%s",
        (code, ref)).fetchone()
    if existing is not None:
        return {
            "duplicate": True,
            "already_settled": False,
            "settlement": _refund_view(existing),
            "replan": None,
            "ledger": _accounting(conn, code),
            "day": day_view(conn, code),
        }

    if row["status"] == "settled":
        prior = conn.execute(
            "SELECT * FROM tour_refund_events WHERE day_code=%s AND session_code=%s "
            "ORDER BY id DESC LIMIT 1", (code, session_code)).fetchone()
        return {
            "duplicate": False,
            "already_settled": True,
            "settlement": _refund_view(prior) if prior else None,
            "replan": None,
            "ledger": _accounting(conn, code),
            "day": day_view(conn, code),
        }

    if row["status"] != "locked":
        raise DomainError(409, {
            "code": "session_not_locked",
            "detail": f"Session {session_code} must be locked at opening before its measurement is posted",
            "session": _session_view(row)})

    reserved = float(row["reserved_exposure"])
    actual = report.measured_exposure
    refund = max(0.0, reserved - actual)
    overrun = max(0.0, actual - reserved)

    conn.execute(
        "INSERT INTO tour_measurement_reports(day_code, session_code, report_ref, "
        "measured_exposure, avg_lux, lit_minutes, arrived_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (code, session_code, ref, actual, report.avg_lux, report.lit_minutes,
         report.arrived_at))
    conn.execute(
        "INSERT INTO tour_refund_events(day_code, session_code, report_ref, tier_code, "
        "reserved_exposure, measured_exposure, refund_exposure, overrun_exposure) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (code, session_code, ref, row["tier_code"], reserved, actual, refund, overrun))
    conn.execute(
        "UPDATE tour_sessions SET status='settled', settled_at=now(), measured_exposure=%s, "
        "refund_exposure=%s, report_ref=%s WHERE day_code=%s AND code=%s",
        (actual, refund, ref, code, session_code))

    # The released surplus enlarges the pool for sessions still unstarted.
    replan = _replan_locked(conn, code, kind="replan_after_refund")
    settlement = {
        "report_ref": ref,
        "session_code": session_code,
        "tier_code": row["tier_code"],
        "reserved_exposure": round(reserved, 6),
        "measured_exposure": round(actual, 6),
        "refund_exposure": round(refund, 6),
        "overrun_exposure": round(overrun, 6),
        "settled_at": None,
    }
    return {
        "duplicate": False,
        "already_settled": False,
        "settlement": settlement,
        "replan": replan,
        "ledger": _accounting(conn, code),
        "day": day_view(conn, code),
    }


# Domain-vocabulary aliases for callers/tests that prefer the action wording.
create_tour_day = create_day
open_tour_day = create_day
get_tour_day = day_view
read_tour_day = day_view
list_tour_days = list_days
lock_tier = lock_session
start_tour_session = lock_session
post_measurement = submit_report
post_exposure_report = submit_report
record_measurement = submit_report
settle_session = submit_report
replan_tours = replan_day
reschedule_tours = replan_day
reallocate_tours = replan_day
