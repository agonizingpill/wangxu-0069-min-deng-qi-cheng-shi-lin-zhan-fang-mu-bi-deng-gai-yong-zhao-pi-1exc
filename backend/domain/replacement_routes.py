"""Expose physical replacement witness and per-lot release receipt."""
from fastapi import APIRouter,Depends
from core.access import allow
from core.db import transaction
from domain.orders import OrderInput,create,order
from domain.releases import SignInput,receipt,sign
from domain.witnesses import ProofInput,capture,proof
router=APIRouter(tags=["Scope-specific shade release"])


@router.post("/fixtures/{code}/replacements",status_code=201)
def propose(code:str,body:OrderInput,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return create(conn,code,body,actor["username"])


@router.get("/replacements/{code}")
def inspect(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return order(conn,code)


@router.post("/replacements/{code}/installed",status_code=201)
def measure(code:str,body:ProofInput,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return capture(conn,code,body,actor["username"])


@router.get("/replacements/{code}/installed")
def evidence(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return proof(conn,code)


@router.post("/replacements/{code}/release",status_code=201)
def approve(code:str,body:SignInput,actor=Depends(allow("admin"))):
    with transaction() as conn:
        return sign(conn,code,body,actor["username"])


@router.get("/replacements/{code}/release")
def record(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return receipt(conn,code)
