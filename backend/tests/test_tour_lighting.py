"""Rule tests for the paper-tour exposure scheduling engine (no database)."""
import math

import pytest

from domain.tour_lighting import (
    LOCKED,
    SETTLED,
    PlanningPolicy,
    TourLightingError,
    TourLightingDay,
    Tier,
    TourSession,
    allocate,
    plan_day,
    report_from_dict,
    session_from_dict,
    tier_from_dict,
    usable_tiers,
)
import domain.tours as tours_alias
import domain.exposure as exposure_alias
import domain.schedule as schedule_alias
import domain.lighting_plan as lighting_plan_alias

THRESHOLD = 0.40
POLICY = PlanningPolicy(visibility_threshold=THRESHOLD, popular_booked=20, small_booked=8)


def tier(code, cap, p10, flux=300, ordinal=None):
    if ordinal is None:
        ordinal = int(code[-1]) if code[-1].isdigit() else 0
    return Tier(code=code, label=code, flux_lm=flux, lux_cap=cap,
                 visibility_p10=p10, visibility_p50=min(1, p10 + 0.12),
                 visibility_p90=min(1, p10 + 0.24), ordinal=ordinal)


CATALOG = [
    tier("T1", 30, 0.52, 120, 1),
    tier("T2", 60, 0.61, 260, 2),
    tier("T3", 100, 0.70, 480, 3),
    tier("T4", 150, 0.76, 720, 4),
    tier("T5", 200, 0.28, 900, 5),  # P10 below the line
]


def session(code, duration=45, booked=10, start=600, **kw):
    return TourSession(code=code, duration_min=duration, booked_count=booked,
                       start_minute=start, title=code, **kw)


# ---------------------------------------------------------------- gate ----

def test_low_quantile_gate_excludes_failing_tiers():
    usable = usable_tiers(CATALOG, POLICY)
    codes = [t.code for t in usable]
    assert codes == ["T1", "T2", "T3", "T4"]  # T5 P10=0.28 < 0.40
    assert all(t.visibility_p10 >= THRESHOLD for t in usable)


def test_tier_exactly_at_threshold_passes():
    assert tier("EDGE", 40, 0.40).passes_gate(THRESHOLD)
    assert not tier("BELOW", 40, 0.399).passes_gate(THRESHOLD)


def test_no_usable_tier_forces_whole_session_off():
    bad = [tier("DARK", 120, 0.20)]
    plan = plan_day(10_000, [session("S1", duration=60)], bad, POLICY)
    assignment = plan.assignments["S1"]
    assert assignment.off and assignment.tier_code is None
    assert assignment.reason == "off_no_usable_tier"
    assert plan.off_sessions == ("S1",) and plan.reserved_total == 0


def test_reservation_is_cap_times_duration():
    t = tier("T2", 60, 0.6)
    assert t.reservation(45) == 2700
    # Budget exactly at the cheapest baseline leaves the session on T1.
    assignment = allocate([session("S1", duration=40)], CATALOG, 30 * 40, POLICY)["S1"]
    assert assignment.tier_code == "T1"
    assert assignment.reservation == 30 * 40  # cheapest usable = T1 cap 30
    # Ample budget climbs to the highest affordable usable tier.
    upgraded = allocate([session("S1", duration=40)], CATALOG, 10_000, POLICY)["S1"]
    assert upgraded.tier_code == "T4"
    assert upgraded.reservation == 150 * 40


# ------------------------------------------------------- allocation -------

def test_all_sessions_are_lit_and_within_budget_when_budget_allows():
    sessions = [session("A", 40, 5, 510), session("B", 60, 34, 555)]
    plan = plan_day(20_000, sessions, CATALOG, POLICY)
    # With ample quota both sessions stay lit on a gate-passing tier and the
    # priority policy spends quota on clarity upgrades rather than darkness.
    for code in ("A", "B"):
        assignment = plan.assignments[code]
        assert not assignment.off
        assert assignment.tier_code in {"T1", "T2", "T3", "T4"}
        assert assignment.reservation >= 30 * (40 if code == "A" else 60)
    assert plan.reserved_total <= 20_000 + 1e-6
    # At exactly the summed baseline the plan pins every session to T1.
    tight = plan_day(1200 + 1800, sessions, CATALOG, POLICY)
    assert tight.assignments["A"].tier_code == "T1"
    assert tight.assignments["B"].tier_code == "T1"


def test_popular_session_gets_clearer_tier_before_regular():
    # Baselines: A(small,40)=1200, B(popular,60)=1800, C(regular,45)=1350 -> 4350.
    # Extra 1800 exactly funds B's T1->T2 step (30->60 lux over 60 min).
    sessions = [session("A", 40, 5, 510), session("B", 60, 34, 555), session("C", 45, 14, 630)]
    plan = plan_day(6150, sessions, CATALOG, POLICY)  # 4350 + 1800
    assert plan.assignments["B"].tier_code == "T2"
    assert plan.assignments["B"].reason == "popular_upgrade"
    assert plan.assignments["A"].tier_code == "T1"
    assert plan.assignments["C"].tier_code == "T1"
    assert plan.popular_upgraded == ("B",)


def test_priority_goes_to_most_popular_under_tight_upgrade_budget():
    # Two popular sessions; only one T1->T2 step (1200) is affordable.
    sessions = [session("P1", 40, 34, 510), session("P2", 40, 22, 555)]
    plan = plan_day(1200 * 2 + 1200, sessions, CATALOG, POLICY)
    assert plan.assignments["P1"].tier_code == "T2"   # booked 34 first
    assert plan.assignments["P2"].tier_code == "T1"


def test_small_sessions_are_protected_when_baselines_exceed_quota():
    # Five long sessions whose baselines total far above a tiny quota; the
    # small sessions must receive their baseline before regular/popular ones.
    sessions = [
        session("BIG-P", 60, 40, 540),   # popular, baseline 1800
        session("SMALL-1", 60, 4, 510),  # small, baseline 1800
        session("REG", 60, 12, 600),     # regular, baseline 1800
        session("SMALL-2", 60, 6, 660),  # small, baseline 1800
    ]
    plan = plan_day(3600, sessions, CATALOG, POLICY)  # exactly two baselines
    got = {code: not a.off for code, a in plan.assignments.items()}
    assert got["SMALL-1"] and got["SMALL-2"]
    assert not got["BIG-P"] and not got["REG"]
    assert plan.assignments["BIG-P"].reason == "off_budget"
    assert plan.small_lit == ("SMALL-1", "SMALL-2") or set(plan.small_lit) == {"SMALL-1", "SMALL-2"}


def test_zero_quota_darkens_every_session_but_keeps_gate_distinction():
    plan = plan_day(0, [session("A"), session("B")], CATALOG, POLICY)
    assert all(a.off for a in plan.assignments.values())
    reasons = {a.reason for a in plan.assignments.values()}
    assert reasons == {"off_budget"}


def test_allocation_is_deterministic_and_never_over_budget():
    import random
    rng = random.Random(20261206)
    for trial in range(300):
        quota = rng.choice([0, 50, 500, 2000, 8550, 50_000])
        specs = [
            session(f"S{i}", duration=rng.choice([20, 30, 40, 45, 60]),
                    booked=rng.choice([0, 3, 5, 8, 9, 14, 20, 25, 40]),
                    start=500 + i * 25)
            for i in range(rng.randint(1, 8))
        ]
        catalog = [tier(f"T{i}", cap=c, p10=rng.choice([0.1, 0.28, 0.39, 0.4, 0.41, 0.55, 0.8]))
                   for i, c in enumerate(rng.choice([[10, 30, 60], [30, 60, 100, 150], [40]]))]
        p1 = plan_day(quota, specs, catalog, POLICY)
        p2 = plan_day(quota, specs, catalog, POLICY)
        assert p1.to_dict() == p2.to_dict()
        assert p1.reserved_total <= quota + 1e-6
        for code, assignment in p1.assignments.items():
            if not assignment.off:
                chosen = next(t for t in catalog if t.code == assignment.tier_code)
                assert chosen.passes_gate(THRESHOLD)
                assert math.isclose(assignment.reservation, chosen.lux_cap * specs[
                    [s.code for s in specs].index(code)].duration_min, rel_tol=1e-9)


# ------------------------------------------------------- lifecycle ---------

def _demo_day(quota=8550):
    sessions = [
        dict(code="TOUR-01", start_at="08:30", duration_min=40, booked_count=5),
        dict(code="TOUR-02", start_at="09:15", duration_min=60, booked_count=34),
        dict(code="TOUR-03", start_at="10:30", duration_min=45, booked_count=14),
        dict(code="TOUR-04", start_at="11:30", duration_min=40, booked_count=22),
        dict(code="TOUR-05", start_at="14:00", duration_min=50, booked_count=6),
    ]
    return TourLightingDay(quota=quota, sessions=sessions, tiers=CATALOG, policy=POLICY,
                           day_code="PAPER-DAY-01", now=lambda: "2026-12-06T09:00:00+00:00")


def test_seed_narrative_initial_plan():
    day = _demo_day()
    assert day.session_view("TOUR-01")["tier_code"] == "T1"
    assert day.session_view("TOUR-02")["tier_code"] == "T1"      # quota too tight for its step
    assert day.session_view("TOUR-04")["tier_code"] == "T2"      # popular 22 gets the affordable step
    assert day.accounting()["held_reserved"] == 8250
    assert day.accounting()["free_balance"] == 300


def test_lock_freezes_tier_and_blocks_relock_and_report_before_lock():
    day = _demo_day()
    locked = day.lock("TOUR-01")
    assert locked["lock"]["tier_code"] == "T1"
    assert day.sessions["TOUR-01"].status == LOCKED
    with pytest.raises(TourLightingError) as exc:
        day.lock("TOUR-01")
    assert exc.value.status == 409 and exc.value.code == "session_not_planned"
    with pytest.raises(TourLightingError) as exc2:
        day.submit_report({"report_ref": "R", "session_code": "TOUR-03", "measured_exposure": 10})
    assert exc2.value.code == "session_not_locked"


def test_lock_off_is_valid_for_whole_dark_session():
    day = TourLightingDay(quota=0, sessions=[session("DARK-1", 30, 10)], tiers=CATALOG, policy=POLICY)
    event = day.lock("DARK-1")["lock"]
    assert event["lights_off"] is True and event["tier_code"] is None
    outcome = day.submit_report({"report_ref": "R-DARK", "session_code": "DARK-1",
                                 "measured_exposure": 0})
    assert outcome.settlement.refund_exposure == 0


def test_settlement_refunds_surplus_and_retry_is_idempotent():
    day = _demo_day()
    day.lock("TOUR-01")  # T1 cap 30 * 40 = 1200 reserved
    first = day.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01",
                               "avg_lux": 18, "lit_minutes": 40})  # 720 measured
    assert first.duplicate is False
    assert first.settlement.reserved_exposure == 1200
    assert first.settlement.measured_exposure == 720
    assert first.settlement.refund_exposure == 480
    assert len(day.refund_events) == 1 and day.refunded_exposure == 480
    assert day.sessions["TOUR-01"].status == SETTLED

    # Retried callback (same ref, even with a different payload) replays once.
    retry = day.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01",
                               "measured_exposure": 9999})
    assert retry.duplicate is True
    assert retry.settlement.refund_exposure == 480
    assert len(day.refund_events) == 1
    assert day.refunded_exposure == 480


def test_distinct_late_report_for_settled_session_does_not_refund_again():
    day = _demo_day()
    day.lock("TOUR-01")
    day.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01", "measured_exposure": 720})
    late = day.submit_report({"report_ref": "RPT-LATE-2", "session_code": "TOUR-01",
                              "measured_exposure": 700})
    assert late.already_settled is True and late.duplicate is False
    assert len(day.refund_events) == 1
    assert day.refunded_exposure == 480


def test_late_record_is_attributed_to_original_session_after_replan():
    day = _demo_day()
    day.lock("TOUR-01")
    day.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01", "measured_exposure": 720})
    day.replan()  # rearranges TOUR-02..05
    # A late callback for the ORIGINAL session code still settles TOUR-01 only.
    # (TOUR-01 is already settled via RPT-01; simulate a genuinely late first
    #  report on a session whose report arrives after a replan cycle.)
    day2 = _demo_day()
    day2.lock("TOUR-02")  # locked at the initial T1 reservation 1800
    day2.lock("TOUR-01")
    day2.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01", "measured_exposure": 720})
    day2.replan()
    # TOUR-02 remains locked on its frozen T1 despite the replan reallocating others.
    assert day2.session_view("TOUR-02")["tier_code"] == "T1"
    assert day2.session_view("TOUR-02")["status"] == LOCKED
    late = day2.submit_report({"report_ref": "RPT-02-LATE", "session_code": "TOUR-02",
                               "measured_exposure": 1500})
    assert late.settlement.session_code == "TOUR-02"
    assert late.settlement.refund_exposure == 300  # 1800 - 1500
    assert {e["session_code"] for e in day2.refund_events} == {"TOUR-01", "TOUR-02"}


def test_replan_uses_freed_quota_to_upgrade_hot_unstarted_session():
    day = _demo_day()
    initial_tour02 = day.session_view("TOUR-02")["tier_code"]
    assert initial_tour02 == "T1"
    day.lock("TOUR-01")
    day.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01", "measured_exposure": 720})
    outcome = day.replan()
    changes = {c["session_code"]: c for c in outcome.changes}
    # The refund + initial slack lets the hottest session climb T1 -> T2.
    assert changes["TOUR-02"]["from_tier"] == "T1"
    assert changes["TOUR-02"]["to_tier"] == "T2"
    assert day.session_view("TOUR-02")["tier_code"] == "T2"
    # The not-yet-locked TOUR-04 is recomputed too (priority reshuffle).
    assert day.session_view("TOUR-04")["tier_code"] in {"T1", "T2"}
    # Accounting identity: quota == held + consumed + free.
    acc = day.accounting()
    assert math.isclose(acc["quota"], acc["held_reserved"] + acc["consumed_exposure"]
                        + acc["free_balance"], rel_tol=1e-9, abs_tol=1e-6)
    assert day.view()["balanced"] is True


def test_replan_never_touches_locked_or_settled_sessions():
    day = _demo_day()
    day.lock("TOUR-02")  # freezes initial T1 / 1800
    day.lock("TOUR-01")
    day.submit_report({"report_ref": "RPT-01", "session_code": "TOUR-01", "measured_exposure": 720})
    day.replan()
    tour02 = day.session_view("TOUR-02")
    assert tour02["status"] == LOCKED and tour02["tier_code"] == "T1"
    assert tour02["reserved_exposure"] == 1800
    tour01 = day.session_view("TOUR-01")
    assert tour01["status"] == SETTLED and tour01["measured_exposure"] == 720


def test_overrun_records_negative_surplus_as_zero_refund():
    day = _demo_day()
    day.lock("TOUR-01")
    out = day.submit_report({"report_ref": "RPT-OVER", "session_code": "TOUR-01",
                             "measured_exposure": 1500})  # above reserved 1200
    assert out.settlement.refund_exposure == 0
    assert out.settlement.overrun_exposure == 300


# ------------------------------------------------------- normalization ----

def test_dict_aliases_and_chinese_keys_normalize():
    t = tier_from_dict({"档号": "X1", "档位名称": "试档", "光通量": "420",
                        "展面照度上限": 80, "visibility": {"p10": 0.55, "p50": 0.6, "p90": 0.7}})
    assert t.code == "X1" and t.flux_lm == 420 and t.lux_cap == 80 and t.visibility_p10 == 0.55
    s = session_from_dict({"场次号": "S9", "开场时间": "09:05", "时长分钟": "35", "预约人数": "12"})
    assert s.code == "S9" and s.start_minute == 9 * 60 + 5 and s.duration_min == 35
    r = report_from_dict({"回传编号": "CB-1", "原场": "S9", "平均照度": 20, "时长": 35}, s)
    assert r.report_ref == "CB-1" and r.session_code == "S9"
    assert r.measured_exposure == 700


def test_report_requires_measurement():
    with pytest.raises(TourLightingError) as exc:
        report_from_dict({"report_ref": "R", "session_code": "S"})
    assert exc.value.status == 422


# ------------------------------------------------------- alias modules -----

def test_alias_modules_expose_same_engine():
    for module in (tours_alias, exposure_alias, schedule_alias, lighting_plan_alias):
        assert module.TourLightingDay is TourLightingDay
        assert module.allocate is allocate
        assert module.PlanningPolicy is PlanningPolicy
    assert tours_alias.plan_day is plan_day
    assert exposure_alias.ExposureLedger is TourLightingDay
    assert schedule_alias.TourSchedule is TourLightingDay
    assert lighting_plan_alias.allocate_tiers is allocate
