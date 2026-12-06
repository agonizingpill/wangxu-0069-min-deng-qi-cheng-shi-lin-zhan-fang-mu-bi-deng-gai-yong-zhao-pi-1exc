"""Execute interval fitting without changing fixture state."""
from core.errors import DomainError
from domain.fits import calculate


def run(conn,kind,payload):
    if kind=="fit_shade":
        return calculate(conn,payload["code"],payload["lot"])
    raise DomainError(422,"Unknown wall shade prediction task")
