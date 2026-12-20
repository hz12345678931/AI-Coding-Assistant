import os
import sys
from base64 import b64encode
from pathlib import Path
from threading import Event

from subprocess_control import CommandResult, capture_command, python_environment


SHELL_TIMEOUT = 30
MAX_SHELL_TIMEOUT = 120
MAX_COMMAND_LENGTH = 4_000
SHELL_NAME = "PowerShell" if os.name == "nt" else "Bash"


def run_project_command(workspace: Path, command: str, *, timeout: int,
                        interpreter: Path | None = None, stop: Event | None = None) -> CommandResult:
    python = interpreter or Path(sys.executable)
    environment = python_environment(python)
    if os.name == "nt":
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        python_path = str(python).replace("'", "''")
        # PowerShell's CLI normally maps any failing native exit code to 1.
        script = (
            "$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n"
            "$ProgressPreference = 'SilentlyContinue'\n"
            f"Set-Alias -Name python -Value '{python_path}'\n"
            "$global:LASTEXITCODE = 0\n"
            f"{command}\n"
            "if ($?) { exit 0 }\n"
            "if ($global:LASTEXITCODE -ne 0) { exit $global:LASTEXITCODE }\n"
            "exit 1\n"
        )
        encoded = b64encode(script.encode("utf-16le")).decode("ascii")
        bootstrap = (
            "& ([ScriptBlock]::Create([Text.Encoding]::Unicode.GetString("
            f"[Convert]::FromBase64String('{encoded}')))); exit $LASTEXITCODE"
        )
        arguments = [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", bootstrap]
    else:
        environment["ASSISTANT_PYTHON"] = str(python)
        arguments = ["/bin/bash", "-c", 'python() { "$ASSISTANT_PYTHON" "$@"; }\n' + command]

    return capture_command(
        arguments, workspace, environment=environment,
        timeout=timeout, stop=stop,
    )
