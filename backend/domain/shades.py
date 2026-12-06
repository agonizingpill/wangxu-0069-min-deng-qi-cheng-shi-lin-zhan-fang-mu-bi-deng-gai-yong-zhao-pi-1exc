"""Track current shade receipts by family with measured color and grade."""
from pydantic import BaseModel,Field
from core.errors import DomainError
from domain.fixtures import Grade,Ref


class FamilyInput(BaseModel):
    code:Ref
    label:str=Field(min_length=3,max_length=100)


class LotInput(BaseModel):
    code:Ref
    previous_version:int=Field(ge=0)
    mount_grade:Grade
    color_k:int=Field(ge=2200,le=6600)
    transmittance:float=Field(ge=0,le=1)
    haze:float=Field(ge=0,le=1)
    rim_mm:float=Field(ge=1,le=20)


def family(conn,code,*,lock=False):
    sql="SELECT * FROM shade_families WHERE code=%s"
    row=conn.execute(sql+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if not row:
        raise DomainError(404,"Shade batch family not found")
    return row


def version(conn,code):
    return conn.execute("SELECT coalesce(max(version),0) AS version FROM shade_lots WHERE family_code=%s",(code,)).fetchone()["version"]


def get(conn,code):
    row=conn.execute("SELECT * FROM shade_lots WHERE code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(404,"Shade batch lot not found")
    return row


def current(conn,code):
    row=get(conn,code)
    family(conn,row["family_code"],lock=True)
    if row["version"]!=version(conn,row["family_code"]):
        raise DomainError(409,"This physical shade lot has been superseded")
    return row


def compatible(physical,shade):
    if physical["color_k"]!=shade["color_k"]:
        raise DomainError(409,"Shade and fixture require the same color temperature")
    if physical["mount_grade"]!=shade["mount_grade"]:
        raise DomainError(409,"Shade mount grade differs from fixture")


def issue(conn,code,body):
    family(conn,code,lock=True)
    if body.previous_version!=version(conn,code):
        raise DomainError(409,"Shade batch revision conflict")
    return conn.execute("INSERT INTO shade_lots VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (body.code,code,body.previous_version+1,body.mount_grade.value,body.color_k,
                         body.transmittance,body.haze,body.rim_mm)).fetchone()
