"""`qc dev` as a user runs it: a busy port is skipped, both servers answer, and one interrupt stops both."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from quote_comparator import devserver

pytestmark = pytest.mark.slow


def _free_run(length: int) -> int:
    """A port p such that p .. p+length-1 are all free."""
    for _ in range(50):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            start = int(s.getsockname()[1])
        if start + length < 65536 and all(devserver.port_is_free(p) for p in range(start, start + length)):
            return start
    raise RuntimeError("no free port range")


def _interrupt(proc: subprocess.Popen[str]) -> None:
    """What Ctrl+C does in a terminal (Ctrl+Break is the signal Windows can send to a process group)."""
    if sys.platform == "win32":
        proc.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        proc.send_signal(signal.SIGINT)


def _start_qc_dev(tmp_path: Path, api_port: int, ui_port: int) -> tuple[subprocess.Popen[str], list[str]]:
    """Start `qc dev` like a user would and wait until it prints that both servers are ready."""
    env = {k: v for k, v in os.environ.items() if k not in ("API_URL", "DATABASE_URL", "GOOGLE_API_KEY")}
    env.update({"LLM_PROVIDER": "offline", "DATA_DIR": str(tmp_path / "data"), "PYTHONUNBUFFERED": "1"})
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    lines: list[str] = []
    proc = subprocess.Popen(
        [sys.executable, "-m", "quote_comparator", "dev", "--api-port", str(api_port), "--ui-port", str(ui_port)],
        env=env,
        cwd=tmp_path,  # no .env here; the ports come from the options
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=flags,
    )
    stdout = proc.stdout
    assert stdout is not None
    threading.Thread(target=lambda: lines.extend(iter(stdout.readline, "")), daemon=True).start()
    deadline = time.monotonic() + 180
    while not any("Press Ctrl+C" in line for line in lines):
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            pytest.fail("qc dev did not get ready:\n" + "".join(lines))
        time.sleep(0.5)
    return proc, lines


def _nothing_listens(*ports: int, within_s: float = 15) -> bool:
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        if all(_refused(p) for p in ports):
            return True
        time.sleep(0.5)
    return False


def _refused(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) != 0


def test_qc_dev_starts_both_on_free_ports_and_stops_both(tmp_path: Path) -> None:
    base = _free_run(4)
    busy_api, ui_port = base, base + 2
    api = f"http://127.0.0.1:{busy_api + 1}"
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", busy_api))
    blocker.listen()  # another program on the API's preferred port, like CASCADE on 8000
    proc, lines = _start_qc_dev(tmp_path, busy_api, ui_port)
    try:
        out = "".join(lines)
        assert f"Port {busy_api} (api) is already in use; using port {busy_api + 1} instead." in out
        assert f"UI (open this):  http://127.0.0.1:{ui_port}" in out
        assert f"API docs:        {api}/docs" in out

        assert httpx.get(f"{api}/health").json()["status"] == "ok"
        assert httpx.get(f"{api}/").headers["location"] == "/docs"
        assert httpx.get(f"{api}/", follow_redirects=True).status_code == 200
        assert httpx.get(f"http://127.0.0.1:{ui_port}/_stcore/health").text == "ok"
        assert httpx.get(f"http://127.0.0.1:{ui_port}/").status_code == 200

        _interrupt(proc)
        assert proc.wait(timeout=60) == 0, "".join(lines)
    finally:
        if proc.poll() is None:
            proc.kill()
        blocker.close()
    time.sleep(0.5)
    assert "Stopped." in "".join(lines)
    assert _nothing_listens(busy_api + 1, ui_port), "API or UI still running after Ctrl+C"


def test_killing_qc_dev_outright_also_stops_the_api_and_ui(tmp_path: Path) -> None:
    # Closing the terminal or killing the process must not leave orphans holding the ports
    base = _free_run(2)
    proc, lines = _start_qc_dev(tmp_path, base, base + 1)
    assert not _refused(base) and not _refused(base + 1)
    proc.kill()  # TerminateProcess on Windows, SIGKILL on Linux: no cleanup code runs in qc dev
    proc.wait(timeout=30)
    assert _nothing_listens(base, base + 1), "orphaned API or UI still listening:\n" + "".join(lines)
