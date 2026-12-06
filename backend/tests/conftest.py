"""Pytest bootstrap for the tour-exposure feature.

Pure engine tests need no environment or database.  API/ledger integration
tests require PostgreSQL; when ``DATABASE_URL`` is unreachable they skip
automatically (same convention as the rest of the workspace).
"""
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

os.environ.setdefault("DATABASE_URL", "postgresql://wangxu:wangxu-local-only@127.0.0.1:18158/wangxu_test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:16379/0")
os.environ.setdefault("PROJECT_ID", "wangxu-0069-tour-test")
os.environ.setdefault("JWT_SECRET", "tour-exposure-pytest-secret-key-at-least-32-chars")
os.environ.setdefault("SEED_DEMO", "false")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def pg_dsn():
    return os.environ["DATABASE_URL"]


@pytest.fixture(scope="session")
def db_ready():
    try:
        import psycopg
        from core.config import DATABASE_URL
        with psycopg.connect(DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception:
        pytest.skip("PostgreSQL is not reachable; skipping database integration tests")
    return True
