"""Expose scoped fixture minimums and install geometry."""
from fastapi import APIRouter,Depends
from core.access import allow
from core.db import transaction
from domain.fixtures import FixtureInput,ScopeInput,fixture,register,scope
router=APIRouter(tags=["Wall fixtures"])


@router.post("/scopes",status_code=201)
def zone(body:ScopeInput,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return conn.execute("INSERT INTO exhibit_scopes VALUES (%s,%s) RETURNING *",(body.code,body.label)).fetchone()


@router.get("/scopes/{code}")
def station(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return {**scope(conn,code),"fixtures":conn.execute(
            "SELECT * FROM wall_fixtures WHERE scope_code=%s ORDER BY code",(code,)).fetchall()}


@router.post("/scopes/{code}/fixtures",status_code=201)
def add(code:str,body:FixtureInput,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return register(conn,code,body)


@router.get("/fixtures/{code}")
def read(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return fixture(conn,code)
