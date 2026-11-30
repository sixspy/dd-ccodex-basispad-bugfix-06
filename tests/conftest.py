"""BUGFIX-06 夹具：每个用例独立临时库，避免污染 data/app.db。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault("BASISPAD_TEST", "1")


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    """独立库 + TestClient；所有服务经 db.connect() 读取被替换的 DB_PATH。"""
    import db as dbmod

    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "basispad_bugfix06.db")
    dbmod.init_db()

    from app import app
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        yield client


@pytest.fixture()
def auth(app_env):
    r = app_env.post(
        "/api/auth/login", json={"username": "trader", "password": "trader123"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture()
def admin_auth(app_env):
    r = app_env.post(
        "/api/auth/login", json={"username": "admin", "password": "admin123"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture()
def db():
    import db as dbmod

    return dbmod
