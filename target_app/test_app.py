from __future__ import annotations
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from app import app

client = TestClient(app)


def test_health() -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_checkout_normal() -> None:
    res = client.get("/checkout?total_price=100&item_count=2")
    assert res.status_code == 200
    assert res.json()["average_price"] == 50.0


def test_discount_save10() -> None:
    res = client.get("/discount?code=SAVE10")
    assert res.status_code == 200
    assert res.json()["discount_percent"] == 10


def test_discount_save20() -> None:
    res = client.get("/discount?code=SAVE20")
    assert res.status_code == 200
    assert res.json()["discount_percent"] == 20

def test_regression_discount_string_conversion() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/discount?code=SAVE10")
    assert res.status_code == 200


def test_regression_zero_item_count() -> None:
    res = client.get("/checkout?total_price=0.0&item_count=0")
    assert res.status_code == 200


def test_regression_vip50_discount() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/discount?code=VIP50")
    assert res.status_code == 200


def test_regression_pricing_tier_index() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?total_price=1000.0&item_count=5")
    assert res.status_code == 200


def test_regression_checkout_zero_items() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?total_price=0.0&item_count=0")
    assert res.status_code == 200


def test_regression_lookup_discount() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/discount?code=SAVE10")
    assert res.status_code == 200


def test_regression_discount_key_error() -> None:
    res = client.get("/discount?code=VIP50")
    assert res.status_code == 200


def test_regression_discount_unknown() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/discount?code=VZO")
    assert res.status_code == 200


def test_regression_discount_keyerror() -> None:
    res = client.get("/discount?code=VZO")
    assert res.status_code == 200


def test_regression_checkout_and_discount() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?total_price=100.0&item_count=2&shipping_zone=UK&currency=GBP&gift_wrap=false&student_email=test@ic.ac.uk")
    assert res.status_code == 200
    res2 = client.get("/discount?code=SAVE10")
    assert res2.status_code == 200


def test_regression_discount_and_checkout() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res1 = client.get("/discount?code=SAVE10")
    assert res1.status_code == 200
    assert res1.json()["discount_percent"] == 10
    res2 = client.get("/checkout?total_price=100&item_count=2")
    assert res2.status_code == 200


def test_regression_shipping_zone_eu() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?shipping_zone=EU")
    assert res.status_code == 200


def test_regression_student_discount_and_safety() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?total_price=100&item_count=2&student_email=test@ox.ac.uk")
    assert res.status_code == 200


def test_regression_zero_division_and_key_error() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?total_price=100&item_count=0")
    assert res.status_code == 200
    res2 = client.get("/discount?code=VIP50")
    assert res2.status_code == 200


def test_regression_overflow_fix() -> None:
    from fastapi.testclient import TestClient
    from app import app
    client = TestClient(app)
    res = client.get("/checkout?total_price=100&item_count=2&gift_wrap=true")
    assert res.status_code == 200


def test_regression_high_item_count() -> None:
    res = client.get("/checkout?total_price=100&item_count=5")
    assert res.status_code == 200
