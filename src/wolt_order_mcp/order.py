"""Place an order only when the confirmed total matches the one on screen.

The saved card is whatever Wolt already has on the account. This module never
sees the card number.
"""
from __future__ import annotations

PAY_LABEL = "לביצוע ההזמנה"


class OrderError(Exception):
    pass


def totals_match(quoted: float, confirmed: float) -> bool:
    return abs(round(float(quoted), 2) - round(float(confirmed), 2)) <= 0.05


def shekel_amount(text: str) -> float | None:
    """The payable total on a checkout page, not a random price in the menu."""
    import re

    folded = text.replace(",", "")
    patterns = [
        r"לתשלום\s*₪?\s*(\d+(?:\.\d{1,2})?)",
        r"סה\"כ\s*₪?\s*(\d+(?:\.\d{1,2})?)",
        r"₪\s*(\d+(?:\.\d{1,2})?)\s*(?:לתשלום|סה\"כ)",
        r"Total\s*₪?\s*(\d+(?:\.\d{1,2})?)",
    ]
    found: list[float] = []
    for pattern in patterns:
        found.extend(float(match) for match in re.findall(pattern, folded, flags=re.I))
    if not found:
        return None
    return found[-1]


def decide_pay(page_text: str, confirm_total_ils: float) -> str:
    """Return 'pay' only when the checkout total is the one just confirmed."""
    shown = shekel_amount(page_text)
    if shown is None:
        raise OrderError("the checkout total is not on the page, so nothing was ordered")
    if not totals_match(shown, confirm_total_ils):
        raise OrderError(
            f"not ordering: the page says {shown:.2f} and the confirmation was {confirm_total_ils:.2f}"
        )
    if PAY_LABEL not in page_text:
        raise OrderError("the pay button is not on the page, so nothing was ordered")
    return "pay"
