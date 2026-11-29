from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
import os
import random
import time
from typing import AsyncGenerator
import uuid

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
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

CHAOS_SCENARIOS: list[tuple[ChaosScenario, str]] = [
    (
        ChaosScenario(
            id="empty-bag-div",
            title="Empty-Bag Average Price Division Crash",
            exception_type="ZeroDivisionError",
            target_file="pricing_engine.py",
            vulnerability_summary="calculate_checkout() divides total_price by item_count without checking if item_count == 0.",
            how_to_trigger="Open AETHER → click Bag → click 'Clear all' (0 items) → click 'Complete Checkout'.",
        ),
        '''from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    average_price = total_price / item_count
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}
''',
    ),
    (
        ChaosScenario(
            id="promo-key-error",
            title="Unvalidated Promo Code Dictionary Lookup",
            exception_type="KeyError",
            target_file="pricing_engine.py",
            vulnerability_summary="lookup_discount() uses direct bracket indexing discounts[code] instead of safe .get(), crashing on unknown codes.",
            how_to_trigger="Open AETHER → click Bag → click 'VIP50' (or type any unknown promo code) → click 'Apply'.",
        ),
        '''from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    average_price = total_price / item_count if item_count > 0 else 0.0
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts[code]}
''',
    ),
    (
        ChaosScenario(
            id="tier-index-overflow",
            title="High-Value Order Bulk Tier Index Overflow",
            exception_type="IndexError",
            target_file="pricing_engine.py",
            vulnerability_summary="calculate_checkout() looks up a bulk discount tier by index int(total_price // 150) on a 2-element list, crashing on orders £300+.",
            how_to_trigger="Open AETHER → add a second Studio Monitor (£480 total) → open Bag → click 'Complete Checkout'.",
        ),
        '''from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    tiers = [0, 5]
    tier_idx = int(total_price // 150)
    bonus = tiers[tier_idx]
    effective_total = max(0.0, total_price - bonus)
    average_price = effective_total / item_count if item_count > 0 else 0.0
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}
''',
    ),
    (
        ChaosScenario(
            id="promo-type-mismatch",
            title="Legacy String Promo Rate Type Mismatch",
            exception_type="TypeError",
            target_file="pricing_engine.py",
            vulnerability_summary="lookup_discount() stores SAVE10 as a string '10%' and attempts arithmetic subtraction on it, raising TypeError.",
            how_to_trigger="Open AETHER → click Bag → click 'SAVE10' → click 'Apply'.",
        ),
        '''from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    average_price = total_price / item_count if item_count > 0 else 0.0
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    discounts: dict[str, object] = {"SAVE10": "10", "SAVE20": 20}
    raw = discounts.get(code, 0)
    pct = 100 - (100 - raw)  # type: ignore[operator]
    return {"discount_percent": int(pct)}
''',
    ),
    (
        ChaosScenario(
            id="vip-legacy-value-error",
            title="Deprecated VIP50 Token Unhandled ValueError",
            exception_type="ValueError",
            target_file="pricing_engine.py",
            vulnerability_summary="lookup_discount() raises an unhandled ValueError when legacy VIP50 tokens are submitted instead of degrading gracefully.",
            how_to_trigger="Open AETHER → click Bag → click 'VIP50' → click 'Apply'.",
        ),
        '''from __future__ import annotations


def calculate_checkout(total_price: float, item_count: int) -> dict[str, float | int]:
    average_price = total_price / item_count if item_count > 0 else 0.0
    return {"average_price": average_price, "item_count": item_count}


def lookup_discount(code: str) -> dict[str, int]:
    if code == "VIP50":
        raise ValueError("Legacy VIP50 campaign token is deprecated in v2 billing")
    discounts = {"SAVE10": 10, "SAVE20": 20}
    return {"discount_percent": discounts.get(code, 0)}
''',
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