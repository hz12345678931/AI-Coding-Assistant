import codecs
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from io import IncrementalNewlineDecoder
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from subprocess_control import managed_process, python_environment


def python_interpreters(workspace: Path) -> dict[str, Path]:
    executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    candidates = [
        (f"项目 {name}", workspace / name / executable) for name in (".venv", "venv", "env")
    ]
    for variable, label, relative in (
        ("VIRTUAL_ENV", "已激活的虚拟环境", executable),
        ("CONDA_PREFIX", "已激活的 Conda 环境", "python.exe" if os.name == "nt" else "bin/python"),
    ):
        if prefix := os.environ.get(variable):
            candidates.append((label, Path(prefix) / relative))
    if system_python := shutil.which("python") or shutil.which("python3"):
        path = Path(system_python)
        if "windowsapps" not in {part.casefold() for part in path.parts}:
            candidates.append(("系统 Python", path))
    candidates.append(("应用的 Python", Path(sys.executable)))

    options = {}
    for label, path in candidates:
        if path.is_file() and path not in options.values():
            options[label] = path
    return options


def run_python_file(
    interpreter: Path, script: Path, workspace: Path, output: Callable[[str], None], stop: Event, *,
    error_output: Callable[[str], None] | None = None,
) -> int:
    if stop.is_set():
        return 0
    utf8_decoder = codecs.getincrementaldecoder("utf-8")
    # Poll independent captures so a quiet stream never delays the other stream or cancellation.
    with TemporaryDirectory(prefix="assistant-python-") as temporary:
        stdout = Path(temporary) / "stdout.log"
        stderr = Path(temporary) / "stderr.log"
        with (
            stdout.open("wb") as stdout_writer, stdout.open("rb") as stdout_reader,
            stderr.open("wb") as stderr_writer, stderr.open("rb") as stderr_reader,
            managed_process(
                [str(interpreter), "-u", str(script)], cwd=workspace, env=python_environment(interpreter),
                stdin=subprocess.DEVNULL, stdout=stdout_writer,
                stderr=stderr_writer if error_output is not None else subprocess.STDOUT,
            ) as (process, cancel),
        ):
            streams = [(stdout_reader, output, IncrementalNewlineDecoder(utf8_decoder(errors="replace"), True))]
            if error_output is not None:
                streams.append(
                    (stderr_reader, error_output, IncrementalNewlineDecoder(utf8_decoder(errors="replace"), True))
                )
            while process.poll() is None:
                if stop.is_set():
                    cancel()
                    break
                for reader, emit, decoder in streams:
                    if chunk := reader.read(16_384):
                        if text := decoder.decode(chunk):
                            emit(text)
                stop.wait(0.04)

            # The live output may lag behind a very chatty script. Keep each final capture bounded.
            for reader, emit, decoder in streams:
                position = reader.tell()
                end = reader.seek(0, os.SEEK_END)
                if end - position > 131_072:
                    position = end - 131_072
                    emit("\n[已省略过长的运行输出]\n")
                    decoder.reset()
                reader.seek(position)
                if text := decoder.decode(reader.read(max(0, end - position)), final=True):
                    emit(text)
            return process.wait()
