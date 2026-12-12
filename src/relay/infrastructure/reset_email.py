"""The password reset email in the same look as the invite: Arabic then
English, each with a button, and the raw link to copy at the end."""

from datetime import date

from relay.infrastructure import email_layout as layout


def reset_email_html(link: str, minutes: int) -> str:
    safe = layout._e(link)
    color = layout.BRAND

    def button(text: str) -> str:
        return (
            "<table role='presentation' cellpadding='0' cellspacing='0' "
            "style='margin:18px 0 10px'><tr>"
            f"<td align='center' bgcolor='{color}' style='border-radius:12px'>"
            f"<a href='{safe}' target='_blank' style='display:inline-block;"
            "padding:14px 26px;font-size:15px;font-weight:800;color:#FFFFFF;"
            f"text-decoration:none;font-family:{layout.UI}'>{layout._e(text)}</a>"
            "</td></tr></table>"
        )

    def block(rtl: bool, hello: str, line: str, action: str, note: str) -> str:
        side = "right" if rtl else "left"
        return (
            f"<div dir='{'rtl' if rtl else 'ltr'}' style='text-align:{side};"
            f"font-size:15px;line-height:1.75;color:{layout.INK}'>"
            f"<div style='font-weight:800;font-size:16px'>{layout._e(hello)}</div>"
            f"<div style='margin-top:6px'>{layout._e(line)}</div>"
            f"<div style='text-align:{side}'>{button(action)}</div>"
            f"<div style='font-size:12.5px;color:{layout.INK2};font-weight:600'>"
            f"{layout._e(note)}</div></div>"
        )

    arabic_part = block(
        True,
        "أهلاً،",
        "حد طلب يغيّر كلمة السر بتاعة حسابك على Relay. دوس على الزرار واختار "
        "كلمة سر جديدة.",
        "اختار كلمة سر جديدة",
        f"الرابط شغال {minutes} دقيقة، ومرة واحدة بس. لو مش انت اللي طلبت، "
        "تجاهل الإيميل ده وكلمة السر هتفضل زي ما هي.",
    )
    english_part = block(
        False,
        "Hello,",
        "Someone asked to reset the password of your Relay account. Press the "
        "button to choose a new one.",
        "Choose a new password",
        f"The link works for {minutes} minutes, once. If it wasn't you, ignore "
        "this email and your password stays the same.",
    )
    copy = (
        f"<div style='font-size:12px;color:{layout.INK2};line-height:1.6'>"
        "<div dir='rtl' style='text-align:right'>"
        "لو الزرار مافتحش، انسخ الرابط ده:</div>"
        "<div dir='ltr'>If the button does not open, copy this link:</div>"
        f"<div dir='ltr' style='margin-top:6px;font-family:{layout.MONO};"
        f"font-size:11.5px;color:{layout.INK};word-break:break-all'>{safe}</div></div>"
    )
    return layout.page(
        kind="Password reset · استعادة كلمة السر",
        stamp=date.today().isoformat(),
        badge=("RESET", "brand"),
        title="كلمة سر جديدة · New password",
        subtitle="A password reset for your Relay account",
        sections=[arabic_part, english_part, copy],
    )
