"""Portal email settings: sender name, Gmail address and app password."""

from email.message import EmailMessage
from typing import Any

from relay.infrastructure.email_settings import decrypt, load_row
from relay.infrastructure.mailer import SmtpMailer


async def test_admin_saves_gmail_sender_and_sends_a_test(
    app: Any, client: Any, auth_headers: dict[str, str], monkeypatch: Any
) -> None:
    url = "/api/v1/settings/email"
    body = {"sender_name": "Relay - Ahmed", "sender_email": "Relay.Sender@gmail.com"}
    missing = await client.put(url, headers=auth_headers, json=body)
    assert missing.status_code == 409
    full = body | {"app_password": "abcd efgh ijkl mnop"}
    full["report_email"] = "boss@example.com"
    saved = await client.put(url, headers=auth_headers, json=full)
    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert view == {
        "sender_name": "Relay - Ahmed",
        "sender_email": "relay.sender@gmail.com",
        "report_email": "boss@example.com",
        "password_set": True,
        "source": "portal",
    }
    async with app.state.database.session() as session:
        row = await load_row(session)
        assert row is not None and "abcd" not in (row.password_encrypted or "")
        assert decrypt(app.state.settings, row.password_encrypted) == (
            "abcdefghijklmnop"
        )
    # Saving again without a password keeps the stored one.
    keep = body | {"report_email": "boss@example.com"}
    again = await client.put(url, headers=auth_headers, json=keep)
    assert again.status_code == 200 and again.json()["password_set"] is True

    sent: list[EmailMessage] = []

    def deliver(self: SmtpMailer, message: EmailMessage) -> None:
        sent.append(message)

    monkeypatch.setattr(SmtpMailer, "_deliver", deliver)
    test = await client.post(url + "/test", headers=auth_headers)
    assert test.status_code == 200, test.text
    assert test.json() == {"sent_to": "boss@example.com"}
    assert sent[0]["From"] == "Relay - Ahmed <relay.sender@gmail.com>"


async def test_email_settings_need_a_signed_in_admin(client: Any) -> None:
    assert (await client.get("/api/v1/settings/email")).status_code == 401


async def test_report_goes_to_several_comma_separated_emails(
    client: Any, auth_headers: dict[str, str]
) -> None:
    url = "/api/v1/settings/email"
    body = {
        "sender_name": "Relay",
        "sender_email": "relay.sender@gmail.com",
        "app_password": "abcd efgh ijkl mnop",
        "report_email": " Boss@Example.com,ops@example.com , boss@example.com,",
    }
    saved = await client.put(url, headers=auth_headers, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["report_email"] == "boss@example.com, ops@example.com"
    bad = await client.put(
        url, headers=auth_headers, json=body | {"report_email": "ok@x.com, nope"}
    )
    assert bad.status_code == 422


async def test_each_company_has_its_own_settings(app: Any) -> None:
    """Email sender, receipt recipient and report language belong to one
    company; work done without a company uses the main company's."""
    from uuid import uuid4

    from relay.infrastructure.email_settings import (
        recipient,
        save,
        save_recipient,
        shift_close,
    )
    from relay.infrastructure.tenancy import (
        DEFAULT_TENANT_ID,
        TenantRow,
        ensure_default_tenant,
    )

    database, settings = app.state.database, app.state.settings
    other = uuid4()
    async with database.session() as session:
        await ensure_default_tenant(session)
        session.add(TenantRow(id=other, name="Other", slug="other-settings"))
        await session.commit()
    async with database.session(DEFAULT_TENANT_ID) as session:
        await save_recipient(session, "Ahmed", "0100", uuid4())
        await save(
            session,
            settings,
            sender_name="AbuAfsa",
            sender_email="main@example.com",
            password="main-pass",
            report_email="boss@example.com",
            actor_id=uuid4(),
        )
    async with database.session(other) as session:
        assert await recipient(session) is None
        assert await load_row(session) is None
        await save_recipient(session, "Mona", None, uuid4())
        await save(
            session,
            settings,
            sender_name="Other",
            sender_email="other@example.com",
            password="other-pass",
            report_email=None,
            actor_id=uuid4(),
        )
        assert await recipient(session) == ("Mona", None)
        assert (await load_row(session)).sender_email == "other@example.com"
        assert (await shift_close(session))[2] == "en"
    async with database.session(DEFAULT_TENANT_ID) as session:
        assert await recipient(session) == ("Ahmed", "0100")
        assert (await load_row(session)).sender_email == "main@example.com"
    # No company (a password reset): the main company's.
    async with database.session() as session:
        assert (await load_row(session)).sender_email == "main@example.com"
        assert await recipient(session) == ("Ahmed", "0100")


async def test_another_companys_reports_never_go_to_the_server_mailbox(
    app: Any,
) -> None:
    from uuid import uuid4

    from relay.infrastructure.email_settings import mail_config, save
    from relay.infrastructure.tenancy import (
        DEFAULT_TENANT_ID,
        TenantRow,
        ensure_default_tenant,
    )

    database = app.state.database
    settings = app.state.settings.model_copy(
        update={
            "smtp_host": "smtp.example.com",
            "smtp_from": "relay@example.com",
            "daily_report_email": "owner@example.com",
        }
    )
    other = uuid4()
    async with database.session() as session:
        await ensure_default_tenant(session)
        session.add(TenantRow(id=other, name="Other", slug="other-mailbox"))
        await session.commit()
    async with database.session(DEFAULT_TENANT_ID) as session:
        main = await mail_config(session, settings)
        assert main is not None and main.report_email == "owner@example.com"
    async with database.session(other) as session:
        # No settings of its own: the server's account may send, to no one.
        fallback = await mail_config(session, settings)
        assert fallback is not None and fallback.report_email is None
        await save(
            session,
            settings,
            sender_name="Other",
            sender_email="other@example.com",
            password="other-pass",
            report_email=None,
            actor_id=uuid4(),
        )
        own = await mail_config(session, settings)
        assert own is not None and own.report_email is None
