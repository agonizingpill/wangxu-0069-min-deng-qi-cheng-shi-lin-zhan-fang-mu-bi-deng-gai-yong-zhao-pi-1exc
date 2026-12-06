"""Reserve one replacement from a viable evidence-bearing batch."""
from pydantic import BaseModel,Field
from core.errors import DomainError
from domain.fits import lookup,materials
from domain.fixtures import Ref


class OrderInput(BaseModel):
    code:Ref
    fit_id:int=Field(gt=0)


def order(conn,code):
    row=conn.execute("SELECT * FROM replacement_orders WHERE code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(404,"Shade replacement order not found")
    return row


def working(conn,code):
    ticket=order(conn,code)
    physical,lot=materials(conn,ticket["fixture_code"],ticket["lot_code"])
    if conn.execute("SELECT 1 FROM replacement_releases WHERE order_code=%s",(code,)).fetchone():
        raise DomainError(409,"Replacement order has already been signed")
    return ticket,physical,lot


def create(conn,code,body,actor):
    estimate=lookup(conn,code,body.fit_id)
    physical,lot=materials(conn,code,estimate["lot_code"])
    quantiles=estimate["estimates"]
    if quantiles["min_lux"]["p10"]<physical["min_lux"] or quantiles["lateral_visibility"]["p10"]<physical["min_visibility"]:
        raise DomainError(409,"Lower light and readability estimates do not meet the fixture threshold")
    return conn.execute("INSERT INTO replacement_orders VALUES (%s,%s,%s,%s,%s) RETURNING *",
                        (body.code,code,lot["code"],body.fit_id,actor)).fetchone()
