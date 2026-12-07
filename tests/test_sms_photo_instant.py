"""A photo of the customer's bank SMS for an instant transfer ("تم تنفيذ
تحويل لحظي ... بمبلغ 387 جم ... يوم 07-12-2026 الساعة 12:55")."""

from relay.infrastructure.text_recheck import sms_parties, sms_photo

INSTANT = (
    "معاد توجيهها\n"
    "تم تنفيذ تحويل لحظي من حسابكم رقم\n"
    "xxx5185 بمبلغ 387 جم إلى YOUSSEF\n"
    "M****** Y****** M****** رقم مرجعي\n"
    "952516044288 يوم 07-12-2026\n"
    "الساعة 12:55 للمزيد اتصل ب 19888"
)


def test_an_instant_transfer_sms_photo_gives_its_amount_date_and_time() -> None:
    assert sms_photo(INSTANT) == {
        "amount": "387.00",
        "currency": "EGP",
        "date": "2026-12-07",
        "time": "12:55:00",
        "reference_number": "952516044288",
    }
    assert sms_parties(INSTANT)["recipient_name"].startswith("YOUSSEF")


def test_the_account_number_is_not_taken_as_the_amount() -> None:
    found = sms_photo(INSTANT)
    assert found is not None and found["amount"] != "5185.00"
