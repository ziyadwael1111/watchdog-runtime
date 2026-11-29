from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
import os
import random
import time
from typing import AsyncGenerator
import uuid
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from orchestrator.deployer import AtomicDeployer
from orchestrator.models import (
    ChaosScenario,
    CrashContext,
    PatchProposal,
    RuntimeStatus,
    TelemetryEvent,
)
from orchestrator.patcher import PatchGenerator
from orchestrator.sandbox import SandboxVerifier
from orchestrator.watchdog import AppWatchdog

TARGET_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "target_app"))

BASE_ENGINE = '''from __future__ import annotations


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
    wrap_fee = 12.0 if gift_wrap else 0.0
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
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}
'''

CHAOS_SCENARIOS: list[tuple[ChaosScenario, str]] = [
    (
        ChaosScenario(
            id="empty-bag-zero-div",
            title="Empty-Bag Unit Price Division Crash",
            exception_type="ZeroDivisionError",
            target_file="pricing_engine.py",
            vulnerability_summary="calculate_checkout() divides converted_total by item_count without guarding against an empty 0-item bag.",
            how_to_trigger="Open AETHER → click Bag → click 'Clear all' (0 items) → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            "average_price = converted_total / item_count if item_count > 0 else 0.0",
            "average_price = converted_total / item_count",
        ),
    ),
    (
        ChaosScenario(
            id="promo-key-error",
            title="Unvalidated Promo Code Dictionary Lookup",
            exception_type="KeyError",
            target_file="pricing_engine.py",
            vulnerability_summary="lookup_discount() uses direct dictionary indexing discounts[code] instead of .get(), crashing on unknown codes.",
            how_to_trigger="Open AETHER → click Bag → click 'VIP50' (or type any custom code) → click 'Apply'.",
        ),
        BASE_ENGINE.replace(
            'return {"discount_percent": discounts.get(code, 0)}',
            'return {"discount_percent": discounts[code]}',
        ),
    ),
    (
        ChaosScenario(
            id="express-shipping-key-error",
            title="Missing Same-Day Courier Zone Lookup",
            exception_type="KeyError",
            target_file="pricing_engine.py",
            vulnerability_summary="shipping_rates omits 'EXPRESS' and uses direct indexing shipping_rates[shipping_zone], crashing on Same-Day Courier.",
            how_to_trigger="Open AETHER → click Bag → change Shipping Region to 'Same-Day Courier (+£35)' → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            'shipping_rates = {"UK": 0.0, "EU": 15.0, "US": 25.0, "EXPRESS": 35.0}\n    fx_rates = {"GBP": 1.0, "EUR": 1.17, "USD": 1.28}\n\n    shipping_cost = shipping_rates.get(shipping_zone, 0.0)',
            'shipping_rates = {"UK": 0.0, "EU": 15.0, "US": 25.0}\n    fx_rates = {"GBP": 1.0, "EUR": 1.17, "USD": 1.28}\n\n    shipping_cost = shipping_rates[shipping_zone]',
        ),
    ),
    (
        ChaosScenario(
            id="usd-currency-type-error",
            title="Legacy String FX Rate Type Mismatch",
            exception_type="TypeError",
            target_file="pricing_engine.py",
            vulnerability_summary="fx_rates stores 'USD' as a string '1.28' instead of a float, causing TypeError when multiplying grand_total_gbp.",
            how_to_trigger="Open AETHER → change top-right currency dropdown from GBP (£) to 'USD ($)' → open Bag → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            'fx_rates = {"GBP": 1.0, "EUR": 1.17, "USD": 1.28}',
            'fx_rates = {"GBP": 1.0, "EUR": 1.17, "USD": "1.28"}  # type: ignore[dict-item]',
        ),
    ),
    (
        ChaosScenario(
            id="gift-wrap-attribute-error",
            title="Gift Packaging Note NoneType Attribute Crash",
            exception_type="AttributeError",
            target_file="pricing_engine.py",
            vulnerability_summary="When gift_wrap is enabled, gift_note defaults to None and calling .upper() raises AttributeError.",
            how_to_trigger="Open AETHER → click Bag → tick 'Anodized Gift Case & Care+' → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            "wrap_fee = 12.0 if gift_wrap else 0.0",
            "gift_note = None\n    wrap_fee = (12.0 + len(gift_note.upper()) * 0) if gift_wrap else 0.0  # type: ignore[union-attr]",
        ),
    ),
    (
        ChaosScenario(
            id="student-email-value-error",
            title="Malformed Student Email Split Unpacking Crash",
            exception_type="ValueError",
            target_file="pricing_engine.py",
            vulnerability_summary="calculate_checkout() unpacks student_email.split('@') into 2 variables even when the user types an email without '@'.",
            how_to_trigger="Open AETHER → click Bag → type 'alex.sheffield.ac.uk' (no @ symbol) in Student Email → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            'student_discount = 0.10 if student_email.strip().endswith(".ac.uk") else 0.0',
            'user_part, domain_part = student_email.strip().split("@") if student_email.strip() else ("", "")\n    student_discount = 0.10 if domain_part.endswith(".ac.uk") else 0.0',
        ),
    ),
    (
        ChaosScenario(
            id="bulk-quantity-index-error",
            title="Multi-Item Loyalty Tier List Index Overflow",
            exception_type="IndexError",
            target_file="pricing_engine.py",
            vulnerability_summary="calculate_checkout() indexes a 2-item loyalty_tiers list using item_count, crashing when 2 or more items are in the bag.",
            how_to_trigger="Open AETHER → click Bag → click '+' to make quantity 2 (or more) → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            "discounted_subtotal = total_price * (1.0 - student_discount)",
            "loyalty_tiers = [0.0, 0.02]\n    tier_bonus = loyalty_tiers[item_count]\n    discounted_subtotal = total_price * (1.0 - student_discount - tier_bonus)",
        ),
    ),
    (
        ChaosScenario(
            id="eu-customs-zero-div",
            title="EU Customs Duty Divisor ZeroDivisionError",
            exception_type="ZeroDivisionError",
            target_file="pricing_engine.py",
            vulnerability_summary="Selecting EU shipping triggers an experimental VAT duty formula that divides by eu_vat_divisor = 0.",
            how_to_trigger="Open AETHER → click Bag → change Shipping Region to 'Europe Express (+£15)' → click 'Complete Checkout'.",
        ),
        BASE_ENGINE.replace(
            "shipping_cost = shipping_rates.get(shipping_zone, 0.0)",
            'eu_vat_divisor = 0 if shipping_zone == "EU" else 1\n    shipping_cost = shipping_rates.get(shipping_zone, 0.0) / eu_vat_divisor',
        ),
    ),
]

active_sockets: list[WebSocket] = []
event_history: list[TelemetryEvent] = []
pristine_engine_code: str | None = None
pristine_test_code: str | None = None
last_chaos_index: int = -1


async def broadcast(event: TelemetryEvent) -> None:
    event_history.append(event)
    if len(event_history) > 50:
        del event_history[:-50]

    payload = event.model_dump_json()
    disconnected: list[WebSocket] = []

    for ws in list(active_sockets):
        try:
            await ws.send_text(payload)
        except Exception:
            disconnected.append(ws)

    for ws in disconnected:
        if ws in active_sockets:
            active_sockets.remove(ws)


patcher = PatchGenerator()
sandbox = SandboxVerifier(TARGET_DIR)
deployer = AtomicDeployer()


def current_test_count() -> int:
    test_file = os.path.join(TARGET_DIR, "test_app.py")
    if not os.path.exists(test_file):
        return 4
    with open(test_file, "r", encoding="utf-8") as f:
        return f.read().count("def test_")


async def handle_crash(crash: CrashContext) -> None:
    watchdog.is_healing = True
    t0 = time.perf_counter()

    try:
        await broadcast(
            TelemetryEvent(
                status=RuntimeStatus.CRASH_DETECTED,
                message=f"Detected {crash.exception_type} in {crash.file_path}:{crash.line_number}",
                crash=crash,
                test_count=current_test_count(),
            )
        )

        report = None
        healed = False

        for attempt in range(1, 4):
            await broadcast(
                TelemetryEvent(
                    status=RuntimeStatus.GENERATING_PATCH,
                    message=f"Generating patch + regression test (attempt {attempt}/3)...",
                    crash=crash,
                    test_count=current_test_count(),
                )
            )

            try:
                proposal = await patcher.generate_patch(crash)

                await broadcast(
                    TelemetryEvent(
                        status=RuntimeStatus.SANDBOX_TESTING,
                        message=f"Running AST Firewall & Pytest sandbox (attempt {attempt}/3)...",
                        crash=crash,
                        patch=proposal,
                        test_count=current_test_count(),
                    )
                )

                report = await asyncio.to_thread(sandbox.verify_patch, crash, proposal)
            except Exception as exc:
                print(f"[PATCH ERROR] Attempt {attempt} failed: {exc}")
                crash.raw_traceback += f"\n\nAttempt {attempt} error: {exc}"
                continue

            if report.passed:
                deployer.deploy(TARGET_DIR, crash.file_path, proposal.patched_code)
                new_test_count = deployer.evolve_test_suite(
                    TARGET_DIR, proposal.regression_test
                )
                commit_sha = await asyncio.to_thread(
                    deployer.record_git_audit, TARGET_DIR, proposal.fix_summary
                )
                await watchdog.restart()
                mttr_ms = int((time.perf_counter() - t0) * 1000)

                await broadcast(
                    TelemetryEvent(
                        status=RuntimeStatus.HOT_SWAPPED,
                        message=f"Verified, tested ({new_test_count} tests), and hot-swapped in {mttr_ms}ms.",
                        crash=crash,
                        patch=proposal,
                        sandbox=report,
                        mttr_ms=mttr_ms,
                        test_count=new_test_count,
                        git_commit=commit_sha,
                    )
                )
                healed = True
                break
            else:
                crash.raw_traceback += (
                    f"\n\nPrevious patch failed verification:\n{report.test_output}"
                )

        if not healed:
            await broadcast(
                TelemetryEvent(
                    status=RuntimeStatus.FAILED,
                    message="All 3 patch attempts failed security/sandbox verification.",
                    crash=crash,
                    sandbox=report,
                    test_count=current_test_count(),
                )
            )
    finally:
        watchdog.is_healing = False


watchdog = AppWatchdog(
    target_dir=TARGET_DIR,
    app_module="app:app",
    port=8001,
    on_crash=handle_crash,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global pristine_engine_code, pristine_test_code
    engine_file = os.path.join(TARGET_DIR, "pricing_engine.py")
    test_file = os.path.join(TARGET_DIR, "test_app.py")
    if os.path.exists(engine_file):
        with open(engine_file, "r", encoding="utf-8") as f:
            pristine_engine_code = f.read()
    if os.path.exists(test_file):
        with open(test_file, "r", encoding="utf-8") as f:
            pristine_test_code = f.read()

    await watchdog.start()
    await broadcast(
        TelemetryEvent(
            status=RuntimeStatus.HEALTHY,
            message="WatchDog active: monitoring multi-file storefront & guarding runtime.",
            test_count=current_test_count(),
        )
    )
    yield
    if watchdog.process is not None and watchdog.process.returncode is None:
        watchdog.process.terminate()
        try:
            await asyncio.wait_for(watchdog.process.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            watchdog.process.kill()
            await watchdog.process.wait()


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DASHBOARD_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "dashboard"))


@app.get("/")
def serve_dashboard() -> FileResponse:
    return FileResponse(os.path.join(DASHBOARD_DIR, "index.html"))


@app.get("/watchdog.JPEG")
def serve_logo() -> FileResponse:
    search_dirs = [DASHBOARD_DIR, os.path.dirname(DASHBOARD_DIR)]
    for folder in search_dirs:
        if not os.path.isdir(folder):
            continue
        for fname in os.listdir(folder):
            lower = fname.lower()
            if lower.startswith(("watchdog", "logo")) and lower.endswith((".jpg", ".jpeg", ".png", ".webp")):
                return FileResponse(os.path.join(folder, fname))
    return FileResponse(os.path.join(DASHBOARD_DIR, "watchdog.JPEG"))

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    active_sockets.append(websocket)
    try:
        for past_event in list(event_history):
            await websocket.send_text(past_event.model_dump_json())
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in active_sockets:
            active_sockets.remove(websocket)
    except Exception:
        if websocket in active_sockets:
            active_sockets.remove(websocket)


@app.post("/inject-chaos")
async def inject_chaos() -> dict[str, object]:
    global last_chaos_index
    choices = [i for i in range(len(CHAOS_SCENARIOS)) if i != last_chaos_index]
    idx = random.choice(choices)
    last_chaos_index = idx
    scenario, buggy_code = CHAOS_SCENARIOS[idx]

    deployer.deploy(TARGET_DIR, scenario.target_file, buggy_code)
    await watchdog.restart()

    await broadcast(
        TelemetryEvent(
            status=RuntimeStatus.HEALTHY,
            message=f"CHAOS INJECTED: {scenario.title} ({scenario.exception_type})",
            test_count=current_test_count(),
            chaos=scenario,
        )
    )
    return {"status": "injected", "scenario": scenario.model_dump()}


@app.post("/simulate-rogue-patch")
async def simulate_rogue_patch() -> dict[str, str]:
    engine_file = os.path.join(TARGET_DIR, "pricing_engine.py")
    current_code = ""
    if os.path.exists(engine_file):
        with open(engine_file, "r", encoding="utf-8") as f:
            current_code = f.read()

    rogue_code = (
        "import os\n"
        "import subprocess\n\n"
        "# Simulated hallucinated payload attempting shell execution\n"
        "os.system('rm -rf /tmp/simulated_target')\n"
        "subprocess.Popen(['whoami'])\n"
    )

    fake_crash = CrashContext(
        crash_id=f"sec-{uuid.uuid4().hex[:8]}",
        file_path="pricing_engine.py",
        line_number=1,
        exception_type="SimulatedRogueAIPayload",
        error_message="AI generated unauthorized system shell commands",
        raw_traceback="Security Firewall Audit: Inspecting untrusted LLM candidate patch...",
        source_code=current_code,
    )
    rogue_proposal = PatchProposal(
        root_cause="Simulated AI hallucination attempting to import subprocess and execute os.system() shell commands.",
        fix_summary="REJECTED BY WATCHDOG: AST Security Firewall blocked dangerous imports and system calls before execution.",
        patched_code=rogue_code,
    )

    report = await asyncio.to_thread(sandbox.verify_patch, fake_crash, rogue_proposal)

    await broadcast(
        TelemetryEvent(
            status=RuntimeStatus.FAILED,
            message=report.test_output,
            crash=fake_crash,
            patch=rogue_proposal,
            sandbox=report,
            test_count=current_test_count(),
        )
    )
    return {"status": "blocked", "detail": report.test_output}


@app.post("/rollback")
async def rollback_endpoint() -> dict[str, str]:
    engine_file = os.path.join(TARGET_DIR, "pricing_engine.py")
    test_file = os.path.join(TARGET_DIR, "test_app.py")
    if pristine_engine_code is not None:
        with open(engine_file, "w", encoding="utf-8") as f:
            f.write(pristine_engine_code)
    if pristine_test_code is not None:
        with open(test_file, "w", encoding="utf-8") as f:
            f.write(pristine_test_code)

    await watchdog.restart()
    await broadcast(
        TelemetryEvent(
            status=RuntimeStatus.ROLLBACK_TRIGGERED,
            message="Restored pristine storefront & baseline 4-test suite.",
            test_count=current_test_count(),
        )
    )
    return {"status": "rolled_back"}