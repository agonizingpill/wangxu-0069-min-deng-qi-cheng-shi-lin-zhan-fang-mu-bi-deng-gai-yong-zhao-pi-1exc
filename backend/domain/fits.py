"""Persist model intervals for one exact lamp and current material lot."""
from pydantic import BaseModel
from psycopg.types.json import Jsonb
from core.errors import DomainError
from core.jobs import enqueue
from domain.fixtures import Ref,fixture
from domain.photometry import history
from domain.quantile_fit import fit
from domain.shades import compatible,current


class FitInput(BaseModel):
    lot_code:Ref


def lookup(conn,code,ref):
    row=conn.execute("SELECT * FROM photometric_fits WHERE fixture_code=%s AND id=%s",(code,ref)).fetchone()
    if not row:
        raise DomainError(404,"Photometric estimate not found for this fixture")
    return row


def materials(conn,code,lot):
    physical=fixture(conn,code)
    shade=current(conn,lot)
    compatible(physical,shade)
    return physical,shade


def queue(conn,code,body):
    materials(conn,code,body.lot_code)
    return enqueue(conn,"fit_shade",{"code":code,"lot":body.lot_code})


def calculate(conn,code,lot):
    physical,shade=materials(conn,code,lot)
    rows,digest=history(conn)
    estimates=fit({**physical,**shade},rows)
    return conn.execute("INSERT INTO photometric_fits(fixture_code,lot_code,estimates,training_digest) VALUES (%s,%s,%s,%s) RETURNING *",
                        (code,lot,Jsonb(estimates),digest)).fetchone()
