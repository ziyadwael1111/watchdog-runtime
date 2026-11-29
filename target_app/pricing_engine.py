from __future__ import annotations


def calculate_checkout(
    total_price: float,
    item_count: int,
    shipping_zone: str = "UK",
    currency: str = "GBP",
    gift_wrap: bool = False,
    student_email: str = "",
) -> dict[str, float | int | str]:
    shipping_rates = {"UK": 0.0, "EU": 15.0, "US": 25.0, "EXPRESS": 35.0}
    fx_rates = {"GBP": 1.0, "EUR": 1.17, "USD": 1.28}

    shipping_cost = shipping_rates.get(shipping_zone, 0.0)
    
    def gift_wrap_packaging():
        wrap_fee = 0.0
        if gift_wrap:
            wrap_fee = 12.0
        return wrap_fee

    wrap_fee = gift_wrap_packaging()
    student_discount = 0.10 if student_email.strip().endswith(".ac.uk") else 0.0

    discounted_subtotal = total_price * (1.0 - student_discount)
    grand_total_gbp = discounted_subtotal + shipping_cost + wrap_fee
    converted_total = grand_total_gbp * fx_rates.get(currency, 1.0)
    average_price = converted_total / item_count if item_count > 0 else 0.0

    return {
        "average_price": round(average_price, 2),
        "final_total": round(converted_total, 2),
        "item_count": item_count,
        "currency": currency,
    }


def lookup_discount(code: str) -> dict[str, int]:
    discounts = {"SAVE10": 10, "SAVE20": 20, "VIP50": 50}
    return {"discount_percent": discounts.get(code, 0)}