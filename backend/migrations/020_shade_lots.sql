CREATE TABLE shade_families(code text PRIMARY KEY,label text NOT NULL);
CREATE TABLE shade_lots(code text PRIMARY KEY,family_code text NOT NULL REFERENCES shade_families(code),version int NOT NULL CHECK(version>0),
    mount_grade text NOT NULL CHECK(mount_grade IN ('narrow','wide')), color_k int NOT NULL CHECK(color_k BETWEEN 2200 AND 6600),
    transmittance float NOT NULL CHECK(transmittance BETWEEN 0 AND 1), haze float NOT NULL CHECK(haze BETWEEN 0 AND 1),
    rim_mm float NOT NULL CHECK(rim_mm>0), UNIQUE(family_code,version));
