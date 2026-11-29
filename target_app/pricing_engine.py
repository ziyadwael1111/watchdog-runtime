from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    if item_count == 0:
        average_price = 0.0
    else:
        average_price = total_price / item_count
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}