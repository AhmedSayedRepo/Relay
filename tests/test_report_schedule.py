"""When a company's reports go out: with each shift close, a daily summary
at a chosen time (with its own addresses), or both."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from relay.infrastructure.report_schedule import daily_window, send_daily_summaries
from relay.infrastructure.tenancy import DEFAULT_TENANT_ID

URL = "/api/v1/settings/report-schedule"
CAIRO = ZoneInfo("Africa/Cairo")


async def test_the_admin_chooses_when_reports_go(client, auth_headers):
    first = await client.get(URL, headers=auth_headers)
    assert first.json() == {
        "shift": True,
        "daily": False,
        "daily_at": "08:00",
        "daily_to": None,
    }
    none = await client.put(
        URL, headers=auth_headers, json={"shift": False, "daily": False}
    )
    assert none.status_code == 422
    bad = await client.put(
        URL, headers=auth_headers, json={"daily": True, "daily_to": "not-an-email"}
    )
    assert bad.status_code == 422
    saved = await client.put(
        URL,
        headers=auth_headers,
        json={
            "shift": False,
            "daily": True,
            "daily_at": "02:00",
            "daily_to": "Owner@Shop.eg, ops@shop.eg",
        },
    )
    assert saved.status_code == 200, saved.text
    assert (await client.get(URL, headers=auth_headers)).json() == {
        "shift": False,
        "daily": True,
        "daily_at": "02:00",
        "daily_to": "owner@shop.eg, ops@shop.eg",
    }


def test_the_daily_summary_covers_the_24_hours_before_its_time():
    before = datetime(2026, 12, 10, 1, 30, tzinfo=CAIRO)
    assert daily_window(before, "02:00", CAIRO) is None
    start, end = daily_window(
        datetime(2026, 12, 10, 2, 5, tzinfo=CAIRO), "02:00", CAIRO
    )
    assert end.astimezone(CAIRO) == datetime(2026, 12, 10, 2, 0, tzinfo=CAIRO)
    assert start.astimezone(CAIRO) == datetime(2026, 12, 9, 2, 0, tzinfo=CAIRO)
    assert start.tzinfo == UTC


async def test_summaries_go_once_a_day_and_shift_reports_can_stop(
    app, client, auth_headers, monkeypatch
):
    from relay.infrastructure import daily_report

    sent: list[dict] = []

    async def fake_report(settings, day, window, shift=None, language="en", **more):
        sent.append({"day": day, "shift": shift, **more})
        return True

    monkeypatch.setattr(daily_report, "send_window_report", fake_report)
    await client.put(
        URL,
        headers=auth_headers,
        json={"shift": True, "daily": True, "daily_at": "00:00", "daily_to": None},
    )
    database, settings = app.state.database, app.state.settings
    assert await send_daily_summaries(database, settings) == 1
    assert sent[0]["company"] == DEFAULT_TENANT_ID and sent[0]["to"] is None
    # Once a day.
    assert await send_daily_summaries(database, settings) == 0
    assert len(sent) == 1


async def test_a_shift_report_is_not_sent_when_switched_off(
    app, client, auth_headers, monkeypatch, capsys
):
    from relay.domain.operations import DateWindow
    from relay.infrastructure import daily_report

    class Config:
        report_email = "boss@shop.eg"

    async def config(*_args):
        return Config()

    monkeypatch.setattr(daily_report, "mail_config", config)
    await client.put(URL, headers=auth_headers, json={"shift": False, "daily": True})
    now = datetime.now(UTC)
    sent = await daily_report.send_window_report(
        app.state.settings,
        now.date(),
        DateWindow(now, now, folder_time=True),
        {"number": 1, "span": "x"},
        company=DEFAULT_TENANT_ID,
    )
    assert sent is False
    assert "Shift reports are switched off" in capsys.readouterr().out
