from __future__ import annotations
from enum import Enum
from pydantic import BaseModel, Field


class RuntimeStatus(str, Enum):
    HEALTHY = "HEALTHY"
    CRASH_DETECTED = "CRASH_DETECTED"
    GENERATING_PATCH = "GENERATING_PATCH"
    SANDBOX_TESTING = "SANDBOX_TESTING"
    HOT_SWAPPED = "HOT_SWAPPED"
    FAILED = "FAILED"
    ROLLBACK_TRIGGERED = "ROLLBACK_TRIGGERED"


class CrashContext(BaseModel):
    crash_id: str
    file_path: str
    line_number: int
    exception_type: str
    error_message: str
    raw_traceback: str
    source_code: str


class PatchProposal(BaseModel):
    root_cause: str
    fix_summary: str
    patched_code: str
    regression_test: str = ""


class SandboxReport(BaseModel):
    passed: bool
    exit_code: int
    test_output: str
    unified_diff: str
    duration_ms: int


class ChaosScenario(BaseModel):
    id: str
    title: str
    exception_type: str
    target_file: str
    vulnerability_summary: str
    how_to_trigger: str


class TelemetryEvent(BaseModel):
    status: RuntimeStatus
    message: str
    crash: CrashContext | None = None
    patch: PatchProposal | None = None
    sandbox: SandboxReport | None = None
    mttr_ms: int | None = None
    test_count: int = 4
    git_commit: str = ""
    chaos: ChaosScenario | None = None