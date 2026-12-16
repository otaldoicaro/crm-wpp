"""Testes locais (pytest): banco SQLite temporário, sem WhatsApp nem Meta de verdade."""
import os
import sys
import tempfile

_dir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_dir}/test.db"
os.environ["ADMIN_SETUP_TOKEN"] = "tok"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app.main import app

    with TestClient(app, base_url="http://testserver") as c:
        yield c


def make_tenant(client, sub, segment="clinica", theme="clinica", email=None):
    r = client.post("/admin/bootstrap-tenant", headers={"X-Setup-Token": "tok"}, json={
        "subdomain": sub, "tenant_name": sub, "theme": theme, "segment": segment,
        "admin_email": email or f"admin@{sub}.test", "admin_password": "Senha12345!"})
    assert r.status_code == 200, r.text
    return r.json()["tenant_id"]
