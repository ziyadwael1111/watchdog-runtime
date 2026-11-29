from __future__ import annotations
import asyncio
import os
from pathlib import Path
import re

from google import genai
from google.genai import types

from orchestrator.models import CrashContext, PatchProposal


def _load_env_key() -> str:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.getenv("GEMINI_API_KEY", "")


class PatchGenerator:
    def __init__(self, api_key: str | None = None, model: str = "gemini-3.5-flash-lite") -> None:
        resolved_key = api_key or _load_env_key()
        self.client = genai.Client(api_key=resolved_key)
        self.models = [model, "gemini-3.8-flash", "gemini-3.5-flash-lite"]

    async def generate_patch(self, crash: CrashContext) -> PatchProposal:
        prompt = (
            "Fix ONLY the Python runtime crash below in the target module. "
            "Preserve all existing function names, parameters, and return types. "
            "Return the complete runnable Python file in `patched_code`.\n"
            "ALSO write ONE standalone pytest regression test function in `regression_test` "
            "(named `def test_regression_<short_name>() -> None:`) using `client.get(...)` "
            "against ONLY these existing FastAPI routes: "
            "`GET /checkout?total_price=<float>&item_count=<int>` or "
            "`GET /discount?code=<str>`, asserting `res.status_code == 200`.\n\n"
            f"Exception: {crash.exception_type}: {crash.error_message}\n"
            f"Line {crash.line_number} in {crash.file_path}\n\n"
            f"Traceback:\n{crash.raw_traceback}\n\n"
            f"Source Code ({crash.file_path}):\n{crash.source_code}"
        )

        last_error = ""
        for candidate_model in self.models:
            try:
                response = await asyncio.wait_for(
                    self.client.aio.models.generate_content(
                        model=candidate_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=types.Schema(
                                type=types.Type.OBJECT,
                                properties={
                                    "root_cause": types.Schema(type=types.Type.STRING),
                                    "fix_summary": types.Schema(type=types.Type.STRING),
                                    "patched_code": types.Schema(type=types.Type.STRING),
                                    "regression_test": types.Schema(type=types.Type.STRING),
                                },
                                required=[
                                    "root_cause",
                                    "fix_summary",
                                    "patched_code",
                                    "regression_test",
                                ],
                            ),
                            temperature=0.1,
                        ),
                    ),
                    timeout=25.0,
                )
                raw_text = response.text or ""
                proposal = PatchProposal.model_validate_json(raw_text)

                proposal.patched_code = self._strip_fences(proposal.patched_code)
                proposal.regression_test = self._strip_fences(proposal.regression_test)
                return proposal
            except Exception as exc:
                last_error = f"{candidate_model}: {type(exc).__name__} {exc}"
                print(f"[MODEL RETRY] {last_error}")
                await asyncio.sleep(1.0)

        raise RuntimeError(f"All fallback models failed. Last: {last_error}")

    @staticmethod
    def _strip_fences(code: str) -> str:
        cleaned = re.sub(r"^```(?:python)?\s*\n?", "", code.strip())
        return re.sub(r"\n?```\s*$", "", cleaned)