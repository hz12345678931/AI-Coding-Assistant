import re
import sys
from pathlib import Path
from threading import Event

from subprocess_control import capture_command, python_environment


TEST_TIMEOUT = 30

def run_project_tests(workspace: Path, *, interpreter: Path | None = None,
                      timeout: float = TEST_TIMEOUT, stop: Event | None = None) -> dict:
    python = interpreter or Path(sys.executable)
    command = [str(python), "-X", "utf8", "-m", "unittest", "discover", "-v"]
    result = capture_command(command, workspace, environment=python_environment(python), timeout=timeout, stop=stop)
    timed_out = result["timed_out"]
    exit_code = result["exit_code"]

    counts = re.findall(r"^Ran (\d+) tests? in ", result["stderr"], re.MULTILINE)
    tests_run = int(counts[-1]) if counts else None
    if timed_out:
        summary = f"测试达到 {timeout:g} 秒限时，已停止。"
    elif tests_run == 0:
        summary = "未发现可运行的 unittest 测试。"
    elif exit_code != 0:
        summary = "测试未通过，请查看测试输出。"
    elif tests_run is None:
        summary = "测试进程已结束，输出里缺少测试统计。"
    else:
        summary = "测试进程正常完成。"
    return {
        **result,
        "ok": not timed_out and exit_code == 0 and tests_run is not None and tests_run > 0,
        "tests_run": tests_run,
        "message": summary,
    }
