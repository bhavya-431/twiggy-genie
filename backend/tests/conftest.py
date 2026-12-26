import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Configure an isolated test database and secret before importing the app.
_TEST_DB = BACKEND_DIR / "tests" / "_test_twiggy.db"
if _TEST_DB.exists():
    _TEST_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"
os.environ["JWT_SECRET"] = "test-secret-only-not-for-production-0123456789"
os.environ["APP_ENV"] = "test"
os.environ["RATE_LIMIT_PER_MINUTE"] = "1000"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.deps import limiter  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    engine.dispose()
    if _TEST_DB.exists():
        try:
            _TEST_DB.unlink()
        except PermissionError:
            pass


@pytest.fixture(autouse=True)
def _reset_limiter():
    limiter.reset()
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def seeded():
    from app.config import get_settings
    from app.db import SessionLocal
    from app.seed.importer import seed_database

    db = SessionLocal()
    try:
        result = seed_database(db, get_settings().data_dir)
        db.commit()
    finally:
        db.close()
    return result


@pytest.fixture()
def signup_payload():
    return {
        "email": "asha@example.com",
        "password": "StrongPass123!",
        "display_name": "Asha",
        "address": "12 MG Road",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 500,
    }
