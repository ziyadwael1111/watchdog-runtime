from __future__ import annotations
import asyncio
import os
import re
import sys
from typing import Awaitable, Callable
import uuid

from orchestrator.models import CrashContext

FRAME_RE = re.compile(r'^\s*File "([^"]+)", line (\d+), in (.+)$')
EXC_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Fault|Interrupt)):\s*(.*)$")


class AppWatchdog:
    def __init__(
        self,
        target_dir: str,
        app_module: str,
        port: int,
        on_crash: Callable[[CrashContext], Awaitable[None]],
    ) -> None:
        self.target_dir = os.path.abspath(target_dir)
        self.app_module = app_module
        self.port = port
        self.on_crash = on_crash
        self.process: asyncio.subprocess.Process | None = None
        self.is_healing = False
        self._reader_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "uvicorn",
            self.app_module,
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            cwd=self.target_dir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._reader_task = asyncio.create_task(self._read_stderr())

    async def restart(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
        if self.process is not None and self.process.returncode is None:
            self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                self.process.kill()
                await self.process.wait()
        await self.start()

    async def _read_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        in_tb = False
        tb_lines: list[str] = []

        while True:
            raw = await self.process.stderr.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            print(line, file=sys.stderr)

            if line.startswith("Traceback (most recent call last):"):
                in_tb = True
                tb_lines = [line]
                continue

            if in_tb:
                tb_lines.append(line)
                match = EXC_RE.match(line.strip())
                if match and not line.startswith(" "):
                    in_tb = False
                    if not self.is_healing:
                        crash = self._build_crash_context(
                            tb_lines, match.group(1), match.group(2)
                        )
                        if crash is not None:
                            asyncio.create_task(self.on_crash(crash))
                    tb_lines = []

    def _build_crash_context(
        self, tb_lines: list[str], exc_type: str, exc_msg: str
    ) -> CrashContext | None:
        target_file = "pricing_engine.py"
        line_num = 1

        for line in tb_lines:
            fm = FRAME_RE.match(line)
            if fm:
                file_abs = os.path.abspath(fm.group(1))
                if file_abs.startswith(self.target_dir + os.sep):
                    rel = os.path.relpath(file_abs, self.target_dir)
                    if not rel.startswith("test_"):
                        target_file = rel
                        line_num = int(fm.group(2))

        full_path = os.path.join(self.target_dir, target_file)
        source_code = ""
        if os.path.exists(full_path):
            with open(full_path, "r", encoding="utf-8") as f:
                source_code = f.read()

        return CrashContext(
            crash_id=f"wd-{uuid.uuid4().hex[:8]}",
            file_path=target_file,
            line_number=line_num,
            exception_type=exc_type,
            error_message=exc_msg,
            raw_traceback="\n".join(tb_lines),
            source_code=source_code,
        )