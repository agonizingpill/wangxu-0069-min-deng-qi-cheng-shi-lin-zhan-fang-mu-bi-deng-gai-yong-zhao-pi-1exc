-- Paper-exhibit guided sessions: shade-gated lighting tiers and one shared
-- daily exposure quota (lux*minute).  Reservations are lux_cap * duration;
-- locking freezes the tier at opening; measured callbacks settle refunds with
-- per-callback idempotency; replans only touch sessions still 'planned'.

CREATE TABLE tour_days (
    code text PRIMARY KEY,
    label text NOT NULL,
    exposure_quota float NOT NULL CHECK (exposure_quota >= 0),
    visibility_threshold float NOT NULL DEFAULT 0.40 CHECK (visibility_threshold BETWEEN 0 AND 1),
    popular_booked int NOT NULL DEFAULT 20 CHECK (popular_booked >= 0),
    small_booked int NOT NULL DEFAULT 8 CHECK (small_booked >= 0),
    fair_upgrades boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tour_tiers (
    day_code text NOT NULL REFERENCES tour_days(code) ON DELETE CASCADE,
    code text NOT NULL,
    label text NOT NULL,
    shade_ref text,
    ordinal int NOT NULL DEFAULT 0 CHECK (ordinal >= 0),
    flux_lm float NOT NULL CHECK (flux_lm > 0),
    lux_cap float NOT NULL CHECK (lux_cap > 0),
    visibility_p10 float NOT NULL CHECK (visibility_p10 BETWEEN 0 AND 1),
    visibility_p50 float CHECK (visibility_p50 IS NULL OR visibility_p50 BETWEEN 0 AND 1),
    visibility_p90 float CHECK (visibility_p90 IS NULL OR visibility_p90 BETWEEN 0 AND 1),
    PRIMARY KEY (day_code, code)
);

CREATE TABLE tour_sessions (
    day_code text NOT NULL REFERENCES tour_days(code) ON DELETE CASCADE,
    code text NOT NULL,
    title text NOT NULL,
    start_minute int NOT NULL CHECK (start_minute BETWEEN 0 AND 1439),
    duration_min int NOT NULL CHECK (duration_min > 0 AND duration_min <= 600),
    booked_count int NOT NULL DEFAULT 0 CHECK (booked_count >= 0),
    capacity int CHECK (capacity IS NULL OR capacity >= 0),
    priority int,
    popular_override boolean,
    small_override boolean,
    status text NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'locked', 'settled')),
    tier_code text,
    lights_off boolean NOT NULL DEFAULT false,
    reserved_exposure float NOT NULL DEFAULT 0 CHECK (reserved_exposure >= 0),
    plan_reason text NOT NULL DEFAULT 'baseline',
    plan_detail jsonb NOT NULL DEFAULT '{}'::jsonb,
    locked_at timestamptz,
    settled_at timestamptz,
    measured_exposure float CHECK (measured_exposure IS NULL OR measured_exposure >= 0),
    refund_exposure float NOT NULL DEFAULT 0 CHECK (refund_exposure >= 0),
    report_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day_code, code),
    FOREIGN KEY (day_code, tier_code) REFERENCES tour_tiers(day_code, code),
    CHECK (lights_off = (tier_code IS NULL)),
    CHECK (status <> 'locked' OR locked_at IS NOT NULL),
    CHECK (status <> 'settled' OR (settled_at IS NOT NULL AND report_ref IS NOT NULL))
);
CREATE INDEX tour_sessions_day_status ON tour_sessions(day_code, status);

-- Every delivered measurement callback; (day, report_ref) is the retry guard.
CREATE TABLE tour_measurement_reports (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    day_code text NOT NULL REFERENCES tour_days(code) ON DELETE CASCADE,
    session_code text NOT NULL,
    report_ref text NOT NULL,
    measured_exposure float NOT NULL CHECK (measured_exposure >= 0),
    avg_lux float CHECK (avg_lux IS NULL OR avg_lux >= 0),
    lit_minutes int CHECK (lit_minutes IS NULL OR lit_minutes > 0),
    arrived_at timestamptz,
    received_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (day_code, report_ref),
    FOREIGN KEY (day_code, session_code) REFERENCES tour_sessions(day_code, code)
);

-- One refund ledger row per settled callback; the unique key makes a retried
-- callback unable to refund the same surplus twice.
CREATE TABLE tour_refund_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    day_code text NOT NULL,
    session_code text NOT NULL,
    report_ref text NOT NULL,
    tier_code text,
    reserved_exposure float NOT NULL CHECK (reserved_exposure >= 0),
    measured_exposure float NOT NULL CHECK (measured_exposure >= 0),
    refund_exposure float NOT NULL CHECK (refund_exposure >= 0),
    overrun_exposure float NOT NULL DEFAULT 0 CHECK (overrun_exposure >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (day_code, report_ref),
    FOREIGN KEY (day_code, session_code) REFERENCES tour_sessions(day_code, code)
);

CREATE TABLE tour_replan_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    day_code text NOT NULL REFERENCES tour_days(code) ON DELETE CASCADE,
    kind text NOT NULL DEFAULT 'replan'
        CHECK (kind IN ('initial', 'replan', 'replan_after_refund', 'replan_after_session')),
    available_exposure float NOT NULL CHECK (available_exposure >= 0),
    changes jsonb NOT NULL DEFAULT '[]'::jsonb,
    reserved_total float NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tour_replan_events_day ON tour_replan_events(day_code, id);
