CREATE TABLE replacement_orders(code text PRIMARY KEY, fixture_code text NOT NULL REFERENCES wall_fixtures(code),
    lot_code text NOT NULL REFERENCES shade_lots(code),fit_id bigint NOT NULL, ordered_by text NOT NULL REFERENCES users(username),
    FOREIGN KEY(fixture_code,lot_code,fit_id) REFERENCES photometric_fits(fixture_code,lot_code,id));
CREATE TABLE installed_shade_proofs(order_code text PRIMARY KEY REFERENCES replacement_orders(code),
    scope_code text NOT NULL REFERENCES exhibit_scopes(code), piece_ref text NOT NULL UNIQUE, witness_ref text NOT NULL UNIQUE,
    measured_visibility float NOT NULL CHECK(measured_visibility BETWEEN 0 AND 1),minimum_lux float NOT NULL CHECK(minimum_lux>=0),
    checked_by text NOT NULL REFERENCES users(username), measured_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE replacement_releases(order_code text PRIMARY KEY REFERENCES replacement_orders(code),
    certificate_ref text NOT NULL UNIQUE, declared_by text NOT NULL REFERENCES users(username),
    declared_at timestamptz NOT NULL DEFAULT now(), evidence jsonb NOT NULL);
