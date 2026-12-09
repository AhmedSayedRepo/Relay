"""Arabic versions of the reports: the shift email, its plain text and the
Excel file. The reports are built in English; these helpers translate their
labels (never the data in them) and turn the layout right to left."""

import re
from collections.abc import Callable
from io import BytesIO

LANGUAGES = ("en", "ar")

CORRECTION_NOTE = (
    "A receipt of this shift was confirmed after the shift closed (for "
    "example by a late bank SMS). The updated list is attached."
)

AR = {
    # Email and Excel labels
    "Confirmed money": "الفلوس المؤكدة",
    "Confirmed receipts": "إيصالات مؤكدة",
    "Auto-confirmed": "اتأكدت تلقائي",
    "Auto-confirmed (bank SMS)": "اتأكدت تلقائي (رسالة البنك)",
    "Confirmed by a reviewer": "أكدها مراجع",
    "Waiting for review": "مستنية مراجعة",
    "Duplicate groups": "مجموعات مكررة",
    "Receipts matched to a bank SMS": "إيصالات اتطابقت مع رسالة بنك",
    "Receipts waiting for an SMS": "إيصالات مستنية رسالة",
    "Receipts with no matching SMS": "إيصالات من غير رسالة مطابقة",
    "Receipts with several possible SMS": "إيصالات ليها أكتر من رسالة محتملة",
    "Bank SMS used for a receipt": "رسايل بنك اتستخدمت لإيصال",
    "Bank SMS not used yet": "رسايل بنك لسه ما اتستخدمتش",
    "Unused SMS money": "فلوس رسايل ما اتستخدمتش",
    "SMS without an amount": "رسايل من غير مبلغ",
    "Receipt images received": "صور إيصالات وصلت",
    "Bank SMS received": "رسايل بنك وصلت",
    "Images still processing": "صور لسه بتتقري",
    "Images that failed": "صور فشلت",
    "Summary": "الملخص",
    "Bank SMS matching": "مطابقة رسايل البنك",
    "Activity": "النشاط",
    "Per phone (received / confirmed / SMS matched / confirmed money)": (
        "حسب الموبايل (وصل / اتأكد / اتطابق مع رسالة / الفلوس المؤكدة)"
    ),
    "No receipts today.": "مفيش إيصالات النهارده.",
    "The full list is in the attached Excel file.": (
        "القايمة كاملة في ملف Excel المرفق."
    ),
    "The full list is attached as Excel.": "القايمة كاملة مرفقة كملف Excel.",
    "Sent by Relay": "اتبعت من Relay",
    "Confirmed": "مؤكد",
    "Confirmed (auto)": "مؤكد (تلقائي)",
    "Needs review": "محتاج مراجعة",
    "Rejected": "مرفوض",
    "SMS not used": "رسايل ما اتستخدمتش",
    "Per phone": "حسب الموبايل",
    "Phone": "الموبايل",
    "Received": "وصل",
    "SMS matched": "اتطابق مع رسالة",
    "Money (EGP)": "الفلوس (ج.م)",
    "Receipts": "الإيصالات",
    "Status": "الحالة",
    "Count": "العدد",
    "Item": "البند",
    "Value": "القيمة",
    "Shift report": "تقرير الوردية",
    "Shift correction": "تصحيح الوردية",
    "Changed after the shift closed": "اتغيّر بعد قفل الوردية",
    "At the last report": "في آخر تقرير",
    "Now": "دلوقتي",
    "Difference": "الفرق",
    CORRECTION_NOTE: (
        "إيصال من الوردية دي اتأكد بعد ما الوردية اتقفلت (مثلاً برسالة بنك "
        "اتأخرت). القايمة بعد التعديل مرفقة."
    ),
    "Daily report": "التقرير اليومي",
    "Daily correction": "تصحيح التقرير اليومي",
    "DAY CORRECTED": "اليوم · اتصحح",
    "Changed after the day closed": "اتغيّر بعد قفل اليوم",
    "DAILY SUMMARY": "ملخص اليوم",
    "Nothing to show.": "مفيش حاجة.",
    # Excel only
    "Transactions": "المعاملات",
    "Duplicates": "المكرر",
    "Relay · Receipts report": "Relay · تقرير الإيصالات",
    "All dates": "كل التواريخ",
    "By status": "حسب الحالة",
    "By phone": "حسب الموبايل",
    "Amount": "المبلغ",
    "Currency": "العملة",
    "No receipts in this period.": "مفيش إيصالات في الفترة دي.",
    "No phones sent receipts.": "مفيش موبايل بعت إيصالات.",
    "Confirmed money counts each payment once (duplicates left out).": (
        "الفلوس المؤكدة بتحسب كل دفعة مرة واحدة (من غير المكرر)."
    ),
    "Times are Cairo time. Full list on the Transactions sheet.": (
        "الأوقات بتوقيت القاهرة. القايمة كاملة في شيت المعاملات."
    ),
    "Received (Cairo)": "وصل (القاهرة)",
    "Receipt date": "تاريخ الإيصال",
    "Receipt time": "وقت الإيصال",
    "Why": "السبب",
    "Bank SMS": "رسالة البنك",
    "Reference": "المرجع",
    "Sender": "المرسل",
    "Recipient": "المستلم",
    "Recipient phone / ID": "رقم / معرف المستلم",
    "Duplicate": "مكرر",
    "Receipt type": "نوع الإيصال",
    "Receipt ID": "رقم الإيصال في Relay",
    "Group": "المجموعة",
    "Role": "الدور",
    "Reason": "السبب",
    "OCR confidence": "دقة القراءة",
    "Original": "الأصلي",
    "Same reference": "نفس المرجع",
    "Payment request (no money moved)": "طلب دفع (مفيش فلوس اتحولت)",
    "Rejected by a reviewer": "رفضه مراجع",
    "Transfer failed": "التحويل فشل",
    "Transfer pending: waiting for its bank SMS": (
        "التحويل قيد التنفيذ – مستني رسالة البنك"
    ),
    "Transfer was pending; no bank SMS after two days": (
        "كان قيد التنفيذ ومفيش رسالة بنك من يومين"
    ),
    "Not recognised as a receipt": "مش متعرف عليه كإيصال",
    "Possible duplicate": "تكرار محتمل",
    "Audit trail": "سجل القرارات",
    "Photo not clear, a bank SMS with the amount waits": (
        "الصورة مش واضحة، وفيه رسالة بنك بنفس المبلغ مستنية"
    ),
    "read again": "قراءة تانية",
    "No amount read": "المبلغ ماتقراش",
    "Two receipts show this amount; one bank SMS": (
        "إيصالين بنفس المبلغ ورسالة بنك واحدة"
    ),
    "Time": "الوقت",
    "Action": "القرار",
    "By": "بواسطة",
    "Rule / reason": "القاعدة / السبب",
    "Rejected as a copy": "اترفض كنسخة",
    "Sent back to Review": "رجع للمراجعة",
    "Marked not a copy": "اتعلّم إنه مش نسخة",
    "Bank SMS with the same amount": "رسالة بنك بنفس المبلغ",
    "Bank SMS at the same time (no reference)": "رسالة بنك في نفس الوقت (من غير مرجع)",
    "Copy of a confirmed receipt": "نسخة من إيصال متأكد",
    "Relay reader": "قارئ Relay",
    "Automatic": "تلقائي",
    "Possible duplicate: same reference (surely a copy)": (
        "تكرار محتمل: نفس المرجع (نسخة أكيدة)"
    ),
    "Possible duplicate: same amount and sender, no reference": (
        "تكرار محتمل: نفس المبلغ والمرسل، مفيش مرجع"
    ),
    "Possible duplicate: same amount, sender unreadable": (
        "تكرار محتمل: نفس المبلغ، والمرسل مش مقروء"
    ),
    "Recipient not clear": "المستلم مش واضح",
    "Sent to someone else": "اتحول لحد تاني",
    "Same amount twice that day": "نفس المبلغ مرتين في نفس اليوم",
    "Still being read": "لسه بيتقري",
    "No bank SMS yet": "لسه مفيش رسالة بنك",
    "Fields to confirm": "بيانات محتاجة تأكيد",
    "Matched": "اتطابق",
    "Waiting": "مستني",
    "No SMS": "مفيش رسالة",
    "Several SMS": "أكتر من رسالة",
    "Bank transfer": "تحويل بنكي",
    "Unknown": "مش معروف",
    "Confirmed by the bank SMS; fields still open": (
        "اتأكد برسالة البنك، وفيه بيانات لسه مفتوحة"
    ),
    "No bank SMS with this amount yet": "لسه مفيش رسالة بنك بالمبلغ ده",
    "No bank SMS with this amount; others wait today: check it": (
        "مفيش رسالة بنك بالمبلغ ده، وفيه رسايل تانية مستنية النهارده: راجعه"
    ),
    "No transfer; no SMS of its amount, others wait": (
        "مش تحويل، ومفيش رسالة بمبلغه، وفيه رسايل تانية مستنية"
    ),
    "Read again by every engine: no bank SMS with this amount": (
        "اتقرا تاني بكل الموديلات: مفيش رسالة بنك بالمبلغ ده"
    ),
}
# The Excel summary writes its headings in capitals ("CONFIRMED MONEY").
AR_ANY_CASE = {label.casefold(): arabic for label, arabic in AR.items()}

DAYS = {
    "Monday": "الاتنين",
    "Tuesday": "التلات",
    "Wednesday": "الأربع",
    "Thursday": "الخميس",
    "Friday": "الجمعة",
    "Saturday": "السبت",
    "Sunday": "الحد",
}
MONTHS = {
    "January": "يناير",
    "February": "فبراير",
    "March": "مارس",
    "April": "أبريل",
    "May": "مايو",
    "June": "يونيو",
    "July": "يوليو",
    "August": "أغسطس",
    "September": "سبتمبر",
    "October": "أكتوبر",
    "November": "نوفمبر",
    "December": "ديسمبر",
}


def _clock(value: str) -> str:
    return value.replace("AM", "ص").replace("PM", "م")


PATTERNS: list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]] = [
    (
        re.compile(r"^Relay shift report: (\S+) shift (\d+)$"),
        lambda m: f"تقرير وردية Relay: {m[1]} وردية {m[2]}",
    ),
    (
        re.compile(r"^Relay daily report: (\S+)$"),
        lambda m: f"تقرير Relay اليومي: {m[1]}",
    ),
    (
        re.compile(r"^Relay daily correction: (\S+)$"),
        lambda m: f"تصحيح تقرير Relay اليومي: {m[1]}",
    ),
    (
        re.compile(r"^Relay shift correction: (\S+) shift (\d+)$"),
        lambda m: f"تصحيح وردية Relay: {m[1]} وردية {m[2]}",
    ),
    (re.compile(r"^SHIFT (\d+)$"), lambda m: f"وردية {m[1]}"),
    (re.compile(r"^SHIFT (\d+) CORRECTED$"), lambda m: f"وردية {m[1]} · اتصححت"),
    (
        re.compile(r"^(.+) \(([+-]?\d+) receipts\)$"),
        lambda m: f"{m[1]} ({m[2]} إيصال)",
    ),
    (
        re.compile(r"^(.+) · Shift (\d+) \((.*) to (.*)\)$"),
        lambda m: f"{m[1]} · وردية {m[2]} (من {m[3]} لحد {m[4]})",
    ),
    (re.compile(r"^Group (\d+)$"), lambda m: f"مجموعة {m[1]}"),
    (
        re.compile(r"^(\w+day) (\d{2}) (\w+) (\d{4})$"),
        lambda m: f"{DAYS.get(m[1], m[1])} {int(m[2])} {MONTHS.get(m[3], m[3])} {m[4]}",
    ),
    (
        re.compile(r"^(.+) to (.+), by when receipts reached each phone$"),
        lambda m: (
            f"من {_clock(m[1])} لحد {_clock(m[2])}، حسب وقت وصول الإيصال للموبايل"
        ),
    ),
    (
        re.compile(r"^Exported (.+) \(Cairo time\)$"),
        lambda m: f"اتصدّر {m[1]} (بتوقيت القاهرة)",
    ),
    (
        re.compile(r"^Images that failed to process: (\d+)$"),
        lambda m: f"صور فشلت قراءتها: {m[1]}",
    ),
    (re.compile(r"^Filters: (.*)$"), lambda m: f"الفلاتر: {m[1]}"),
]


def translate(text: str) -> str:
    """A label in Arabic; anything that is not a known label stays as it is."""
    stripped = text.strip()
    if not stripped:
        return text
    found = AR.get(stripped) or AR_ANY_CASE.get(stripped.casefold())
    if found is None:
        for pattern, build in PATTERNS:
            match = pattern.match(stripped)
            if match:
                found = build(match)
                break
    if found is None:
        return text
    start = text[: len(text) - len(text.lstrip())]
    end = text[len(text.rstrip()) :]
    return start + found + end


def arabic_text(text: str) -> str:
    """The plain-text email: each line, or the label before ": ", in Arabic."""
    lines = []
    for line in text.split("\n"):
        whole = translate(line)
        if whole != line or ": " not in line:
            lines.append(whole)
            continue
        label, value = line.split(": ", 1)
        lines.append(f"{translate(label)}: {value}")
    return "\n".join(lines)


_TEXT_NODE = re.compile(r">([^<>]+)<")


def arabic_html(html: str) -> str:
    """The HTML email in Arabic, laid out right to left."""
    html = _TEXT_NODE.sub(lambda m: ">" + translate(m[1]) + "<", html)
    # Mirror the layout: what sat on the right moves to the left, and back.
    html = (
        html.replace("text-align:right", "text-align:__end")
        .replace("text-align:left", "text-align:right")
        .replace("text-align:__end", "text-align:left")
        .replace("align='right'", "align='__end'")
        .replace("align='left'", "align='right'")
        .replace("align='__end'", "align='left'")
        .replace("padding-right:", "padding-__end:")
        .replace("padding-left:", "padding-right:")
        .replace("padding-__end:", "padding-left:")
        .replace("border-left:", "border-__end:")
        .replace("border-right:", "border-left:")
        .replace("border-__end:", "border-right:")
    )
    return html.replace("<html>", "<html dir='rtl' lang='ar'>", 1).replace(
        "<body style='", "<body dir='rtl' style='direction:rtl;", 1
    )


def arabic_workbook(data: bytes) -> bytes:
    """The Excel file in Arabic: labels, sheet names, right-to-left sheets."""
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(data))
    for sheet in book.worksheets:
        sheet.title = translate(sheet.title)[:31]
        sheet.sheet_view.rightToLeft = True
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and not cell.value.startswith("="):
                    cell.value = translate(cell.value)
    output = BytesIO()
    book.save(output)
    return output.getvalue()
