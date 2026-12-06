"""Catalogue independently signed property areas and their wall fixtures."""
from enum import StrEnum
from typing import Annotated
from pydantic import BaseModel,Field,StringConstraints
from core.errors import DomainError
Ref=Annotated[str,StringConstraints(strip_whitespace=True,pattern=r"^[A-Z0-9-]{3,35}$")]


class Grade(StrEnum):
    NARROW="narrow"
    WIDE="wide"


class ScopeInput(BaseModel):
    code:Ref
    label:str=Field(min_length=3,max_length=100)


class FixtureInput(BaseModel):
    code:Ref
    mount_grade:Grade
    color_k:int=Field(ge=2200,le=6600)
    gap_mm:float=Field(ge=3,le=60)
    source_flux:float=Field(ge=80,le=900)
    min_lux:float=Field(ge=10,le=500)
    min_visibility:float=Field(ge=.05,le=.95)


def scope(conn,code):
    row=conn.execute("SELECT * FROM exhibit_scopes WHERE code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(404,"Exhibit fixture scope not found")
    return row


def fixture(conn,code):
    row=conn.execute("SELECT * FROM wall_fixtures WHERE code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(404,"Physical wall fixture not found")
    return row


def register(conn,code,body):
    scope(conn,code)
    return conn.execute("INSERT INTO wall_fixtures VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (body.code,code,body.mount_grade.value,body.color_k,body.gap_mm,
                         body.source_flux,body.min_lux,body.min_visibility)).fetchone()
