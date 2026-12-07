from app.services.sanitize import REDACTED, strip_card_data


def test_removes_card_objects_and_fields():
    payload = {
        "reservation": {
            "id": "R1",
            "payment_card": {"number": "4111111111111111", "cvc": "123"},
            "guest": {"name": "Asha", "phone": "+91 98765 43210"},
            "cvv": "999",
        }
    }
    cleaned = strip_card_data(payload)
    assert "payment_card" not in cleaned["reservation"]
    assert "cvv" not in cleaned["reservation"]
    assert cleaned["reservation"]["guest"]["phone"] == "+91 98765 43210"


def test_redacts_card_numbers_hidden_in_free_text():
    cleaned = strip_card_data({"notes": "Guest card 4111 1111 1111 1111 for deposit"})
    assert "4111" not in cleaned["notes"]
    assert REDACTED in cleaned["notes"]


def test_keeps_long_numbers_that_are_not_cards():
    assert strip_card_data({"ref": "1234567890123"}) == {"ref": "1234567890123"}
