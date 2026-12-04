"""`qc dev` as a user runs it: a busy port is skipped, the page and the API answer, and one interrupt stops it."""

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


def _start_qc_dev(tmp_path: Path, port: int) -> tuple[subprocess.Popen[str], list[str]]:
    """Start `qc dev` like a user would and wait until it prints that the server is ready."""
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "GOOGLE_API_KEY")}
    env.update({"LLM_PROVIDER": "offline", "DATA_DIR": str(tmp_path / "data"), "PYTHONUNBUFFERED": "1"})
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    lines: list[str] = []
    proc = subprocess.Popen(
        [sys.executable, "-m", "quote_comparator", "dev", "--port", str(port)],
        env=env,
        cwd=tmp_path,  # no .env here; the port comes from the option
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


def test_qc_dev_skips_a_busy_port_serves_the_page_and_stops(tmp_path: Path) -> None:
    busy = _free_run(3)
    port = busy + 1
    url = f"http://127.0.0.1:{port}"
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", busy))
    blocker.listen()  # another program on the preferred port, like CASCADE on 8000
    proc, lines = _start_qc_dev(tmp_path, busy)
    try:
        out = "".join(lines)
        assert f"Port {busy} (api) is already in use; using port {port} instead." in out
        assert f"  Open {url}\n" in out
        assert out.count("http://") == 1, out  # one URL to open, nothing else to choose from

        page = httpx.get(f"{url}/")
        assert page.status_code == 200 and "<title>Quote Comparator</title>" in page.text
        assert httpx.get(f"{url}/static/app.js").status_code == 200
        assert httpx.get(f"{url}/health").json()["status"] == "ok"
        assert httpx.get(f"{url}/docs").status_code == 200

        _interrupt(proc)
        assert proc.wait(timeout=60) == 0, "".join(lines)
    finally:
        if proc.poll() is None:
            proc.kill()
        blocker.close()
    time.sleep(0.5)
    assert "Stopped." in "".join(lines)
    assert _nothing_listens(port), "server still running after Ctrl+C"


def test_killing_qc_dev_outright_also_stops_the_server(tmp_path: Path) -> None:
    # Closing the terminal or killing the process must not leave an orphan holding the port
    port = _free_run(1)
    proc, lines = _start_qc_dev(tmp_path, port)
    assert not _refused(port)
    proc.kill()  # TerminateProcess on Windows, SIGKILL on Linux: no cleanup code runs in qc dev
    proc.wait(timeout=30)
    assert _nothing_listens(port), "orphaned server still listening:\n" + "".join(lines)
