from __future__ import annotations
import ast
import os
import shutil
import subprocess
import tempfile
import time


class AtomicDeployer:
    def deploy(self, target_dir: str, relative_file: str, new_code: str) -> str:
        target_path = os.path.join(target_dir, relative_file)
        backup_path = f"{target_path}.{int(time.time() * 1000)}.bak"
        if os.path.exists(target_path):
            shutil.copy2(target_path, backup_path)

        fd, tmp_path = tempfile.mkstemp(dir=target_dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(new_code)
            os.replace(tmp_path, target_path)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

        return backup_path

    def evolve_test_suite(self, target_dir: str, regression_test: str) -> int:
        test_file = os.path.join(target_dir, "test_app.py")
        if not os.path.exists(test_file):
            return 0

        with open(test_file, "r", encoding="utf-8") as f:
            existing = f.read()

        cleaned = regression_test.strip()
        if cleaned and "def test_" in cleaned:
            try:
                tree = ast.parse(cleaned)
                func_names = [
                    n.name for n in tree.body if isinstance(n, ast.FunctionDef)
                ]
                if func_names and all(fn not in existing for fn in func_names):
                    with open(test_file, "a", encoding="utf-8") as f:
                        f.write("\n\n" + cleaned + "\n")
                    existing += "\n\n" + cleaned
            except SyntaxError:
                pass

        return existing.count("def test_")

    def record_git_audit(self, target_dir: str, summary: str) -> str:
        repo_root = os.path.abspath(os.path.join(target_dir, ".."))
        try:
            if not os.path.isdir(os.path.join(repo_root, ".git")):
                subprocess.run(["git", "init"], cwd=repo_root, capture_output=True, check=True)
                subprocess.run(
                    ["git", "config", "user.name", "WatchDog Runtime"],
                    cwd=repo_root,
                    capture_output=True,
                )
                subprocess.run(
                    ["git", "config", "user.email", "watchdog@heals.local"],
                    cwd=repo_root,
                    capture_output=True,
                )

            subprocess.run(
                ["git", "add", "target_app/"],
                cwd=repo_root,
                capture_output=True,
            )
            subprocess.run(
                ["git", "commit", "-m", f"fix(watchdog): {summary[:72]}"],
                cwd=repo_root,
                capture_output=True,
            )
            rev = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
            )
            return rev.stdout.strip()
        except Exception:
            return ""

    def rollback(self, backup_path: str, target_path: str) -> None:
        if os.path.exists(backup_path):
            shutil.copy2(backup_path, target_path)