"""The Lambda entry point (index.py) and how settings load inside Lambda."""

import json
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine

import index
from app import config, db
from app.config import Settings, _load_ssm_secrets, settings


@pytest.fixture
def lambda_env(engine: Engine, database_url: str, monkeypatch) -> Iterator[None]:
    """index.py reaches the database the way Lambda does: through settings.database_url."""
    monkeypatch.setattr(settings, "database_url", database_url)
    db.get_engine.cache_clear()
    yield
    db.get_engine.cache_clear()


def http_event(path: str, method: str = "GET") -> dict:
    """A minimal API Gateway HTTP API (payload 2.0) event, as CloudFront → API Gateway sends it."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "example.cloudfront.net", "accept": "application/json"},
        "requestContext": {
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "stage": "$default",
        },
        "isBase64Encoded": False,
    }


def test_api_requests_go_to_fastapi(lambda_env):
    res = index.handler(http_event("/api/health"), None)
    assert res["statusCode"] == 200
    body = json.loads(res["body"])
    assert body["status"] == "ok" and body["database"] == "ok"


def test_migrate_is_safe_to_repeat_and_keeps_data(lambda_env):
    result = index.handler({"task": "migrate"}, None)
    assert result["migration"] == "0011"
    assert result["seeded"] is False and result["historyLoaded"] == 0  # already there: left alone


def test_scan_task_runs_the_watcher(lambda_env):
    assert set(index.handler({"task": "scan"}, None)) == {"alerts", "levels"}


def test_unknown_task_is_an_error(lambda_env):
    with pytest.raises(ValueError, match="Unknown task"):
        index.handler({"task": "drop-everything"}, None)


class FakeSSM:
    def __init__(self, values: dict[str, str]):
        self.values, self.asked = values, None

    def get_parameters(self, Names, WithDecryption):  # noqa: N803 (boto3's argument names)
        self.asked = (Names, WithDecryption)
        return {"Parameters": [{"Name": n, "Value": self.values[n]} for n in Names if n in self.values]}


def test_secrets_come_from_ssm_and_missing_ones_stay_off():
    s = Settings(_env_file=None, database_url="", anthropic_api_key="")
    fake = FakeSSM(
        {
            "/ticket-radar/DATABASE_URL": "postgresql://u@neon/db",
            "/ticket-radar/SLACK_WEBHOOK_URL": "https://hooks",
        }
    )
    _load_ssm_secrets(s, "/ticket-radar/", fake)
    assert fake.asked[1] is True and "/ticket-radar/ANTHROPIC_API_KEY" in fake.asked[0]
    assert s.database_url == "postgresql://u@neon/db" and s.slack_webhook_url == "https://hooks"
    assert s.anthropic_api_key == ""  # not set in SSM: Claude drafting stays off


def test_build_info_sets_the_version(tmp_path, monkeypatch):
    build = tmp_path / "build.json"
    build.write_text(json.dumps({"version": "0.4.0", "commit": "abc1234"}))
    monkeypatch.setattr(config, "BUILD_FILE", build)
    monkeypatch.delenv("APP_VERSION", raising=False)
    s = Settings(_env_file=None)
    config._apply_build_info(s)
    assert (s.app_version, s.app_commit) == ("0.4.0", "abc1234")
