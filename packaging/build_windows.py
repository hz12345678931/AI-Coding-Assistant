import os
import platform
import subprocess
import sys
import sysconfig
from importlib.metadata import distribution
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.utils import canonicalize_name


PROJECT = Path(__file__).resolve().parents[1]
BUNDLE_NAME = "ai-coding-assistant-windows-x64"
APP_FILES = (
    "agent.py",
    "app.py",
    "assistant_reply.py",
    "backend.py",
    "deepseek.py",
    "desktop.py",
    "desktop_theme.py",
    "file_edit.py",
    "mcp_time.py",
    "project_icons.py",
    "project_paths.py",
    "project_search.py",
    "project_shell.py",
    "project_tests.py",
    "project_tree.py",
    "python_runner.py",
    "source_editor.py",
    "subprocess_control.py",
    "task_history.py",
)
RUNTIME_FILES = (
    "LICENSE.txt",
    "python.exe",
    "python3.dll",
    "python312.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
)
START_HERE = """我的 AI 编程助手 · Windows x64 预览版

1. 完整解压 ZIP，双击 AI-Coding-Assistant.exe。
2. 默认打开随包提供的 example 文件夹。点击左侧的 add_demo.py 即可编辑。用「Python 环境」选择解释器，然后点击「运行」。
3. 点击「API Key…」输入你自己的 Key。在右下输入区选择模型和「聊天」或「运行任务」，再发送消息。
   要问一段代码，可拖选对应文字，然后在「聊天」模式下发送。输入区会显示引用范围。
4. 在「文件」菜单中选择「打开项目…」可以切换项目。Agent 在执行 PowerShell 命令前会请你确认。

应用运行所需的 Python 和 MCP 时间服务已经随包提供。DeepSeek 问答需要联网。
"""


def copy_mcp_packages(destination: Path) -> None:
    source = Path(sysconfig.get_path("purelib")).resolve()
    pending = [
        Requirement(line)
        for line in (PROJECT / "requirements-mcp.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    copied = set()
    visited = set()
    while pending:
        requirement = pending.pop()
        name = canonicalize_name(requirement.name)
        package = distribution(name)
        if not requirement.specifier.contains(package.version, prereleases=True):
            raise RuntimeError(f"Installed {name}=={package.version} does not satisfy {requirement}")

        if name not in copied:
            if not package.files:
                raise RuntimeError(f"Missing installed file list for {name}")
            for entry in package.files:
                original = entry.locate().resolve()
                if not original.is_relative_to(source) or original.suffix == ".pyc":
                    continue
                target = destination / original.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                copy2(original, target)
            copied.add(name)

        for extra in {"", *requirement.extras}:
            if (name, extra) in visited:
                continue
            visited.add((name, extra))
            for expression in package.requires or ():
                dependency = Requirement(expression)
                if dependency.marker is None or dependency.marker.evaluate({"extra": extra}):
                    pending.append(dependency)


def populate_bundle(bundle: Path, compiler: Path) -> None:
    runtime = bundle / "runtime"
    runtime.mkdir(parents=True)
    base = Path(sys.base_prefix)
    for name in RUNTIME_FILES:
        copy2(base / name, runtime / name)
    copytree(base / "DLLs", runtime / "DLLs", ignore=ignore_patterns("_test*", "_ctypes_test*"))
    copytree(
        base / "Lib",
        runtime / "Lib",
        ignore=ignore_patterns("__pycache__", "site-packages", "ensurepip", "idlelib", "turtledemo"),
    )
    copytree(base / "tcl", runtime / "tcl", ignore=ignore_patterns("*.lib", "nmake"))
    copy_mcp_packages(runtime / "Lib" / "site-packages")

    app = bundle / "app"
    app.mkdir()
    for name in APP_FILES:
        copy2(PROJECT / name, app / name)

    example = bundle / "example"
    example.mkdir()
    for name in ("add_demo.py", "test_add_demo.py"):
        content = subprocess.check_output(["git", "show", f"HEAD:{name}"], cwd=PROJECT)
        (example / name).write_bytes(content)
    (bundle / "使用说明.txt").write_text(START_HERE, encoding="utf-8-sig")

    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/codepage:65001",
            "/reference:System.Windows.Forms.dll",
            f"/out:{bundle / 'AI-Coding-Assistant.exe'}",
            str(PROJECT / "packaging" / "Launcher.cs"),
        ],
        check=True,
    )


def main() -> None:
    if os.name != "nt" or platform.machine().upper() != "AMD64" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Run the builder with 64-bit Python 3.12 on Windows x64.")
    if sys.prefix == sys.base_prefix:
        raise SystemExit("Run the builder with the project's virtual environment after installing requirements-mcp.txt.")
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        raise SystemExit("The Windows .NET Framework C# compiler was not found.")

    dist = PROJECT / "dist"
    dist.mkdir(exist_ok=True)
    if dist.resolve().parent != PROJECT:
        raise SystemExit("The output folder must be inside the project.")
    output = dist / f"{BUNDLE_NAME}.zip"

    with TemporaryDirectory(prefix="build-", dir=dist.resolve()) as staging:
        bundle = Path(staging) / BUNDLE_NAME
        populate_bundle(bundle, compiler)
        archive = Path(staging) / output.name
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as zip_file:
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    zip_file.write(path, path.relative_to(staging))
        archive.replace(output)
    print(f"{output} ({output.stat().st_size / 1024**2:.1f} MiB)")


if __name__ == "__main__":
    main()
