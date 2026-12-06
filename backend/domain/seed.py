"""Seed two exhibit fixture scopes and calibrated synthetic shade cases."""
from random import Random

from psycopg.types.json import Jsonb

from domain.tour_lighting import PlanningPolicy, Tier, TourSession, allocate


def seed(conn):
    conn.execute("INSERT INTO exhibit_scopes VALUES ('HALL-A','珠河展室甲户签域'),('HALL-B','珠河展室乙户签域') ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO wall_fixtures VALUES ('LIGHT-A','HALL-A','narrow',3000,18,430,40,.40),"
                 "('LIGHT-B','HALL-B','narrow',3000,18,430,40,.40) ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO shade_families VALUES ('LOT-WOOD','仿木罩板试装'),('LOT-COOL','冷光另批'),"
                 "('LOT-DARK','深色装饰罩料') ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO shade_lots VALUES ('SHADE-WOOD-1','LOT-WOOD',1,'narrow',3000,.74,.30,4),"
                 "('SHADE-COOL-1','LOT-COOL',1,'narrow',4500,.74,.30,4),"
                 "('SHADE-DARK-1','LOT-DARK',1,'narrow',3000,.16,.89,10) ON CONFLICT DO NOTHING")
    rng=Random(6923)
    rows=[]
    for i in range(128):
        tr,haze,rim,gap,flux=rng.uniform(.15,.92),rng.uniform(.10,.92),rng.uniform(2,13),rng.uniform(12,25),rng.uniform(320,530)
        visibility=float(min(.99,max(.015,.42+.65*tr-.56*haze-.014*rim+.006*gap+rng.uniform(-.04,.04))))
        lux=float(max(1,flux*.35*tr*(1-.45*haze)-1.4*rim+rng.uniform(-6,6)))
        rows.append((f"LUX-{i:03}",tr,haze,rim,gap,flux,visibility,lux))
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO measured_profiles VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",rows)
    seed_tour_demo(conn)


def seed_tour_demo(conn):
    """Paper-exhibit talk day: five sessions, five gear tiers (one P10-failing).

    The shared quota (8550 lux*minute) is deliberately between the all-baseline
    total (7050) and the top popular session's next-tier step, so the opening
    plan already shows a popularity upgrade; settling the early small session
    refunds 480 and a replan moves the hottest session onto the clearer tier.
    """
    conn.execute(
        "INSERT INTO tour_days(code,label,exposure_quota,visibility_threshold,popular_booked,small_booked,"
        "fair_upgrades) VALUES ('PAPER-DAY-01','纸本展品·河湾拾页讲解日',8550,0.40,20,8,true) "
        "ON CONFLICT (code) DO NOTHING")
    tiers = [
        Tier("PAPER-T1", "一档·保纸微光", 120, 30, 0.52, 0.66, 0.78, "SHADE-PAPER-MILD", 1),
        Tier("PAPER-T2", "二档·纹样基础", 260, 60, 0.61, 0.74, 0.85, "SHADE-PAPER-MILD", 2),
        Tier("PAPER-T3", "三档·纹样清晰", 480, 100, 0.70, 0.82, 0.92, "SHADE-PAPER-CLEAR", 3),
        Tier("PAPER-T4", "四档·高清照纹", 720, 150, 0.76, 0.88, 0.97, "SHADE-PAPER-CLEAR", 4),
        # Heavy dark shade: its low quantile (P10=0.28) is below the 0.40 line,
        # so this tier is excluded from every session's menu.
        Tier("PAPER-T5", "五档·深罩强照（低分位不过线）", 900, 200, 0.28, 0.45, 0.62,
             "SHADE-DARK-1", 5),
    ]
    for tier in tiers:
        conn.execute(
            "INSERT INTO tour_tiers(day_code,code,label,shade_ref,ordinal,flux_lm,lux_cap,"
            "visibility_p10,visibility_p50,visibility_p90) VALUES "
            "('PAPER-DAY-01',%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (day_code,code) DO NOTHING",
            (tier.code, tier.label, tier.shade_ref, tier.ordinal, tier.flux_lm, tier.lux_cap,
             tier.visibility_p10, tier.visibility_p50, tier.visibility_p90))
    sessions = [
        TourSession("TOUR-01", 40, 5, 510, "08:30 晨场纸本小团（小场）"),
        TourSession("TOUR-02", 60, 34, 555, "09:15《河湾拾页》热门精讲"),
        TourSession("TOUR-03", 45, 14, 630, "10:30 常规纸本导览"),
        TourSession("TOUR-04", 40, 22, 690, "11:30 午间热门场"),
        TourSession("TOUR-05", 50, 6, 840, "14:00 闭馆前小场（小场）"),
    ]
    policy = PlanningPolicy(visibility_threshold=0.40, popular_booked=20, small_booked=8)
    assignments = allocate(sessions, tiers, 8550, policy)
    for spec in sessions:
        assignment = assignments[spec.code]
        conn.execute(
            "INSERT INTO tour_sessions(day_code,code,title,start_minute,duration_min,booked_count,"
            "status,tier_code,lights_off,reserved_exposure,plan_reason,plan_detail) VALUES "
            "('PAPER-DAY-01',%s,%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s) "
            "ON CONFLICT (day_code,code) DO NOTHING",
            (spec.code, spec.title, spec.start_minute, spec.duration_min, spec.booked_count,
             assignment.tier_code, assignment.off, assignment.reservation, assignment.reason,
             Jsonb({"menu": list(assignment.menu), "tier_index": assignment.tier_index,
                    "seed": True})))
    conn.execute(
        "INSERT INTO tour_replan_events(day_code,kind,available_exposure,changes,reserved_total) "
        "VALUES ('PAPER-DAY-01','initial',8550,'[]'::jsonb,%s) "
        "ON CONFLICT DO NOTHING",
        (sum(a.reservation for a in assignments.values()),))
