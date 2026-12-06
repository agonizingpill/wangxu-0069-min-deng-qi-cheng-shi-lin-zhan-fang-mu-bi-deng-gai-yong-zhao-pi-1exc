"""Require installed proof in the fixture's designated exhibit area."""
from pydantic import BaseModel,Field
from core.errors import DomainError
from domain.fixtures import Ref
from domain.orders import working


class ProofInput(BaseModel):
    fixture_code:Ref
    scope_code:Ref
    lot_code:Ref
    piece_ref:Ref
    witness_ref:Ref
    measured_visibility:float=Field(ge=0,le=1)
    minimum_lux:float=Field(ge=0,le=900)


def proof(conn,code):
    row=conn.execute("SELECT * FROM installed_shade_proofs WHERE order_code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(409,"Actual installed shade witness is required")
    return row


def capture(conn,code,body,actor):
    ticket,physical,lot=working(conn,code)
    if (body.fixture_code,body.scope_code)!=(physical["code"],physical["scope_code"]):
        raise DomainError(409,"The tested fixture is outside this signed property scope")
    if body.lot_code!=lot["code"]:
        raise DomainError(409,"Installed shade belongs to a different production lot")
    if body.minimum_lux<physical["min_lux"] or body.measured_visibility<physical["min_visibility"]:
        raise DomainError(409,"Actual installation fails minimum lux or lateral visibility")
    return conn.execute("INSERT INTO installed_shade_proofs(order_code,scope_code,piece_ref,witness_ref,measured_visibility,minimum_lux,checked_by) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (ticket["code"],body.scope_code,body.piece_ref,body.witness_ref,
                         body.measured_visibility,body.minimum_lux,actor)).fetchone()
