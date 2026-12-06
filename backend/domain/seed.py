"""Seed two exhibit fixture scopes and calibrated synthetic shade cases."""
from random import Random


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
