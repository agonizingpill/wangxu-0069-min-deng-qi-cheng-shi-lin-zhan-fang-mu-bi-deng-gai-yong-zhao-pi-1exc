"""HTTP surface for paper-exhibit tour lighting and the shared exposure ledger.

Canonical resources:

* ``POST/GET /tour-days`` and ``GET /tour-days/{code}``
* ``POST /tour-days/{code}/sessions/{session}/lock``
* ``POST /tour-days/{code}/sessions/{session}/measurement`` (plus report /
  settle / callback aliases)
* ``POST /tour-days/{code}/replan`` (plus reschedule / reallocate aliases)

Bodies are accepted as loose JSON objects and normalized by the domain layer so
the same workflow survives field-name and callback-vocabulary variation.
"""
from fastapi import APIRouter, Body, Depends, Request

from core.access import allow
from core.db import transaction
from domain import tour_ledger as ledger

router = APIRouter(tags=["Paper tour exposure budget"])

_MUTATE = Depends(allow("operator", "admin"))
_READ = Depends(allow())


def _idem(request: Request) -> str | None:
    return request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")


# ---- day catalogue / plan -------------------------------------------------

@router.post("/tour-days", status_code=201)
@router.post("/tours", status_code=201)
def create_day(body: dict = Body(...), _actor=_MUTATE):
    with transaction() as conn:
        return ledger.create_day(conn, body)


@router.get("/tour-days")
@router.get("/tours")
def list_days(_actor=_READ):
    with transaction() as conn:
        return {"days": ledger.list_days(conn)}


@router.get("/tour-days/{code}")
@router.get("/tours/{code}")
def read_day(code: str, _actor=_READ):
    with transaction() as conn:
        return ledger.day_view(conn, code)


@router.get("/tour-days/{code}/plan")
def read_plan(code: str, _actor=_READ):
    with transaction() as conn:
        view = ledger.day_view(conn, code)
        return {"day_code": code, "policy": view["policy"], "accounting": view["accounting"],
                "assignments": {s["code"]: {k: s[k] for k in
                                            ("tier_code", "lights_off", "reserved_exposure",
                                             "plan_reason", "plan_detail")}
                                for s in view["sessions"]}}


@router.get("/tour-days/{code}/ledger")
def read_ledger(code: str, _actor=_READ):
    with transaction() as conn:
        ledger.day_row(conn, code)
        return {"day_code": code, "ledger": ledger._accounting(conn, code)}


@router.post("/tour-days/{code}/tiers", status_code=201)
def add_tier(code: str, body: dict = Body(...), _actor=_MUTATE):
    with transaction() as conn:
        return ledger.add_tier(conn, code, body)


@router.post("/tour-days/{code}/sessions", status_code=201)
def add_session(code: str, body: dict = Body(...), _actor=_MUTATE):
    with transaction() as conn:
        return ledger.add_session(conn, code, body)


@router.get("/tour-days/{code}/sessions/{session_code}")
def read_session(code: str, session_code: str, _actor=_READ):
    with transaction() as conn:
        return ledger.get_session(conn, code, session_code)


# ---- opening lock ---------------------------------------------------------

@router.post("/tour-days/{code}/sessions/{session_code}/lock")
@router.post("/tour-days/{code}/sessions/{session_code}/lock-tier")
@router.post("/tour-days/{code}/sessions/{session_code}/start")
@router.post("/tour-days/{code}/sessions/{session_code}/open")
def lock_session(code: str, session_code: str, _actor=_MUTATE):
    with transaction() as conn:
        return ledger.lock_session(conn, code, session_code)


# ---- measurement callbacks (idempotent refund) ----------------------------

@router.post("/tour-days/{code}/sessions/{session_code}/measurement")
@router.post("/tour-days/{code}/sessions/{session_code}/measurements")
@router.post("/tour-days/{code}/sessions/{session_code}/measurement-report")
@router.post("/tour-days/{code}/sessions/{session_code}/report")
@router.post("/tour-days/{code}/sessions/{session_code}/reports")
@router.post("/tour-days/{code}/sessions/{session_code}/settle")
@router.post("/tour-days/{code}/sessions/{session_code}/settlements")
@router.post("/tour-days/{code}/sessions/{session_code}/exposure")
@router.post("/tour-days/{code}/sessions/{session_code}/callback")
def post_measurement(code: str, session_code: str, request: Request,
                     body: dict | None = Body(default=None), _actor=_MUTATE):
    with transaction() as conn:
        return ledger.submit_report(conn, code, session_code, body or {}, _idem(request))


# ---- replan unstarted sessions with freed quota ---------------------------

@router.post("/tour-days/{code}/replan")
@router.post("/tour-days/{code}/reschedule")
@router.post("/tour-days/{code}/reallocate")
@router.post("/tour-days/{code}/replanning")
def replan(code: str, _actor=_MUTATE):
    with transaction() as conn:
        return ledger.replan_day(conn, code)
