"""Paper-exhibit tour lighting: visibility gates, one shared exposure budget,
tier locking at opening, measured-exposure refunds with idempotent callbacks
and quota-driven replanning of sessions that have not started yet.

The module is intentionally free of database / web dependencies so the whole
day can be exercised with plain data structures (and unit tested without
PostgreSQL).  The persistent service in ``domain.tour_ledger`` loads the same
state into :class:`TourLightingDay`-compatible rows and mirrors these rules.

Vocabulary mapping to the brief
-------------------------------
* 讲解场 (session)      -> :class:`TourSession` (duration + booked count)
* 档 (lighting tier)   -> :class:`Tier` (luminous flux + surface lux cap and
                          shade-based lateral-visibility P10/P50/P90)
* 低分位过线才可用      -> :func:`tier_passes_gate` on ``visibility_p10``
* 整场熄灯              -> the ``off`` assignment (zero exposure)
* 曝光额度              -> ``quota`` in lux*minute; a reservation is
                          ``lux_cap * duration_min``
* 开场锁档              -> :meth:`TourLightingDay.lock`
* 散场退余量            -> :meth:`TourLightingDay.submit_report`
* 晚到记录归原场        -> reports are always routed by their own session code
* 重试不重复退额        -> reports are deduplicated by ``report_ref``
* 腾额度重排未开场灯    -> :meth:`TourLightingDay.replan`
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Sequence
from uuid import uuid4

__all__ = [
    "OFF", "PLANNED", "LOCKED", "SETTLED",
    "REASON_BASELINE", "REASON_POPULAR_UPGRADE", "REASON_UPGRADE",
    "REASON_FAIR_UPGRADE", "REASON_OFF_NO_TIER", "REASON_OFF_BUDGET", "REASON_LOCKED",
    "TourLightingError", "Tier", "TourSession", "SessionSpec", "Tour",
    "PlanningPolicy", "SchedulePolicy", "BudgetPolicy",
    "Assignment", "DayPlan", "MeasurementReport", "Settlement", "ReportOutcome",
    "ReplanOutcome", "TourLightingDay", "TourSchedule", "LightingDay",
    "ExposureLedger", "ExposureDay", "TourPlanner", "LightingScheduler",
    "tier_from_dict", "session_from_dict", "report_from_dict", "parse_clock_minutes",
    "tier_passes_gate", "evaluate_gate", "usable_tiers", "filter_usable_tiers",
    "is_popular", "is_small", "allocate", "allocate_tiers", "select_tiers",
    "plan_day", "build_plan", "schedule_day", "plan_tours",
    "make_tier", "make_session", "make_report",
]

#: Sentinel stored as ``tier_code`` / assignment tier for a whole dark session.
OFF = "off"

PLANNED = "planned"   # 未开场：档位仍可重排
LOCKED = "locked"     # 已开场：档位锁定，预留不可变
SETTLED = "settled"   # 已散场：实测曝光已结算，余量已退回

#: Reason codes returned on assignments / ledger views.
REASON_BASELINE = "baseline"              # 分到最低可用档（整场有灯的底线）
REASON_POPULAR_UPGRADE = "popular_upgrade"  # 热门场按额度升到更清楚的档
REASON_UPGRADE = "upgrade"                # 优先级升级
REASON_FAIR_UPGRADE = "fair_upgrade"      # 剩余额度的轮询补升
REASON_OFF_NO_TIER = "off_no_usable_tier"  # 没有任何低分位过线的档
REASON_OFF_BUDGET = "off_budget"          # 额度不足以保底线， rationing 熄灯
REASON_LOCKED = "locked"


class TourLightingError(Exception):
    """Business rule violation; ``status`` mirrors the HTTP status to raise."""

    def __init__(self, message: str, status: int = 409, code: str | None = None,
                 state: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.state = state or {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    try:
        return float(text)
    except ValueError:
        return default


def _pick(data: dict[str, Any], keys: Sequence[str], default: Any = None) -> Any:
    """Case-insensitive alias lookup over a request / row mapping."""
    lowered = {str(k).strip().lower(): v for k, v in data.items()}
    for key in keys:
        if key.lower() in lowered and lowered[key.lower()] is not None:
            return lowered[key.lower()]
    return default


def parse_clock_minutes(value: Any) -> int | None:
    """Accept ``"08:30"`` / ``"8:30"`` as minutes from midnight."""
    if value is None or isinstance(value, (int, float)):
        return int(value) if value is not None else None
    text = str(value).strip()
    if ":" in text:
        parts = text.split(":")
        try:
            return int(parts[0]) * 60 + int(float(parts[1]))
        except (ValueError, IndexError):
            return None
    try:
        return int(float(text))
    except ValueError:
        return None


@dataclass(frozen=True)
class Tier:
    """One lighting gear/step with its photometric envelope for the shade."""

    code: str
    label: str = ""
    flux_lm: float = 0.0          # 光通量 (lm)
    lux_cap: float = 0.0          # 展面照度上限 (lux)
    visibility_p10: float = 0.0   # 侧边可见率低分位（P10）
    visibility_p50: float | None = None
    visibility_p90: float | None = None
    shade_ref: str | None = None  # 罩片 / 罩料版本
    ordinal: int = 0              # 档位次序（低 -> 高）

    @property
    def low_visibility(self) -> float:
        return self.visibility_p10

    def passes_gate(self, threshold: float, eps: float = 1e-12) -> bool:
        return self.lux_cap > 0 and self.visibility_p10 + eps >= threshold

    def reservation(self, duration_min: float) -> float:
        """Exposure reserved by this tier for a session (lux*minute)."""
        return self.lux_cap * float(duration_min)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "label": self.label or self.code,
            "flux_lm": self.flux_lm,
            "lux_cap": self.lux_cap,
            "visibility": {
                "p10": self.visibility_p10,
                "p50": self.visibility_p50,
                "p90": self.visibility_p90,
            },
            "visibility_p10": self.visibility_p10,
            "visibility_p50": self.visibility_p50,
            "visibility_p90": self.visibility_p90,
            "shade_ref": self.shade_ref,
            "ordinal": self.ordinal,
        }


def tier_from_dict(data: Tier | dict[str, Any]) -> Tier:
    if isinstance(data, Tier):
        return data
    if not isinstance(data, dict):
        raise TourLightingError("Tier must be an object", 422, "bad_tier")
    quantiles = data.get("visibility") if isinstance(data.get("visibility"), dict) else {}
    p10 = _num(_pick(data, ("visibility_p10", "p10", "low_quantile",
                            "visibility_low", "lateral_visibility_p10", "side_visibility_p10",
                            "low_visibility", "vis_p10")),
               _num(quantiles.get("p10") if quantiles else None))
    p50 = _pick(data, ("visibility_p50", "p50", "median_quantile", "vis_p50"))
    p90 = _pick(data, ("visibility_p90", "p90", "high_quantile", "vis_p90"))
    code = str(_pick(data, ("code", "tier_code", "id", "gear_code", "level_code", "档号"), "")).strip()
    if not code:
        raise TourLightingError("Tier code is required", 422, "tier_code_required")
    return Tier(
        code=code,
        label=str(_pick(data, ("label", "name", "title", "tier_label", "档位名称"), code)) or code,
        flux_lm=_num(_pick(data, ("flux_lm", "flux", "luminous_flux", "source_flux", "光通量"))),
        lux_cap=_num(_pick(data, ("lux_cap", "illuminance_cap", "max_lux", "cap_lux",
                                  "upper_lux", "surface_lux_cap", "展面照度上限", "照度上限"))),
        visibility_p10=p10,
        visibility_p50=None if p50 is None else _num(p50),
        visibility_p90=None if p90 is None else _num(p90),
        shade_ref=_pick(data, ("shade_ref", "shade_code", "shade", "shade_lot", "lot_code", "罩片")),
        ordinal=int(_num(_pick(data, ("ordinal", "order", "rank", "level", "step"), 0))),
    )


@dataclass(frozen=True)
class TourSession:
    """A guided paper-exhibit session (讲解场)."""

    code: str
    duration_min: int
    booked_count: int = 0        # 预约人数
    start_minute: int = 0       # 开场时刻（分钟，自午夜）；仅用于排序
    title: str = ""
    capacity: int | None = None
    popular: bool | None = None  # 显式热门标记，覆盖人数阈值
    small: bool | None = None    # 显式小场标记
    priority: int | None = None  # 显式清晰度优先级（越大越先升级）

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "title": self.title or self.code,
            "start_minute": self.start_minute,
            "start_at": f"{self.start_minute // 60:02d}:{self.start_minute % 60:02d}",
            "duration_min": self.duration_min,
            "booked_count": self.booked_count,
            "capacity": self.capacity,
            "popular": self.popular,
            "small": self.small,
            "priority": self.priority,
        }


# Backwards/forwards-friendly aliases.
SessionSpec = TourSession
Tour = TourSession


def session_from_dict(data: TourSession | dict[str, Any]) -> TourSession:
    if isinstance(data, TourSession):
        return data
    if not isinstance(data, dict):
        raise TourLightingError("Session must be an object", 422, "bad_session")
    code = str(_pick(data, ("code", "session_code", "tour_code", "id", "场号", "场次号"), "")).strip()
    if not code:
        raise TourLightingError("Session code is required", 422, "session_code_required")
    duration = _pick(data, ("duration_min", "duration", "duration_minutes", "length_min",
                            "minutes", "时长", "时长分钟"))
    duration_min = int(_num(duration, 0))
    if duration_min <= 0:
        # Some payloads carry an end time instead of a duration.
        start = parse_clock_minutes(_pick(data, ("start_minute", "start_at", "start_time", "开场")))
        end = parse_clock_minutes(_pick(data, ("end_minute", "end_at", "end_time", "散场", "结束")))
        if start is not None and end is not None and end > start:
            duration_min = end - start
    if duration_min <= 0:
        raise TourLightingError(f"Session {code} needs a positive duration", 422, "duration_required")
    start_value = _pick(data, ("start_minute", "start_at", "start_time", "开场时间", "start"))
    start_minute = parse_clock_minutes(start_value)
    if start_minute is None:
        start_minute = int(_num(start_value, 0))
    capacity = _pick(data, ("capacity", "max_attendees", "seats", "容量"))
    popular = _pick(data, ("popular", "is_popular", "hot", "热门"))
    small = _pick(data, ("small", "is_small", "small_session", "小场"))
    return TourSession(
        code=code,
        duration_min=duration_min,
        booked_count=int(_num(_pick(data, ("booked_count", "booked", "reservations", "reserved_count",
                                          "attendees", "headcount", "预约人数", "预约数"), 0))),
        start_minute=start_minute,
        title=str(_pick(data, ("title", "label", "name", "topic", "主题"), code)) or code,
        capacity=None if capacity is None else int(_num(capacity)),
        popular=None if popular is None else bool(popular),
        small=None if small is None else bool(small),
        priority=None if _pick(data, ("priority", "clarity_priority", "优先级")) is None
        else int(_num(_pick(data, ("priority", "clarity_priority", "优先级")))),
    )


@dataclass(frozen=True)
class PlanningPolicy:
    """Tunable business thresholds for the allocation policy."""

    visibility_threshold: float = 0.40  # P10 过线门槛
    popular_booked: int = 20             # 预约人数 >= 该值视为热门场
    small_booked: int = 8                # 预约人数 <= 该值视为小场
    guarantee_small_baseline: bool = True
    fair_upgrades: bool = True          # 剩余额度按时间轮询补升

    def to_dict(self) -> dict[str, Any]:
        return {
            "visibility_threshold": self.visibility_threshold,
            "popular_booked": self.popular_booked,
            "small_booked": self.small_booked,
            "guarantee_small_baseline": self.guarantee_small_baseline,
            "fair_upgrades": self.fair_upgrades,
        }


SchedulePolicy = PlanningPolicy
BudgetPolicy = PlanningPolicy


@dataclass
class Assignment:
    """The chosen lighting for one session at a planning/replan moment."""

    session_code: str
    tier_code: str | None          # None means whole-session lights off
    off: bool
    label: str
    flux_lm: float
    lux_cap: float
    visibility_p10: float | None
    reservation: float             # lux_cap * duration_min
    reason: str
    tier_index: int | None = None
    menu: tuple[str, ...] = ()
    upgraded: bool = False
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_code": self.session_code,
            "tier_code": None if self.off else self.tier_code,
            "lights_off": self.off,
            "label": self.label,
            "flux_lm": self.flux_lm,
            "lux_cap": self.lux_cap,
            "visibility_p10": self.visibility_p10,
            "reservation_exposure": round(self.reservation, 6),
            "reason": self.reason,
            "tier_index": self.tier_index,
            "usable_tiers": list(self.menu),
            "upgraded": self.upgraded,
            **self.detail,
        }


@dataclass(frozen=True)
class DayPlan:
    day_code: str
    quota: float
    policy: PlanningPolicy
    assignments: dict[str, Assignment]
    order: tuple[str, ...]
    available: float
    reserved_total: float
    remaining: float
    lit_sessions: tuple[str, ...]
    off_sessions: tuple[str, ...]
    popular_upgraded: tuple[str, ...]
    small_lit: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "day_code": self.day_code,
            "quota": self.quota,
            "policy": self.policy.to_dict(),
            "available": round(self.available, 6),
            "reserved_total": round(self.reserved_total, 6),
            "remaining": round(self.remaining, 6),
            "lit_sessions": list(self.lit_sessions),
            "off_sessions": list(self.off_sessions),
            "popular_upgraded": list(self.popular_upgraded),
            "small_lit": list(self.small_lit),
            "assignments": {code: assignment.to_dict() for code, assignment in self.assignments.items()},
        }


@dataclass(frozen=True)
class MeasurementReport:
    report_ref: str
    session_code: str
    measured_exposure: float       # normalized lux*minute
    avg_lux: float | None = None
    lit_minutes: int | None = None
    arrived_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_ref": self.report_ref,
            "session_code": self.session_code,
            "measured_exposure": self.measured_exposure,
            "avg_lux": self.avg_lux,
            "lit_minutes": self.lit_minutes,
            "arrived_at": self.arrived_at,
        }


def report_from_dict(data: MeasurementReport | dict[str, Any],
                     session: TourSession | None = None) -> MeasurementReport:
    if isinstance(data, MeasurementReport):
        return data
    if not isinstance(data, dict):
        raise TourLightingError("Measurement report must be an object", 422, "bad_report")
    ref = str(_pick(data, ("report_ref", "idempotency_key", "idempotency-key", "report_id",
                          "client_ref", "receipt_ref", "callback_ref", "event_id", "回传编号"),
                    "") or "").strip()
    session_code = str(_pick(data, ("session_code", "tour_code", "session", "tour_id",
                                   "session_id", "场次", "原场"), "")).strip()
    if not session_code and session is not None:
        session_code = session.code
    if not session_code:
        raise TourLightingError("Measurement report must name the original session", 422,
                                "session_code_required")
    duration = session.duration_min if session is not None else None
    minutes = _pick(data, ("lit_minutes", "minutes", "duration_min", "duration", "时长"))
    lit_minutes = int(_num(minutes, duration or 0)) or None
    exposure = _pick(data, ("measured_exposure", "exposure", "integrated_exposure",
                            "exposure_lux_min", "measured", "actual_exposure", "实测曝光", "曝光量"))
    avg_lux = _pick(data, ("avg_lux", "measured_lux", "average_lux", "mean_lux", "illuminance",
                           "measured_illuminance", "实测照度", "平均照度"))
    if exposure is not None:
        measured = _num(exposure)
        avg_value = None if avg_lux is None else _num(avg_lux)
    elif avg_lux is not None:
        avg_value = _num(avg_lux)
        measured = avg_value * float(lit_minutes or duration or 0)
    else:
        raise TourLightingError("Measurement report needs measured exposure or average lux",
                                422, "measurement_required")
    if measured < 0:
        raise TourLightingError("Measured exposure cannot be negative", 422, "bad_measurement")
    arrived = _pick(data, ("arrived_at", "reported_at", "received_at", "measured_at", "timestamp", "到达时间"))
    return MeasurementReport(
        report_ref=ref or f"RPT-{uuid4().hex[:12]}",
        session_code=session_code,
        measured_exposure=measured,
        avg_lux=avg_value,
        lit_minutes=lit_minutes,
        arrived_at=None if arrived is None else str(arrived),
    )


def tier_passes_gate(tier: Tier, threshold: float) -> bool:
    """Only tiers whose low quantile (P10) clears the visibility line are usable."""
    return tier.passes_gate(threshold)


def usable_tiers(tiers: Iterable[Tier | dict[str, Any]], policy: PlanningPolicy | None = None
                 ) -> list[Tier]:
    """Gate + deterministic low-to-high ordering of the usable catalogue."""
    policy = policy or PlanningPolicy()
    parsed = [tier_from_dict(t) for t in tiers]
    return sorted(
        (t for t in parsed if t.passes_gate(policy.visibility_threshold)),
        key=lambda t: (t.lux_cap, t.flux_lm, t.ordinal, t.code),
    )


def is_popular(session: TourSession, policy: PlanningPolicy) -> bool:
    if session.popular is not None:
        return session.popular
    return session.booked_count >= policy.popular_booked


def is_small(session: TourSession, policy: PlanningPolicy) -> bool:
    if session.small is not None:
        return session.small
    return session.booked_count <= policy.small_booked


def _tol(budget: float) -> float:
    return 1e-7 * max(1.0, abs(budget))


def _off_assignment(session: TourSession, reason: str, menu: Sequence[Tier]) -> Assignment:
    return Assignment(
        session_code=session.code, tier_code=None, off=True,
        label="整场熄灯", flux_lm=0.0, lux_cap=0.0, visibility_p10=None,
        reservation=0.0, reason=reason, tier_index=None,
        menu=tuple(t.code for t in menu),
    )


def allocate(sessions: Sequence[TourSession], tiers: Sequence[Tier], budget: float,
             policy: PlanningPolicy | None = None) -> dict[str, Assignment]:
    """Deterministic priority allocation for the given (not-yet-locked) sessions.

    Rules, in order:

    1. The P10 visibility gate removes every failing tier; a session with no
       usable tier is dark (``off_no_usable_tier``).
    2. Every session first receives its cheapest usable tier (the whole-session
       light floor).  If the summed baselines exceed the budget, small sessions
       are protected first (chronological), the rest go dark with
       ``off_budget``.
    3. Leftover quota upgrades sessions in clarity-priority order (explicit
       priority, then popular / booked count); each session climbs to the
       highest tier its incremental reservation affords.  Popular sessions get
       the clearest patterns first.
    4. Any remaining quota is spent by a chronological round-robin of single
       tier steps so small/regular sessions can also climb.

    The result never reserves more than ``budget`` (within float tolerance) and
    is fully deterministic for equal inputs.
    """
    policy = policy or PlanningPolicy()
    budget = max(0.0, float(budget))
    catalogue = [tier_from_dict(t) if not isinstance(t, Tier) else t for t in tiers]
    menus: dict[str, list[Tier]] = {
        s.code: usable_tiers(catalogue, policy) for s in sessions
    }
    assignments: dict[str, Assignment] = {}
    remaining = budget

    def afford(cost: float) -> bool:
        return cost <= remaining + _tol(budget)

    # ---- Step 1+2: baseline floor with small-session protection -------------
    baseline_cost = {s.code: (menus[s.code][0].reservation(s.duration_min)
                              if menus[s.code] else 0.0) for s in sessions}
    total_baseline = sum(baseline_cost.values())
    granted: set[str] = set()
    if total_baseline <= budget + _tol(budget):
        for s in sessions:
            if menus[s.code]:
                granted.add(s.code)
                remaining -= baseline_cost[s.code]
    elif policy.guarantee_small_baseline:
        order = sorted(sessions, key=lambda s: (
            0 if is_small(s, policy) else 1, s.start_minute, s.code))
        for s in order:
            menu = menus[s.code]
            cost = baseline_cost[s.code]
            if menu and afford(cost):
                granted.add(s.code)
                remaining -= cost
    else:
        # No protection policy: grant baselines chronologically until spent.
        for s in sorted(sessions, key=lambda s: (s.start_minute, s.code)):
            menu = menus[s.code]
            cost = baseline_cost[s.code]
            if menu and afford(cost):
                granted.add(s.code)
                remaining -= cost

    current_index: dict[str, int] = {}
    for s in sessions:
        menu = menus[s.code]
        if s.code not in granted:
            reason = REASON_OFF_NO_TIER if not menu else REASON_OFF_BUDGET
            assignments[s.code] = _off_assignment(s, reason, menu)
            continue
        tier = menu[0]
        current_index[s.code] = 0
        assignments[s.code] = Assignment(
            session_code=s.code, tier_code=tier.code, off=False, label=tier.label or tier.code,
            flux_lm=tier.flux_lm, lux_cap=tier.lux_cap, visibility_p10=tier.visibility_p10,
            reservation=tier.reservation(s.duration_min), reason=REASON_BASELINE,
            tier_index=0, menu=tuple(t.code for t in menu),
        )

    # ---- Step 3: priority maximal upgrades (popular clarity first) ----------
    def priority_key(s: TourSession) -> tuple:
        if s.priority is not None:
            return (0, -s.priority, s.start_minute, s.code)
        return (1 if not is_popular(s, policy) else 0, -s.booked_count,
                s.start_minute, s.code)

    for s in sorted((s for s in sessions if s.code in granted), key=priority_key):
        menu = menus[s.code]
        idx = current_index[s.code]
        current = assignments[s.code]
        current_cost = current.reservation
        for j in range(idx + 1, len(menu)):
            tier = menu[j]
            new_cost = tier.reservation(s.duration_min)
            delta = new_cost - current_cost
            if delta <= _tol(budget) or delta <= remaining + _tol(budget):
                remaining -= delta
                current_cost = new_cost
                idx = j
                reason = REASON_POPULAR_UPGRADE if is_popular(s, policy) else REASON_UPGRADE
                assignments[s.code] = replace(
                    current, tier_code=tier.code, label=tier.label or tier.code,
                    flux_lm=tier.flux_lm, lux_cap=tier.lux_cap,
                    visibility_p10=tier.visibility_p10, reservation=new_cost,
                    reason=reason, tier_index=j, upgraded=True,
                )
            else:
                break  # caps are ascending; every later tier costs more
        current_index[s.code] = idx

    # ---- Step 4: chronological round-robin single-step fair fill ------------
    if policy.fair_upgrades:
        progressing = True
        while progressing:
            progressing = False
            for s in sorted((s for s in sessions if s.code in granted),
                            key=lambda s: (s.start_minute, s.code)):
                menu = menus[s.code]
                idx = current_index[s.code]
                if idx + 1 >= len(menu):
                    continue
                current = assignments[s.code]
                tier = menu[idx + 1]
                new_cost = tier.reservation(s.duration_min)
                delta = new_cost - current.reservation
                if delta <= remaining + _tol(budget):
                    remaining -= delta
                    current_index[s.code] = idx + 1
                    assignments[s.code] = replace(
                        current, tier_code=tier.code, label=tier.label or tier.code,
                        flux_lm=tier.flux_lm, lux_cap=tier.lux_cap,
                        visibility_p10=tier.visibility_p10, reservation=new_cost,
                        reason=REASON_FAIR_UPGRADE, tier_index=idx + 1, upgraded=True,
                    )
                    progressing = True

    return assignments


def plan_day(quota: float, sessions: Sequence[TourSession | dict],
             tiers: Sequence[Tier | dict], policy: PlanningPolicy | None = None,
             day_code: str = "DAY") -> DayPlan:
    """Stateless one-shot planning of a whole day (all sessions unstarted)."""
    policy = policy or PlanningPolicy()
    specs = [session_from_dict(s) for s in sessions]
    assignments = allocate(specs, list(tiers), quota, policy)
    reserved = sum(a.reservation for a in assignments.values())
    lit = tuple(c for c, a in assignments.items() if not a.off)
    off = tuple(c for c, a in assignments.items() if a.off)
    popular_up = tuple(
        s.code for s in specs
        if assignments[s.code].reason == REASON_POPULAR_UPGRADE
    )
    small_lit = tuple(s.code for s in specs if is_small(s, policy) and not assignments[s.code].off)
    return DayPlan(
        day_code=day_code, quota=float(quota), policy=policy, assignments=assignments,
        order=tuple(s.code for s in specs), available=float(quota),
        reserved_total=reserved, remaining=max(0.0, float(quota) - reserved),
        lit_sessions=lit, off_sessions=off, popular_upgraded=popular_up, small_lit=small_lit,
    )


@dataclass
class _SessionRuntime:
    spec: TourSession
    status: str = PLANNED
    tier_code: str | None = None
    off: bool = True
    reserved: float = 0.0
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    locked_at: str | None = None
    settled_at: str | None = None
    measured_exposure: float | None = None
    refund: float = 0.0
    report_ref: str | None = None


@dataclass(frozen=True)
class Settlement:
    report_ref: str
    session_code: str
    tier_code: str | None
    reserved_exposure: float
    measured_exposure: float
    refund_exposure: float
    overrun_exposure: float
    settled_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_ref": self.report_ref,
            "session_code": self.session_code,
            "tier_code": self.tier_code,
            "reserved_exposure": round(self.reserved_exposure, 6),
            "measured_exposure": round(self.measured_exposure, 6),
            "refund_exposure": round(self.refund_exposure, 6),
            "overrun_exposure": round(self.overrun_exposure, 6),
            "settled_at": self.settled_at,
        }


@dataclass(frozen=True)
class ReportOutcome:
    settlement: Settlement
    duplicate: bool
    already_settled: bool
    ledger: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.settlement.to_dict(),
            "duplicate": self.duplicate,
            "already_settled": self.already_settled,
            "ledger": self.ledger,
        }


@dataclass(frozen=True)
class ReplanOutcome:
    available: float
    plan: DayPlan
    changes: tuple[dict[str, Any], ...]
    event: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": round(self.available, 6),
            "changes": list(self.changes),
            "plan": self.plan.to_dict(),
            "event": self.event,
        }


class TourLightingDay:
    """Stateful whole-day lighting ledger with the full opening/settle/replan cycle.

    The in-memory implementation is the reference behavior used by tests and
    mirrored by the PostgreSQL service.  All operations are deterministic apart
    from generated report refs / timestamps.
    """

    def __init__(self, quota: float, sessions: Sequence[TourSession | dict] = (),
                 tiers: Sequence[Tier | dict] = (), policy: PlanningPolicy | dict | None = None,
                 day_code: str = "DAY", now: Callable[[], str] | None = None):
        self.day_code = str(day_code)
        self.quota = max(0.0, float(quota))
        if isinstance(policy, dict):
            policy = PlanningPolicy(**{k: v for k, v in policy.items()
                                       if k in PlanningPolicy.__dataclass_fields__})
        self.policy = policy or PlanningPolicy()
        self._now = now or _now_iso
        self.tiers: list[Tier] = [tier_from_dict(t) for t in tiers]
        self._tier_index = {t.code: t for t in self.tiers}
        specs = [session_from_dict(s) for s in sessions]
        if len({s.code for s in specs}) != len(specs):
            raise TourLightingError("Duplicate session codes in one day", 422, "duplicate_session")
        self.order: list[str] = [s.code for s in specs]
        self.sessions: dict[str, _SessionRuntime] = {
            s.code: _SessionRuntime(spec=s) for s in specs
        }
        self.assignments: dict[str, Assignment] = {}
        self.settlements: dict[str, Settlement] = {}
        self.session_settlement: dict[str, Settlement] = {}
        self.lock_events: list[dict[str, Any]] = []
        self.refund_events: list[dict[str, Any]] = []
        self.replan_events: list[dict[str, Any]] = []
        self.plan()

    # ---- accounting --------------------------------------------------------
    def _runtime(self, code: str) -> _SessionRuntime:
        if code not in self.sessions:
            raise TourLightingError(f"Unknown session {code}", 404, "session_not_found")
        return self.sessions[code]

    @property
    def locked_reserved(self) -> float:
        return sum(st.reserved for st in self.sessions.values() if st.status == LOCKED)

    @property
    def planned_reserved(self) -> float:
        return sum(st.reserved for st in self.sessions.values() if st.status == PLANNED)

    @property
    def held_reserved(self) -> float:
        """Reservations still earmarked for planned + locked sessions."""
        return self.planned_reserved + self.locked_reserved

    @property
    def consumed_exposure(self) -> float:
        """Measured exposure already finalised for settled sessions."""
        return sum(st.measured_exposure or 0.0 for st in self.sessions.values()
                   if st.status == SETTLED)

    @property
    def refunded_exposure(self) -> float:
        return sum(ev["refund_exposure"] for ev in self.refund_events)

    @property
    def upcoming_budget(self) -> float:
        """Pool available when (re)allocating only not-yet-started sessions."""
        return max(0.0, self.quota - self.locked_reserved - self.consumed_exposure)

    @property
    def free_balance(self) -> float:
        return self.quota - self.held_reserved - self.consumed_exposure

    def accounting(self) -> dict[str, float]:
        return {
            "quota": self.quota,
            "locked_reserved": round(self.locked_reserved, 6),
            "planned_reserved": round(self.planned_reserved, 6),
            "held_reserved": round(self.held_reserved, 6),
            "consumed_exposure": round(self.consumed_exposure, 6),
            "refunded_exposure": round(self.refunded_exposure, 6),
            "upcoming_budget": round(self.upcoming_budget, 6),
            "free_balance": round(self.free_balance, 6),
        }

    # ---- planning ----------------------------------------------------------
    def _build_plan(self, codes: Sequence[str], budget: float) -> DayPlan:
        specs = [self.sessions[c].spec for c in codes]
        assignments = allocate(specs, self.tiers, budget, self.policy)
        reserved = sum(a.reservation for a in assignments.values())
        lit = tuple(c for c, a in assignments.items() if not a.off)
        off = tuple(c for c, a in assignments.items() if a.off)
        popular_up = tuple(c for c in codes
                           if assignments[c].reason == REASON_POPULAR_UPGRADE)
        small_lit = tuple(c for c in codes
                          if is_small(self.sessions[c].spec, self.policy)
                          and not assignments[c].off)
        return DayPlan(
            day_code=self.day_code, quota=self.quota, policy=self.policy,
            assignments=assignments, order=tuple(codes), available=budget,
            reserved_total=reserved, remaining=max(0.0, budget - reserved),
            lit_sessions=lit, off_sessions=off, popular_upgraded=popular_up,
            small_lit=small_lit,
        )

    def plan(self) -> DayPlan:
        """Initial allocation for every session (all are unstarted at creation)."""
        codes = [c for c in self.order if self.sessions[c].status == PLANNED]
        plan = self._build_plan(codes, self.quota)
        self._apply_assignments(plan)
        self.replan_events.append({
            "kind": "initial", "at": self._now(), "available": self.quota,
            "changes": [], "reserved_total": plan.reserved_total,
        })
        return plan

    def _apply_assignments(self, plan: DayPlan) -> None:
        for code, assignment in plan.assignments.items():
            self.assignments[code] = assignment
            runtime = self.sessions[code]
            runtime.tier_code = assignment.tier_code
            runtime.off = assignment.off
            runtime.reserved = assignment.reservation
            runtime.reason = assignment.reason
            runtime.detail = dict(assignment.detail)

    def replan(self) -> ReplanOutcome:
        """Re-allocate every not-yet-started session with the freed-up quota.

        Locked sessions keep their frozen tier/reservation; settled sessions
        keep their measured consumption.  Returns the new plan and the exact
        per-session changes.
        """
        codes = [c for c in self.order if self.sessions[c].status == PLANNED]
        budget = self.upcoming_budget
        new_plan = self._build_plan(codes, budget)
        changes: list[dict[str, Any]] = []
        for code in codes:
            old = self.assignments.get(code)
            new = new_plan.assignments[code]
            old_tier = None if old is None else old.tier_code
            old_res = 0.0 if old is None else old.reservation
            if old_tier != new.tier_code or abs(old_res - new.reservation) > 1e-9:
                changes.append({
                    "session_code": code,
                    "from_tier": old_tier,
                    "to_tier": new.tier_code,
                    "from_reservation": round(old_res, 6),
                    "to_reservation": round(new.reservation, 6),
                    "reason": new.reason,
                })
        self._apply_assignments(new_plan)
        event = {
            "kind": "replan", "at": self._now(), "available": round(budget, 6),
            "changes": changes, "reserved_total": round(new_plan.reserved_total, 6),
        }
        self.replan_events.append(event)
        return ReplanOutcome(available=budget, plan=new_plan,
                             changes=tuple(changes), event=event)

    # ---- lifecycle ---------------------------------------------------------
    def lock(self, session_code: str, at: str | None = None) -> dict[str, Any]:
        """Lock the current tier at session opening; the choice is frozen."""
        runtime = self._runtime(session_code)
        if runtime.status != PLANNED:
            raise TourLightingError(
                f"Session {session_code} is already {runtime.status}; its tier is locked",
                409, "session_not_planned", self.view())
        assignment = self.assignments.get(session_code)
        if assignment is None:
            raise TourLightingError("No plan exists for session", 409, "no_plan")
        runtime.status = LOCKED
        runtime.locked_at = at or self._now()
        event = {
            "session_code": session_code,
            "at": runtime.locked_at,
            "tier_code": assignment.tier_code,
            "lights_off": assignment.off,
            "reserved_exposure": round(assignment.reservation, 6),
            "reason": assignment.reason,
        }
        self.lock_events.append(event)
        return {"session": self.session_view(session_code), "lock": event}

    #: readable alias for the opening action
    lock_tier = lock
    start_session = lock
    open_session = lock

    def submit_report(self, report: MeasurementReport | dict[str, Any]) -> ReportOutcome:
        """Process one exposure callback: attribute to the original session,
        settle the refund once, and deduplicate retries by ``report_ref``."""
        payload = report if isinstance(report, dict) else None
        session_hint = None
        if payload is not None:
            code_hint = str(_pick(payload, ("session_code", "tour_code", "session", "tour_id",
                                            "session_id", "场次", "原场"), "")).strip()
            session_hint = self.sessions.get(code_hint) if code_hint else None
        measured = report_from_dict(report, session_hint.spec if session_hint else None)
        ref = measured.report_ref

        # Retry of the exact same callback -> replay the original settlement,
        # never refund a second time.
        prior = self.settlements.get(ref)
        if prior is not None:
            return ReportOutcome(settlement=prior, duplicate=True, already_settled=False,
                                 ledger=self.accounting())

        runtime = self._runtime(measured.session_code)  # late records route to the original field
        if runtime.status == SETTLED:
            # A distinct callback after settlement: the original refund stands.
            original = self.session_settlement[runtime.spec.code]
            return ReportOutcome(settlement=original, duplicate=False, already_settled=True,
                                 ledger=self.accounting())
        if runtime.status != LOCKED:
            raise TourLightingError(
                f"Session {measured.session_code} has not been locked at opening",
                409, "session_not_locked", self.view())

        reserved = runtime.reserved
        actual = measured.measured_exposure
        refund = max(0.0, reserved - actual)
        overrun = max(0.0, actual - reserved)
        settlement = Settlement(
            report_ref=ref, session_code=runtime.spec.code, tier_code=runtime.tier_code,
            reserved_exposure=reserved, measured_exposure=actual,
            refund_exposure=refund, overrun_exposure=overrun, settled_at=self._now(),
        )
        self.settlements[ref] = settlement
        self.session_settlement[runtime.spec.code] = settlement
        runtime.status = SETTLED
        runtime.settled_at = settlement.settled_at
        runtime.measured_exposure = actual
        runtime.refund = refund
        runtime.report_ref = ref
        self.refund_events.append({
            "report_ref": ref,
            "session_code": runtime.spec.code,
            "tier_code": runtime.tier_code,
            "reserved_exposure": round(reserved, 6),
            "measured_exposure": round(actual, 6),
            "refund_exposure": round(refund, 6),
            "overrun_exposure": round(overrun, 6),
            "at": settlement.settled_at,
        })
        return ReportOutcome(settlement=settlement, duplicate=False, already_settled=False,
                             ledger=self.accounting())

    record_measurement = submit_report
    settle_report = submit_report
    receive_callback = submit_report

    def settle(self, session_code: str, measured_exposure: float | None = None,
               report_ref: str | None = None, *, avg_lux: float | None = None,
               lit_minutes: int | None = None, **extra: Any) -> ReportOutcome:
        """Direct-argument settlement convenience (builds the callback report)."""
        payload: dict[str, Any] = {
            "session_code": session_code,
            "report_ref": report_ref or f"RPT-{uuid4().hex[:12]}",
        }
        if measured_exposure is not None:
            payload["measured_exposure"] = measured_exposure
        if avg_lux is not None:
            payload["avg_lux"] = avg_lux
        if lit_minutes is not None:
            payload["lit_minutes"] = lit_minutes
        payload.update(extra)
        return self.submit_report(payload)

    def settle_and_replan(self, report: MeasurementReport | dict[str, Any]) -> tuple[ReportOutcome, ReplanOutcome]:
        """Convenience operations entry: post the callback then redistribute freed quota."""
        outcome = self.submit_report(report)
        replan = self.replan()
        return outcome, replan

    # ---- views -------------------------------------------------------------
    def session_view(self, code: str) -> dict[str, Any]:
        runtime = self._runtime(code)
        assignment = self.assignments.get(code)
        settlement = self.session_settlement.get(code)
        return {
            **runtime.spec.to_dict(),
            "status": runtime.status,
            "tier_code": runtime.tier_code,
            "lights_off": runtime.off,
            "reserved_exposure": round(runtime.reserved, 6),
            "plan_reason": runtime.reason,
            "plan_detail": runtime.detail,
            "assignment": assignment.to_dict() if assignment else None,
            "locked_at": runtime.locked_at,
            "settled_at": runtime.settled_at,
            "measured_exposure": None if runtime.measured_exposure is None
            else round(runtime.measured_exposure, 6),
            "refund_exposure": round(runtime.refund, 6),
            "report_ref": runtime.report_ref,
            "settlement": settlement.to_dict() if settlement else None,
        }

    def view(self) -> dict[str, Any]:
        return {
            "day_code": self.day_code,
            "quota": self.quota,
            "policy": self.policy.to_dict(),
            "tiers": [t.to_dict() for t in self.tiers],
            "accounting": self.accounting(),
            "sessions": [self.session_view(code) for code in self.order],
            "assignments": {code: a.to_dict() for code, a in self.assignments.items()},
            "lock_events": self.lock_events,
            "refund_events": self.refund_events,
            "settlements": [s.to_dict() for s in self.settlements.values()],
            "replan_events": self.replan_events,
            "balanced": self.free_balance >= -_tol(self.quota),
        }

    to_dict = view

    # ---- compact functional helpers used by alias modules / tests -----------
    def summary(self) -> dict[str, Any]:
        return {
            "day_code": self.day_code,
            "accounting": self.accounting(),
            "statuses": {code: self.sessions[code].status for code in self.order},
            "tiers": {code: self.sessions[code].tier_code for code in self.order},
        }


# ---------------------------------------------------------------------------
# Convenience aliases so callers/tests can use whichever domain vocabulary the
# contract prefers; all point at the same canonical implementation.
# ---------------------------------------------------------------------------
TourSchedule = TourLightingDay
LightingDay = TourLightingDay
ExposureLedger = TourLightingDay
ExposureDay = TourLightingDay
TourPlanner = TourLightingDay
LightingScheduler = TourLightingDay

build_plan = plan_day
schedule_day = plan_day
plan_tours = plan_day
allocate_tiers = allocate
select_tiers = allocate
evaluate_gate = tier_passes_gate
filter_usable_tiers = usable_tiers
make_tier = tier_from_dict
make_session = session_from_dict
make_report = report_from_dict
