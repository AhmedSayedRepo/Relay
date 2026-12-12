"""A company's look: logo and main colour, set by the platform owner and
shown in the portal, the shift report email and the receipts app."""

import base64
from datetime import date

from relay.infrastructure.branding import readable
from relay.infrastructure.daily_report import render
from relay.infrastructure.email_layout import Brand
from relay.infrastructure.tenancy import DEFAULT_TENANT_ID
from tests.test_agent import agent_headers, provision
from tests.test_billing import _company_with_owner
from tests.test_platform import _owner

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
COMPANY = DEFAULT_TENANT_ID


def _logo(raw: bytes = PNG, kind: str = "image/png") -> dict[str, str]:
    return {"data": base64.b64encode(raw).decode(), "type": kind}


async def test_owner_sets_the_look_and_everyone_sees_it(app, client, auth_headers):
    url = f"/api/v1/platform/companies/{COMPANY}/branding"
    # Before: Relay's look everywhere.
    assert (await client.get("/api/v1/branding", headers=auth_headers)).json() == {
        "color": None,
        "accent": None,
        "text_color": None,
        "logo_url": None,
        "watermark": True,
    }
    assert (await client.put(url, headers=auth_headers, json={})).status_code == 403

    outbox = await _owner(app)
    saved = await client.put(
        url, headers=auth_headers, json={"color": "#1F4E8C", "logo": _logo()}
    )
    assert saved.status_code == 200, saved.text
    look = saved.json()
    assert look["color"] == "#1f4e8c"
    assert look["logo_url"].startswith(f"/api/v1/branding/{COMPANY}/logo?v=")
    assert (await client.get("/api/v1/branding", headers=auth_headers)).json() == look

    # The logo is public (emails show it), cached for good at its version.
    logo = await client.get(look["logo_url"])
    assert logo.status_code == 200 and logo.content == PNG
    assert logo.headers["content-type"] == "image/png"
    assert "immutable" in logo.headers["cache-control"]
    assert logo.headers["x-content-type-options"] == "nosniff"

    # The receipts app gets it too.
    _, bundle = await provision(client, auth_headers, external_id="branded")
    phone = (
        await client.get("/api/v1/device/branding", headers=agent_headers(bundle))
    ).json()
    assert phone["color"] == readable("#1f4e8c")
    assert phone["logo_url"] == look["logo_url"] and phone["name"]

    # Colour only: the logo stays. Logo null: removed.
    kept = (
        await client.put(url, headers=auth_headers, json={"color": "#5b2a86"})
    ).json()
    assert kept["logo_url"] == look["logo_url"] and kept["color"] == "#5b2a86"
    gone = (
        await client.put(url, headers=auth_headers, json={"color": None, "logo": None})
    ).json()
    assert gone == {
        "color": None,
        "accent": None,
        "text_color": None,
        "logo_url": None,
        "watermark": True,
    }
    # The watermark can be switched off, and stays off when other things change.
    off = await client.put(url, headers=auth_headers, json={"watermark": False})
    assert off.json()["watermark"] is False
    kept = await client.put(url, headers=auth_headers, json={"color": "#5b2a86"})
    assert kept.json()["watermark"] is False
    assert (await client.get("/api/v1/branding", headers=auth_headers)).json()[
        "watermark"
    ] is False
    await client.put(url, headers=auth_headers, json={"color": None})
    assert (await client.get(look["logo_url"])).status_code == 404
    phone = (
        await client.get("/api/v1/device/branding", headers=agent_headers(bundle))
    ).json()
    assert phone["name"] is None and phone["color"] is None

    # Another company's admin sees only its own look.
    other, owner = await _company_with_owner(
        client, auth_headers, outbox, "Sweet Corner", "boss@sweet.eg"
    )
    await client.put(
        f"/api/v1/platform/companies/{other}/branding",
        headers=auth_headers,
        json={"color": "#8c1d40"},
    )
    assert (await client.get("/api/v1/branding", headers=owner)).json()[
        "color"
    ] == "#8c1d40"
    assert (await client.get("/api/v1/branding", headers=auth_headers)).json()[
        "color"
    ] is None


async def test_only_small_real_images_are_logos(app, client, auth_headers):
    await _owner(app)
    url = f"/api/v1/platform/companies/{COMPANY}/branding"
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>"
    for body in (
        {"logo": _logo(svg)},  # says PNG, is not
        {"logo": {"data": "@@", "type": "image/png"}},
        {"logo": _logo(PNG + b"\x00" * 256 * 1024)},
        {"logo": _logo(svg, "image/svg+xml")},
        {"color": "red"},
    ):
        response = await client.put(url, headers=auth_headers, json=body)
        assert response.status_code == 422, body


def test_the_email_wears_the_company_look():
    summary = {"totals_by_currency": [], "final_transaction_count": 1}
    shift = {"number": 2, "span": "7:00 AM to 3:00 PM"}
    _, plain = render(date(2026, 12, 9), summary, {}, shift)
    assert ">Relay<" in plain and "<img" not in plain
    brand = Brand(
        name="Sweet <Corner>",
        color="#1f4e8c",
        logo_url="https://relay.example/api/v1/branding/x/logo?v=1",
    )
    _, html = render(date(2026, 12, 9), summary, {}, shift, brand)
    assert "Sweet &lt;Corner&gt;" in html and "#1f4e8c" in html
    assert "src='https://relay.example/api/v1/branding/x/logo?v=1'" in html


def test_light_colours_are_darkened_for_white_text():
    assert readable("#103e46") == "#103e46"
    light = readable("#f2c94c")
    assert light != "#f2c94c" and int(light[1:3], 16) < 0xF2


async def test_accent_and_text_colour_by_the_owner_and_the_company_admin(
    app, client, auth_headers
):
    url = f"/api/v1/platform/companies/{COMPANY}/branding"
    await _owner(app)
    saved = await client.put(
        url,
        headers=auth_headers,
        json={"color": "#1f4e8c", "accent": "#F2B13D", "text_color": "#FFF4D6"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["accent"] == "#f2b13d"
    assert saved.json()["text_color"] == "#fff4d6"
    # Left out (an older page): they stay. Null: the portal's own.
    kept = await client.put(url, headers=auth_headers, json={"color": "#5b2a86"})
    assert kept.json()["accent"] == "#f2b13d"
    cleared = await client.put(url, headers=auth_headers, json={"accent": None})
    assert cleared.json()["accent"] is None
    assert cleared.json()["text_color"] == "#fff4d6"
    assert cleared.json()["color"] is None

    # The company's admin sets its own colours; the logo and watermark stay.
    await client.put(
        url, headers=auth_headers, json={"logo": _logo(), "watermark": False}
    )
    mine = await client.put(
        "/api/v1/settings/colors",
        headers=auth_headers,
        json={"color": "#2f6b2f", "accent": "#b6e36b", "text_color": None},
    )
    assert mine.status_code == 200, mine.text
    assert mine.json() == {"color": "#2f6b2f", "accent": "#b6e36b", "text_color": None}
    look = (await client.get("/api/v1/branding", headers=auth_headers)).json()
    assert look["accent"] == "#b6e36b" and look["logo_url"] and not look["watermark"]
    bad = await client.put(
        "/api/v1/settings/colors", headers=auth_headers, json={"accent": "red"}
    )
    assert bad.status_code == 422
