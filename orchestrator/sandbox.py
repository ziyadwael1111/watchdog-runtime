from __future__ import annotations
import ast
import difflib
import os
import shutil
import subprocess
import sys
import tempfile
import time

from orchestrator.models import CrashContext, PatchProposal, SandboxReport

BLOCKED_MODULES = {"subprocess", "shutil", "socket", "ctypes", "pty"}
BLOCKED_CALLS = {"eval", "exec", "compile", "system", "popen", "remove", "unlink", "rmdir"}


class SandboxVerifier:
    def __init__(self, target_dir: str) -> None:
        self.target_dir = target_dir

    def scan_ast_security(self, code: str) -> str | None:
        try:
            tree = ast.parse(code)
        except SyntaxError as exc:
            return f"SyntaxError in generated code: {exc}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_pkg = alias.name.split(".")[0]
                    if root_pkg in BLOCKED_MODULES:
                        return f"Blocked dangerous module import: '{alias.name}'"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root_pkg = node.module.split(".")[0]
                if root_pkg in BLOCKED_MODULES:
                    return f"Blocked dangerous module import: '{node.module}'"
            elif isinstance(node, ast.Call):
                func_name = ""
                if isinstance(node.func, ast.Name):
                    func_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                if func_name in BLOCKED_CALLS:
                    return f"Blocked dangerous system call: '{func_name}()'"

        return None

    def _make_diff(self, old_code: str, new_code: str, file_path: str) -> str:
        diff_lines = difflib.unified_diff(
            old_code.splitlines(keepends=True),
            new_code.splitlines(keepends=True),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
        )
        return "".join(diff_lines)

    def verify_patch(self, crash: CrashContext, proposal: PatchProposal) -> SandboxReport:
        t0 = time.perf_counter()
        diff_text = self._make_diff(crash.source_code, proposal.patched_code, crash.file_path)

        security_issue = self.scan_ast_security(proposal.patched_code)
        if security_issue:
            return SandboxReport(
                passed=False,
                exit_code=1,
                test_output=f"AST SECURITY FIREWALL BLOCKED EXECUTION: {security_issue}",
                unified_diff=diff_text,
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

        with tempfile.TemporaryDirectory() as tmp_dir:
            sandbox_app_dir = os.path.join(tmp_dir, "target_app")
            shutil.copytree(self.target_dir, sandbox_app_dir)

            patched_file = os.path.join(sandbox_app_dir, crash.file_path)
            with open(patched_file, "w", encoding="utf-8") as f:
                f.write(proposal.patched_code)

            if proposal.regression_test.strip():
                if self.scan_ast_security(proposal.regression_test) is None:
                    test_file = os.path.join(sandbox_app_dir, "test_app.py")
                    with open(test_file, "a", encoding="utf-8") as tf:
                        tf.write("\n\n" + proposal.regression_test.strip() + "\n")

            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pytest", "-q"],
                    cwd=sandbox_app_dir,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                output = (proc.stdout + "\n" + proc.stderr).strip()
                return SandboxReport(
                    passed=(proc.returncode == 0),
                    exit_code=proc.returncode,
                    test_output=output,
                    unified_diff=diff_text,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )
            except subprocess.TimeoutExpired:
                return SandboxReport(
                    passed=False,
                    exit_code=-1,
                    test_output="Sandbox verification timed out after 10 seconds.",
                    unified_diff=diff_text,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )