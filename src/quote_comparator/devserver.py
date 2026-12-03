"""`qc dev`: run the API and the Streamlit UI together on this machine, on free ports, and stop both together.

Everything binds to 127.0.0.1 and the UI is given the API's exact 127.0.0.1 URL. On Windows, `localhost` can
resolve to ::1 first, and WSL forwards its own services to localhost, so a "localhost" URL can reach a different
program than the one started here.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

import httpx

HOST = "127.0.0.1"
MAX_PORT_TRIES = 50
UI_SCRIPT = Path(__file__).resolve().parents[2] / "ui" / "app.py"  # source checkout (uv sync installs editable)


class DevServerError(RuntimeError):
    pass


def port_is_free(port: int, host: str = HOST) -> bool:
    """True if nothing listens on host:port and we could bind it.

    Both checks are needed on Windows: binding 127.0.0.1:p can succeed even while another program listens on
    0.0.0.0:p (or a WSL relay listens there), and then requests would still reach that other program.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        if probe.connect_ex((host, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: fail if anyone else has the port, like Linux does
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def choose_port(
    preferred: int,
    name: str,
    *,
    avoid: Sequence[int] = (),
    is_free: Callable[[int], bool] = port_is_free,
    say: Callable[[str], None] = print,
) -> int:
    """The preferred port if free, else the next free one (saying which port was busy and what is used instead)."""
    for port in range(preferred, min(preferred + MAX_PORT_TRIES, 65536)):
        if port in avoid:
            continue
        if is_free(port):
            if port != preferred:
                say(f"Port {preferred} ({name}) is already in use; using port {port} instead.")
            return port
    raise DevServerError(
        f"No free port for the {name} between {preferred} and {preferred + MAX_PORT_TRIES - 1}. "
        f"Set {name.upper()}_PORT in .env to a free port."
    )


def wait_until_ready(
    url: str, proc: subprocess.Popen[bytes], name: str, timeout_s: float, *, expect_text: str | None = None
) -> None:
    """Poll url until it answers 200 (and contains expect_text), the process exits, or the timeout passes."""
    deadline = time.monotonic() + timeout_s
    last_error = "no answer yet"
    while time.monotonic() < deadline:
        code = proc.poll()
        if code is not None:
            raise DevServerError(f"The {name} exited with code {code} before it was ready (see its output above).")
        try:
            r = httpx.get(url, timeout=2)
            if r.status_code == 200 and (expect_text is None or expect_text in r.text):
                return
            last_error = f"HTTP {r.status_code}"
        except httpx.HTTPError as exc:
            last_error = type(exc).__name__
        time.sleep(0.25)
    raise DevServerError(f"The {name} did not answer at {url} within {timeout_s:.0f} s ({last_error}).")


def stop(procs: Sequence[subprocess.Popen[bytes]], grace_s: float = 10) -> None:
    """Ask each process to stop, then kill whatever is still running after grace_s."""
    for p in procs:
        if p.poll() is None:
            with contextlib.suppress(OSError):
                p.terminate()  # SIGTERM on Linux; TerminateProcess on Windows
    deadline = time.monotonic() + grace_s
    for p in procs:
        try:
            p.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=5)


def _kill_children_with_this_process() -> None:
    """Windows: if `qc dev` is killed outright (closed terminal, Task Manager), take the API and UI with it.

    This process joins a job object that kills all its processes when its last handle closes, which happens when
    this process ends however it ends. Children (and the venv launcher's real interpreter) join the job when they
    start, so there is no window in which one could escape. Ctrl+C still stops them gracefully via stop().
    """
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    class _Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)  # noqa: B009 - WinDLL exists on Windows only
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE  # the pseudo-handle -1: needs HANDLE argtypes below
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    try:
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = _Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        extended_limit_information = 9
        if kernel32.SetInformationJobObject(job, extended_limit_information, ctypes.byref(info), ctypes.sizeof(info)):
            # The handle is deliberately never closed: closing it is what kills the job, at process exit.
            kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
    except (OSError, ctypes.ArgumentError):  # best effort: without it, Ctrl+C still stops both
        return


def _die_with_parent() -> None:  # pragma: no cover - runs in the child, Linux only
    """Linux: the child gets SIGTERM when `qc dev` dies, however it dies."""
    import ctypes

    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    libc.prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


def _popen(args: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
    preexec = _die_with_parent if sys.platform.startswith("linux") else None
    return subprocess.Popen(args, env=env, preexec_fn=preexec)


@contextlib.contextmanager
def _interrupts_raise() -> Iterator[None]:
    """Turn SIGTERM and Windows' Ctrl+Break into KeyboardInterrupt, so every way of stopping runs the cleanup."""

    def _raise(signum: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    names = ["SIGTERM", "SIGBREAK"]
    previous = {}
    for n in names:
        sig = getattr(signal, n, None)
        if sig is not None:
            with contextlib.suppress(ValueError):  # only the main thread may set handlers
                previous[sig] = signal.signal(sig, _raise)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


@dataclass(frozen=True)
class DevPorts:
    api: int
    ui: int

    @property
    def api_url(self) -> str:
        return f"http://{HOST}:{self.api}"

    @property
    def ui_url(self) -> str:
        return f"http://{HOST}:{self.ui}"


def child_env(ports: DevPorts, base: Mapping[str, str]) -> dict[str, str]:
    """Environment for the API and the UI. The ports and URL are always ours; the defaults below yield to the user's."""
    env = {**base, "API_URL": ports.api_url, "API_PORT": str(ports.api), "UI_PORT": str(ports.ui)}
    # OpenBLAS (via numpy/pandas) reserves a buffer per CPU thread at import. On a laptop with little free memory
    # that alone made the API exit at startup ("OpenBLAS error: Memory allocation still failed"). The app does
    # almost no numeric work, so one thread costs nothing.
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    # The API logs every request at INFO; in a terminal that buries the URLs and real problems. Warnings still show.
    env.setdefault("LOG_LEVEL", "WARNING")
    return env


def run_dev(
    api_port: int,
    ui_port: int,
    *,
    say: Callable[[str], None] = print,
    ready_timeout_s: float = 120,
    ui_script: Path = UI_SCRIPT,
) -> int:
    """Start the API, wait for /health, start the UI, wait for it, then run until Ctrl+C or a child exits."""
    if not ui_script.is_file():
        raise DevServerError(f"UI not found at {ui_script}. Run `qc dev` from a source checkout of the project.")
    try:
        import streamlit  # noqa: F401
    except ImportError as exc:
        raise DevServerError("Streamlit is not installed. Run: uv sync --all-extras") from exc

    api = choose_port(api_port, "api", say=say)
    ui = choose_port(ui_port, "ui", avoid=[api], say=say)
    ports = DevPorts(api, ui)
    env = child_env(ports, os.environ)
    procs: list[subprocess.Popen[bytes]] = []
    _kill_children_with_this_process()
    with _interrupts_raise():
        try:
            say(f"Starting the API on {ports.api_url} ...")
            # sys.executable is the project environment's Python, the same one running this command.
            procs.append(
                _popen(
                    [sys.executable, "-m", "uvicorn", "quote_comparator.api.main:app"]
                    + ["--host", HOST, "--port", str(api), "--log-level", "warning"],
                    env,
                )
            )
            wait_until_ready(f"{ports.api_url}/health", procs[0], "API", ready_timeout_s, expect_text='"ok"')
            say(f"Starting the UI on {ports.ui_url} ...")
            procs.append(
                _popen(
                    [sys.executable, "-m", "streamlit", "run", str(ui_script)]
                    + ["--server.address", HOST, "--server.port", str(ui), "--server.headless", "true"]
                    + ["--browser.gatherUsageStats", "false", "--logger.level", "warning"],
                    env,
                )
            )
            wait_until_ready(f"{ports.ui_url}/_stcore/health", procs[1], "UI", ready_timeout_s, expect_text="ok")
            say("")
            say(f"  UI (open this):  {ports.ui_url}")
            say(f"  API docs:        {ports.api_url}/docs")
            say(f"  API health:      {ports.api_url}/health")
            say("")
            say("Press Ctrl+C to stop both.")
            while all(p.poll() is None for p in procs):
                time.sleep(0.5)
            gone = next(p for p in procs if p.poll() is not None)
            say(f"The {'API' if gone is procs[0] else 'UI'} stopped (exit code {gone.returncode}); stopping the rest.")
            return 1
        except KeyboardInterrupt:
            say("Stopping the API and the UI ...")
            return 0
        finally:
            stop(procs)
            if procs:
                say("Stopped.")
