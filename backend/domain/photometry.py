"""Record calibrated illumination and lateral readability reference pairs."""
from hashlib import sha256
import json
from pydantic import BaseModel,Field
from core.errors import DomainError
from domain.fixtures import Ref
FEATURES=("transmittance","haze","rim_mm","gap_mm","source_flux")
TARGETS=("lateral_visibility","min_lux")


class ReferenceInput(BaseModel):
    code:Ref
    transmittance:float=Field(ge=0,le=1)
    haze:float=Field(ge=0,le=1)
    rim_mm:float=Field(ge=1,le=20)
    gap_mm:float=Field(ge=3,le=60)
    source_flux:float=Field(ge=80,le=900)
    lateral_visibility:float=Field(ge=0,le=1)
    min_lux:float=Field(ge=0,le=900)


def add(conn,body):
    return conn.execute("INSERT INTO measured_profiles VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (body.code,*(getattr(body,key) for key in FEATURES+TARGETS))).fetchone()


def history(conn):
    rows=conn.execute("SELECT * FROM measured_profiles ORDER BY code").fetchall()
    if len(rows)<40:
        raise DomainError(409,"Forty independently measured shade profiles are required")
    return rows,sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
