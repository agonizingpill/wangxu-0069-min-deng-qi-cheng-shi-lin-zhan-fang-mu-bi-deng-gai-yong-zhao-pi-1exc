"""Expose measurable shade lots and version journal."""
from fastapi import APIRouter,Depends
from core.access import allow
from core.db import transaction
from domain.shades import FamilyInput,LotInput,family,get,issue
router=APIRouter(tags=["Shade batch shipments"])


@router.post("/shade-families",status_code=201)
def family_register(body:FamilyInput,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return conn.execute("INSERT INTO shade_families VALUES (%s,%s) RETURNING *",(body.code,body.label)).fetchone()


@router.post("/shade-families/{code}/lots",status_code=201)
def append(code:str,body:LotInput,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return issue(conn,code,body)


@router.get("/shade-families/{code}")
def journal(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return {**family(conn,code),"lots":conn.execute(
            "SELECT * FROM shade_lots WHERE family_code=%s ORDER BY version",(code,)).fetchall()}


@router.get("/shade-lots/{code}")
def stock(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return get(conn,code)
