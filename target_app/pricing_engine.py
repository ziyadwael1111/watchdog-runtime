from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    tiers = [0, 5]
    tier_idx = min(int(total_price // 150), len(tiers) - 1)
    bonus = tiers[tier_idx]
    effective_total = max(0.0, total_price - bonus)
    average_price = effective_total / item_count if item_count > 0 else 0.0
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}