"""Phones update themselves to the server's app version, a few minutes after
a deploy, without anyone tapping."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient

from relay.infrastructure.app_update import AppUpdate, read_version

DEPLOYED = datetime(2026, 12, 12, 20, 0, tzinfo=UTC)


def test_reads_the_one_version_from_package_json(tmp_path: Path) -> None:
    package = tmp_path / "package.json"
    package.write_text(json.dumps({"name": "relay", "version": "1.0.7"}))
    assert read_version(package) == "1.0.7"


def test_a_missing_or_odd_version_announces_nothing(tmp_path: Path) -> None:
    assert read_version(tmp_path / "missing.json") is None
    odd = tmp_path / "package.json"
    odd.write_text(json.dumps({"version": "latest"}))
    assert read_version(odd) is None
    odd.write_text("not json")
    assert read_version(odd) is None


def test_nothing_is_announced_in_the_first_five_minutes() -> None:
    update = AppUpdate("1.0.7", DEPLOYED, timedelta(minutes=5))
    assert update.announce(DEPLOYED + timedelta(minutes=2)) == {
        "version": None,
        "retry_after_seconds": 180,
    }


def test_the_version_is_announced_five_minutes_after_the_deploy() -> None:
    update = AppUpdate("1.0.7", DEPLOYED, timedelta(minutes=5))
    assert update.announce(DEPLOYED + timedelta(minutes=5)) == {
        "version": "1.0.7",
        "retry_after_seconds": 0,
    }


def test_no_version_never_announces() -> None:
    update = AppUpdate(None, DEPLOYED, timedelta(0))
    assert update.announce(DEPLOYED + timedelta(days=1))["version"] is None


async def test_the_phones_ask_without_signing_in(
    client: AsyncClient, app: FastAPI
) -> None:
    app.state.app_update = AppUpdate(
        "1.0.7", datetime.now(UTC) - timedelta(minutes=6), timedelta(minutes=5)
    )
    response = await client.get("/api/v1/app-update")
    assert response.status_code == 200
    assert response.json() == {"version": "1.0.7", "retry_after_seconds": 0}
    assert response.headers["Cache-Control"] == "no-store"


async def test_right_after_a_deploy_the_phones_wait(
    client: AsyncClient, app: FastAPI
) -> None:
    app.state.app_update = AppUpdate("1.0.7", datetime.now(UTC), timedelta(minutes=5))
    body = (await client.get("/api/v1/app-update")).json()
    assert body["version"] is None
    assert 0 < body["retry_after_seconds"] <= 300
