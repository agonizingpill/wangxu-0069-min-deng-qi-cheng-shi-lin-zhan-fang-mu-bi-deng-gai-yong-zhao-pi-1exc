"""Expose reference records and version-pinned photometric bands."""
from fastapi import APIRouter,Depends
from core.access import allow
from core.db import transaction
from domain.fits import FitInput,lookup,queue
from domain.photometry import ReferenceInput,add
router=APIRouter(tags=["Boosted illumination quantiles"])


@router.post("/light-references",status_code=201)
def establish(body:ReferenceInput,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return add(conn,body)


@router.post("/fixtures/{code}/fits",status_code=202)
def estimate(code:str,body:FitInput,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return {"job":queue(conn,code,body)}


@router.get("/fixtures/{code}/fits/{ref}")
def bands(code:str,ref:int,_actor=Depends(allow())):
    with transaction() as conn:
        return lookup(conn,code,ref)
