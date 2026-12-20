import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from threading import Event
from typing import BinaryIO, TypedDict


PROCESS_OPTIONS = (
    {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    if os.name == "nt"
    else {"start_new_session": True}
)
OUTPUT_LIMIT = 8_192

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class JobAccounting(ctypes.Structure):
        _fields_ = [
            ("total_user_time", ctypes.c_longlong), ("total_kernel_time", ctypes.c_longlong),
            ("period_user_time", ctypes.c_longlong), ("period_kernel_time", ctypes.c_longlong),
            ("page_faults", wintypes.DWORD), ("total_processes", wintypes.DWORD),
            ("active_processes", wintypes.DWORD), ("terminated_processes", wintypes.DWORD),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateJobObject.restype = wintypes.BOOL
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                wintypes.DWORD, wintypes.LPDWORD]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL


class CommandResult(TypedDict):
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    output_truncated: bool


def python_environment(interpreter: Path | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("DEEPSEEK_API_KEY", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONIOENCODING"] = "utf-8"
    if interpreter is not None:
        folder = interpreter.parent
        path_entries = [str(folder)]
        if (folder / "conda-meta").is_dir():
            path_entries.extend(str(folder / relative) for relative in ("Library/bin", "Scripts"))
        environment["PATH"] = os.pathsep.join([*path_entries, environment.get("PATH", "")])
    return environment


def capture_command(command: list[str], workspace: Path, *, environment: dict[str, str],
                    timeout: float, stop: Event | None = None) -> CommandResult:
    if stop is not None and stop.is_set():
        raise CancelledError
    with TemporaryFile() as stdout_file, TemporaryFile() as stderr_file:
        with managed_process(
            command, cwd=workspace, env=environment, stdin=subprocess.DEVNULL,
            stdout=stdout_file, stderr=stderr_file,
        ) as (process, cancel):
            deadline = time.monotonic() + timeout
            timed_out = False
            while process.poll() is None:
                if stop is not None and stop.is_set():
                    raise CancelledError
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    cancel()
                    break
                delay = min(remaining, 0.05)
                if stop is None:
                    time.sleep(delay)
                else:
                    stop.wait(delay)

        stdout, stdout_truncated = _read_output_tail(stdout_file)
        stderr, stderr_truncated = _read_output_tail(stderr_file)
    return {
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "stdout": stdout,
        "stderr": stderr,
        "output_truncated": stdout_truncated or stderr_truncated,
    }


def _read_output_tail(stream: BinaryIO) -> tuple[str, bool]:
    size = stream.seek(0, os.SEEK_END)
    stream.seek(max(0, size - OUTPUT_LIMIT))
    return stream.read(OUTPUT_LIMIT).decode("utf-8", errors="replace"), size > OUTPUT_LIMIT


@contextmanager
def managed_process(command: list[str], **options) -> Iterator[tuple[subprocess.Popen, Callable[[], None]]]:
    job = None
    if os.name == "nt":
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
    try:
        with subprocess.Popen(command, **options, **PROCESS_OPTIONS) as process:
            if job and not kernel.AssignProcessToJobObject(job, int(process._handle)):
                error = ctypes.get_last_error()
                if process.poll() is None:
                    process.kill()
                    raise ctypes.WinError(error)

            cancelled = False

            def cancel() -> None:
                nonlocal cancelled
                if cancelled:
                    return
                if job:
                    _terminate_job(job)
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                cancelled = True

            try:
                yield process, cancel
            finally:
                cancel()
    finally:
        if job:
            kernel.CloseHandle(job)


def _terminate_job(job: int) -> None:
    if not kernel.TerminateJobObject(job, 1):
        raise ctypes.WinError(ctypes.get_last_error())
    accounting = JobAccounting()
    basic_accounting = 1  # JobObjectBasicAccountingInformation
    deadline = time.monotonic() + 2
    while kernel.QueryInformationJobObject(job, basic_accounting, ctypes.byref(accounting),
                                           ctypes.sizeof(accounting), None) and accounting.active_processes:
        if time.monotonic() >= deadline:
            break
        time.sleep(0.01)
