import asyncio
import secrets
import sqlite3
import sys

import pytest
from argon2 import PasswordHasher

from relay.infrastructure import cli
from relay.infrastructure.config import load_settings
from relay.infrastructure.database import Base, Database


def test_operator_can_create_and_disable_admin_without_plaintext_storage(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "operator.sqlite"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))

    async def initialize():
        database = Database(load_settings())
        try:
            async with database.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
        finally:
            await database.close()

    asyncio.run(initialize())
    password = secrets.token_urlsafe(24)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: password)
    monkeypatch.setattr(
        sys, "argv", ["relay", "create-admin", "--email", "Operator@example.com"]
    )
    assert cli.main() == 0
    with sqlite3.connect(path) as connection:
        email, stored_hash, active = connection.execute(
            "SELECT email,password_hash,is_active FROM users"
        ).fetchone()
        assert email == "operator@example.com"
        assert stored_hash != password
        assert PasswordHasher().verify(stored_hash, password)
        assert active == 1
    assert cli.main() == 1  # Duplicate email cannot overwrite an existing account.
    monkeypatch.setattr(
        sys, "argv", ["relay", "disable-user", "--email", "operator@example.com"]
    )
    assert cli.main() == 0
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT is_active FROM users").fetchone() == (0,)
    captured = capsys.readouterr()
    assert password not in captured.out + captured.err
    assert stored_hash not in captured.out + captured.err


def test_operator_password_prompt_requires_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(
        sys, "argv", ["relay", "create-admin", "--email", "admin@example.com"]
    )
    assert cli.main() == 1
    assert "Traceback" not in capsys.readouterr().err


def test_operator_password_confirmation_failure_is_safe(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    passwords = iter(["private-first-password", "private-second-password"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(passwords))
    monkeypatch.setattr(
        sys, "argv", ["relay", "create-admin", "--email", "admin@example.com"]
    )
    assert cli.main() == 1
    captured = capsys.readouterr()
    assert "private-" not in captured.out + captured.err


def test_retention_purge_command_needs_no_email_or_password(monkeypatch, capsys):
    calls = []

    async def fake_run(command, email, password):
        calls.append((command, email, password))

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["relay", "purge-expired-events"])
    assert cli.main() == 0
    assert calls == [("purge-expired-events", None, None)]
    assert capsys.readouterr().out == "Operation completed.\n"

    monkeypatch.setattr(
        sys,
        "argv",
        ["relay", "purge-expired-events", "--email", "admin@example.com"],
    )
    assert cli.main() == 1


def test_processing_command_is_bounded_and_needs_no_email(monkeypatch, capsys):
    calls = []

    async def fake_run(command, email, password, limit=None):
        calls.append((command, email, password, limit))

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(
        sys, "argv", ["relay", "process-pending-images", "--limit", "7"]
    )
    assert cli.main() == 0
    assert calls == [("process-pending-images", None, None, 7)]
    assert capsys.readouterr().out == "Operation completed.\n"

    monkeypatch.setattr(
        sys, "argv", ["relay", "process-pending-images", "--limit", "101"]
    )
    with pytest.raises(SystemExit):
        cli.main()


def test_operator_can_reset_password_and_list_admins(tmp_path, monkeypatch, capsys):
    path = tmp_path / "operator.sqlite"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))

    async def initialize():
        database = Database(load_settings())
        try:
            async with database.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
        finally:
            await database.close()

    asyncio.run(initialize())
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    first, second = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: first)
    monkeypatch.setattr(
        sys, "argv", ["relay", "create-admin", "--email", "admin@example.com"]
    )
    assert cli.main() == 0
    capsys.readouterr()
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: second)
    monkeypatch.setattr(
        sys, "argv", ["relay", "reset-password", "--email", "admin@example.com"]
    )
    assert cli.main() == 0
    with sqlite3.connect(path) as connection:
        (stored_hash,) = connection.execute(
            "SELECT password_hash FROM users"
        ).fetchone()
    assert PasswordHasher().verify(stored_hash, second)
    monkeypatch.setattr(sys, "argv", ["relay", "list-admins"])
    assert cli.main() == 0
    assert "admin@example.com" in capsys.readouterr().out
    monkeypatch.setattr(
        sys, "argv", ["relay", "reset-password", "--email", "nobody@example.com"]
    )
    assert cli.main() == 1
    output = capsys.readouterr()
    assert second not in output.out + output.err


def test_reopen_rejected_accepts_an_optional_device(monkeypatch):
    calls = []

    async def fake_run(command, email, password, limit=None, **kwargs):
        calls.append((command, kwargs.get("device_id")))

    monkeypatch.setattr(cli, "run", fake_run)
    device = "72d01536-ba2b-4bd0-8139-586270618b24"
    monkeypatch.setattr(sys, "argv", ["relay", "reopen-rejected", "--device", device])
    assert cli.main() == 0
    monkeypatch.setattr(sys, "argv", ["relay", "reopen-rejected"])
    assert cli.main() == 0
    assert [str(value) if value else None for _, value in calls] == [device, None]


class _FakeDatabase:
    """Stands in for Database: the commands below only open sessions."""

    def __init__(self, settings):
        self.settings = settings

    def session(self, company=None):
        database = self

        class _Session:
            async def __aenter__(self):
                return database

            async def __aexit__(self, *exc):
                return False

        return _Session()

    async def close(self):
        return None


def _two_companies(monkeypatch, tmp_path):
    """Two active companies; returns them in order."""
    from types import SimpleNamespace
    from uuid import uuid4

    from relay.infrastructure import tenancy

    companies = [uuid4(), uuid4()]

    async def active(session):
        return list(companies)

    monkeypatch.setattr(tenancy, "active_tenants", active)
    monkeypatch.setattr(cli, "Database", _FakeDatabase)
    monkeypatch.setattr(
        cli, "load_settings", lambda: SimpleNamespace(object_storage_root=tmp_path)
    )
    return companies


def test_retry_hidden_runs_once_for_each_company(tmp_path, monkeypatch, capsys):
    """#277: the rescue works company by company, each run inside that
    company, never once across every company's photos."""
    from relay.infrastructure.tenancy import current_tenant

    companies = _two_companies(monkeypatch, tmp_path)
    seen = []

    async def rescue(database, settings, day):
        seen.append(current_tenant())
        return 2

    monkeypatch.setattr(cli, "rescue_hidden", rescue)
    monkeypatch.setattr(sys, "argv", ["relay", "retry-hidden", "--day", "2026-12-01"])
    assert cli.main() == 0
    assert seen == companies
    assert "Queued 4 photo(s) of 2026-12-01" in capsys.readouterr().out
    assert current_tenant() is None


def test_model_suggest_auto_confirms_once_for_each_company(
    tmp_path, monkeypatch, capsys
):
    """#277: after the model's suggestions, auto-confirm runs inside each
    company in turn, so each company's receipts are signed by its own admin."""
    from relay.infrastructure import donut_reader
    from relay.infrastructure.tenancy import current_tenant

    companies = _two_companies(monkeypatch, tmp_path)
    (tmp_path / "reader-config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("RELAY_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(donut_reader, "DonutReader", lambda *args: object())
    suggested, confirmed = [], []

    async def suggest(database, storage, reader, limit):
        suggested.append(limit)

    async def confirm(database, storage, settings):
        confirmed.append(current_tenant())

    monkeypatch.setattr(cli, "model_suggest", suggest)
    monkeypatch.setattr(cli, "auto_confirm", confirm)
    monkeypatch.setattr(sys, "argv", ["relay", "model-suggest", "--limit", "5"])
    assert cli.main() == 0
    assert suggested == [5]
    assert confirmed == companies
    assert current_tenant() is None
