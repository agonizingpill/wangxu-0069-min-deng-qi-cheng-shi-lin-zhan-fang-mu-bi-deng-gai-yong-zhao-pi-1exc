CREATE TABLE exhibit_scopes(code text PRIMARY KEY, label text NOT NULL);
CREATE TABLE wall_fixtures(code text PRIMARY KEY, scope_code text NOT NULL REFERENCES exhibit_scopes(code),
    mount_grade text NOT NULL CHECK(mount_grade IN ('narrow','wide')), color_k int NOT NULL CHECK(color_k BETWEEN 2200 AND 6600),
    gap_mm float NOT NULL, source_flux float NOT NULL, min_lux float NOT NULL, min_visibility float NOT NULL CHECK(min_visibility BETWEEN 0 AND 1));
