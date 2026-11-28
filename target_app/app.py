from __future__ import annotations
import os
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pricing_engine import calculate_checkout, lookup_discount

app = FastAPI()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


@app.get("/")
def home() -> FileResponse:
    return FileResponse(os.path.join(BASE_DIR, "store.html"))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/checkout")
def checkout(total_price: float = 100.0, item_count: int = 2) -> dict[str, float | int]:
    return calculate_checkout(total_price, item_count)


@app.get("/discount")
def discount(code: str = "SAVE10") -> dict[str, int]:
    return lookup_discount(code)