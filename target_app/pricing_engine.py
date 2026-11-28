from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    average_price = total_price / item_count if item_count > 0 else 0.0
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    if code == "VIP50":
        return {"discount_percent": 50}
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}