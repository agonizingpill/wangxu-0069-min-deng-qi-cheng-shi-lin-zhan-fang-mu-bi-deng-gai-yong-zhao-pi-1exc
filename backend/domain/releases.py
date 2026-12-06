"""Independently confirm the same batch at the same physical fixture."""
from pydantic import BaseModel
from psycopg.types.json import Jsonb
from core.errors import DomainError
from domain.fixtures import Ref
from domain.orders import working
from domain.witnesses import proof


class SignInput(BaseModel):
    certificate_ref:Ref
    witnessed_ref:Ref


def receipt(conn,code):
    row=conn.execute("SELECT * FROM replacement_releases WHERE order_code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(404,"Shade replacement has no release receipt")
    return row


def sign(conn,code,body,actor):
    _,physical,lot=working(conn,code)
    witnessed=proof(conn,code)
    if witnessed["witness_ref"]!=body.witnessed_ref or witnessed["checked_by"]==actor:
        raise DomainError(409,"Supervisor must confirm the actual on-site witness reference independently")
    snapshot={"fixture":physical["code"],"scope":physical["scope_code"],"lot":lot["code"],"version":lot["version"],
              **{key:witnessed[key] for key in ("piece_ref","witness_ref","measured_visibility","minimum_lux")}}
    return conn.execute("INSERT INTO replacement_releases(order_code,certificate_ref,declared_by,evidence) "
                        "VALUES (%s,%s,%s,%s) RETURNING *",(code,body.certificate_ref,actor,Jsonb(snapshot))).fetchone()
