"""Removes payment card data from OTA payloads before anything is stored or logged.

Keeping card numbers out of the database and logs keeps the platform out of PCI DSS
scope. Card objects are dropped by key name, and any remaining digit run that looks
like a card number (13-19 digits passing the Luhn check) is redacted.
"""

import re
from typing import Any

_CARD_KEY = re.compile(r"card|cvc|cvv|security_code|^pan$", re.IGNORECASE)
_PAN_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
REDACTED = "[redacted]"


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _redact_pans(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return REDACTED if _luhn_ok(digits) else match.group(0)

    return _PAN_CANDIDATE.sub(replace, text)


def strip_card_data(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: strip_card_data(v) for k, v in value.items() if not _CARD_KEY.search(str(k))}
    if isinstance(value, list):
        return [strip_card_data(v) for v in value]
    if isinstance(value, str):
        return _redact_pans(value)
    return value
