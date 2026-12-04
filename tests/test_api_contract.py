"""배포 자격 증명과 실제 DB 없이 고정 API 계약의 변경을 감지한다."""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trip_app.core.config import Settings
from trip_app.core.database import Database
from trip_app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("export_openapi", ROOT / "scripts/export_openapi.py")
export_openapi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(export_openapi)


def test_committed_contract_matches_runtime_schema():
    snapshot = json.loads(export_openapi.SNAPSHOT.read_bytes())
    assert snapshot == create_app(Settings(_env_file=None, app_env="test")).openapi()
    assert export_openapi.main(["--check"]) == 0


def test_contract_is_deterministic_utf8_with_newline():
    first = export_openapi.render_schema()
    assert first == export_openapi.render_schema()
    assert first.endswith(b"\n")
    assert json.loads(first)["openapi"]
    assert "여행" in first.decode("utf-8")


def test_check_detects_drift_without_writing(monkeypatch, tmp_path, capsys):
    target = tmp_path / "contract.json"
    target.write_bytes(b'{"outdated": true}\n')
    before = target.stat().st_mtime_ns
    monkeypatch.setattr(export_openapi, "SNAPSHOT", target)
    assert export_openapi.main(["--check"]) == 1
    assert target.read_bytes() == b'{"outdated": true}\n'
    assert target.stat().st_mtime_ns == before
    assert "계약이 다릅니다" in capsys.readouterr().err


def test_missing_check_does_not_create_file(monkeypatch, tmp_path):
    target = tmp_path / "missing" / "contract.json"
    monkeypatch.setattr(export_openapi, "SNAPSHOT", target)
    assert export_openapi.main(["--check"]) == 1
    assert not target.parent.exists()


def test_export_ignores_live_environment_and_dotenv(monkeypatch, tmp_path):
    secret = "private-deployment-dsn"
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(f"DATABASE_URL={secret}\nAPP_ENV=invalid\n")
    monkeypatch.setenv("DATABASE_URL", secret)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", secret)
    monkeypatch.setenv("DB_ENABLED", "true")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DB_SCHEMA", "auth")
    monkeypatch.setenv("LLM_POOL_SIZE", "invalid")

    def forbidden(*args, **kwargs):
        pytest.fail("계약 생성에서 네트워크나 DB 초기화를 시도했습니다.")

    monkeypatch.setattr(Database, "__init__", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    output = export_openapi.render_schema()
    assert secret.encode() not in output
    assert output == export_openapi.SNAPSHOT.read_bytes()
    assert os.environ["DATABASE_URL"] == secret


def test_cli_check_is_cwd_independent_and_ignores_deployment_environment(tmp_path):
    environment = dict(os.environ, DATABASE_URL="invalid-secret-value", DB_ENABLED="true")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/export_openapi.py"), "--check"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert result.returncode == 0
    assert b"invalid-secret-value" not in result.stdout + result.stderr


def test_cli_drift_exits_one_without_rewriting(tmp_path):
    # 복사한 CLI의 root만 임시 경로로 바꾸고 설치된 같은 앱으로 계약을 비교한다.
    script = tmp_path / "scripts" / "export_openapi.py"
    script.parent.mkdir()
    shutil.copy2(ROOT / "scripts/export_openapi.py", script)
    target = tmp_path / "contracts" / "openapi.json"
    target.parent.mkdir()
    target.write_bytes(b"{}\n")
    before = target.stat().st_mtime_ns
    result = subprocess.run(
        [sys.executable, str(script), "--check"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert result.returncode == 1
    assert target.read_bytes() == b"{}\n"
    assert target.stat().st_mtime_ns == before


def test_guest_authentication_matches_documented_bearer_contract():
    application = create_app(Settings(_env_file=None, app_env="test"))
    schema = application.openapi()
    protected = schema["paths"]["/api/v1/users/me"]["get"]
    assert protected["security"] == [{"GuestSession": []}]
    assert "security" not in schema["paths"]["/api/v1/users/sessions"]["post"]
    response_schema = protected["responses"]["401"]["content"]["application/json"]["schema"]
    assert response_schema == {"$ref": "#/components/schemas/ErrorEnvelope"}

    with TestClient(application) as client:
        response = client.get("/api/v1/users/me")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
