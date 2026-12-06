CREATE TABLE measured_profiles(code text PRIMARY KEY, transmittance float NOT NULL, haze float NOT NULL,rim_mm float NOT NULL,
    gap_mm float NOT NULL,source_flux float NOT NULL,lateral_visibility float NOT NULL CHECK(lateral_visibility BETWEEN 0 AND 1),
    min_lux float NOT NULL CHECK(min_lux>=0));
CREATE TABLE photometric_fits(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,fixture_code text NOT NULL REFERENCES wall_fixtures(code),
    lot_code text NOT NULL REFERENCES shade_lots(code), estimates jsonb NOT NULL,
    training_digest text NOT NULL CHECK(length(training_digest)=64), UNIQUE(fixture_code,lot_code,id));
