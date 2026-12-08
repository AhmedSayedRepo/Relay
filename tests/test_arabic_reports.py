"""The Arabic shift email and its Excel file: no English labels left, and an
email that fits a phone screen."""

from datetime import UTC, datetime
from io import BytesIO

from openpyxl import load_workbook

from relay.infrastructure import email_layout as layout
from relay.infrastructure.excel_export import OpenpyxlWorkbookExporter
from relay.infrastructure.report_language import arabic_html, arabic_workbook


def _cells(data: bytes) -> list[str]:
    book = load_workbook(BytesIO(data))
    return [
        cell
        for sheet in book.worksheets
        for row in sheet.iter_rows(values_only=True)
        for cell in row
        if isinstance(cell, str)
    ]


def test_the_arabic_excel_translates_the_capital_headings_and_reasons() -> None:
    rows = [
        {
            "id": "c1",
            "occurred_at": "2026-12-07T18:49:00+00:00",
            "review_status": "NEEDS_REVIEW",
            "amount": "2160.00",
            "currency": "EGP",
            "status_reason": "no_sms",
        }
    ]
    summary = {"totals_by_currency": [{"currency": "EGP", "amount": "0"}]}
    data = OpenpyxlWorkbookExporter().build(rows, summary, {}, datetime.now(UTC))
    english = _cells(data)
    arabic = _cells(arabic_workbook(data))
    assert "CONFIRMED MONEY" in english
    assert "CONFIRMED MONEY" not in arabic and "الفلوس المؤكدة" in arabic
    assert "No bank SMS with this amount yet" not in arabic


def test_the_arabic_email_translates_the_footer_and_mirrors_the_borders() -> None:
    html = layout.page(
        kind="Shift report",
        stamp="2026-12-07",
        badge=("SHIFT 11", "brand"),
        title="Monday 07 December 2026",
        subtitle="",
        strip=layout.kpis(
            [
                ("Confirmed money", "48,250.75 EGP", "ok"),
                ("Confirmed", "37", "brand"),
                ("Needs review", "4", "warn"),
            ]
        ),
        footer="The full list is attached as Excel.",
    )
    arabic = arabic_html(html)
    assert "The full list is attached as Excel." not in arabic
    assert "القايمة كاملة مرفقة كملف Excel." in arabic
    assert "border-left:1px" not in arabic and "border-right:1px" in arabic
    # The money has a row of its own, written left to right.
    assert "<span dir='ltr' style='unicode-bidi:embed'>48,250.75 EGP</span>" in html
    assert html.count("table-layout:fixed") == 2
