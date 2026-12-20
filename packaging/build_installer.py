import argparse
import ctypes
import msilib
import os
import subprocess
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from msilib import schema, sequence


PROJECT = Path(__file__).resolve().parents[1]
VERSION = "1.0.0"
PRODUCT = "我的 AI 编程助手"
PUBLISHER = "Vibe Coding Project"
NAMESPACE = UUID("93956649-2f66-4e50-a0d4-fde43632ae54")
PORTABLE_NAME = f"AI-Coding-Assistant-v{VERSION}-Windows-x64"
RELEASE_NAME = f"{PORTABLE_NAME}-Installer"
SETUP_NAME = f"AI-Coding-Assistant-Setup-v{VERSION}-x64.exe"
LAUNCHER = "AI-Coding-Assistant.exe"

REGISTERED_64_BIT = 256
PERMANENT = 16
NEVER_OVERWRITE = 128
REGISTRY_KEY_PATH = 4


def identifier(value: str) -> str:
    return "{" + str(uuid5(NAMESPACE, value)).upper() + "}"


def set_code_page(path: Path) -> None:
    # msilib exposes database creation and transactions, but not MsiDatabaseImport.
    installer = ctypes.WinDLL("msi")
    installer.MsiOpenDatabaseW.argtypes = (wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT))
    installer.MsiDatabaseImportW.argtypes = (wintypes.UINT, wintypes.LPCWSTR, wintypes.LPCWSTR)
    installer.MsiDatabaseCommit.argtypes = installer.MsiCloseHandle.argtypes = (wintypes.UINT,)
    archive = path.parent / "_ForceCodepage.idt"
    archive.write_bytes(b"\r\n\r\n936\t_ForceCodepage\r\n")
    handle = wintypes.UINT()
    result = installer.MsiOpenDatabaseW(str(path), 1, ctypes.byref(handle))  # MSIDBOPEN_TRANSACT
    if result:
        raise OSError(f"MsiOpenDatabaseW returned {result}")
    try:
        result = installer.MsiDatabaseImportW(handle, str(archive.parent), archive.name)
        if result == 0:
            result = installer.MsiDatabaseCommit(handle)
        if result:
            raise OSError(f"Setting the installer code page returned {result}")
    finally:
        installer.MsiCloseHandle(handle)


def build_msi(payload: Path, output: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    if not all((payload / name).is_file() for name in (LAUNCHER, "app/desktop.py", "runtime/python.exe")):
        raise ValueError("The portable version is missing its application or runtime files.")
    db = msilib.init_database(str(output), schema, "AI Coding Assistant", identifier(f"product-{VERSION}"), VERSION, PUBLISHER)
    db.Close()
    set_code_page(output)
    db = msilib.OpenDatabase(str(output), msilib.MSIDBOPEN_TRANSACT)
    try:
        summary = db.GetSummaryInformation(12)
        summary.SetProperty(msilib.PID_CODEPAGE, 936)
        summary.SetProperty(msilib.PID_TEMPLATE, "x64;2052")
        summary.SetProperty(msilib.PID_SUBJECT, PRODUCT)
        summary.SetProperty(msilib.PID_WORDCOUNT, 10)  # Compressed source, per-user, no elevation requested.
        summary.SetProperty(msilib.PID_PAGECOUNT, 500)
        summary.Persist()
        del summary

        for name, value in (("ProductName", PRODUCT), ("ProductLanguage", "2052")):
            view = db.OpenView(f"DELETE FROM `Property` WHERE `Property` = '{name}'")
            view.Execute(None)
            view.Close()
            del view
            msilib.add_data(db, "Property", [(name, value)])
        msilib.add_data(db, "Property", [("UpgradeCode", identifier("upgrade")), ("ARPNOMODIFY", "1"), ("ARPNOREPAIR", "1")])
        msilib.add_data(db, "LaunchCondition", [("NOT ALLUSERS", "请使用当前用户安装此软件。")])

        for table in sequence.tables:
            rows = getattr(sequence, table)
            if table == "InstallUISequence":
                rows = [row for row in rows if row[0] not in {"ExitDialog", "FatalError", "UserExit"}]
            msilib.add_data(db, table, rows)

        directories, components, files, cabinet_entries, launcher_key = build_payload_tables(payload)
        msilib.add_data(db, "Directory", directories)
        msilib.add_data(db, "Component", components)
        msilib.add_data(db, "Feature", [("MainFeature", None, PRODUCT, None, 1, 1, "INSTALLDIR", 0)])
        msilib.add_data(db, "FeatureComponents", [("MainFeature", row[0]) for row in components])
        msilib.add_data(db, "File", files)
        msilib.add_data(db, "Registry", [
            ("ShortcutRegistration", 1, r"Software\VibeCodingProject\AICodingAssistant", "Shortcuts", "#1", "Shortcuts"),
        ])
        msilib.add_data(db, "Shortcut", [
            (key, folder, f"AICODING|{PRODUCT}", "Shortcuts", f"[#{launcher_key}]", None,
             "启动我的 AI 编程助手", None, None, None, 1, "INSTALLDIR")
            for key, folder in (("DesktopShortcut", "DesktopFolder"), ("StartMenuShortcut", "ProgramMenuFolder"))
        ])

        cabinet = output.parent / "app.cab"
        build_cabinet(cabinet, cabinet_entries)
        msilib.add_data(db, "Media", [(1, len(files), None, "#app.cab", None, None)])
        msilib.add_stream(db, "app.cab", str(cabinet))
        db.Commit()
    finally:
        db.Close()


def build_cabinet(cabinet: Path, entries: list[tuple[str, str]]) -> None:
    # The cabinet API accepts narrow-character file names. Give it short ASCII paths
    # even when the Windows username, project path, or an installed file is non-ASCII.
    source = cabinet.parent / "cabinet-input"
    source.mkdir()
    directives = [
        ".OPTION EXPLICIT", ".Set Cabinet=ON", ".Set Compress=ON",
        ".Set CompressionType=LZX", ".Set CompressionMemory=21", ".Set MaxDiskSize=0",
        f".Set CabinetNameTemplate={cabinet.name}", ".Set DiskDirectoryTemplate=.",
        ".Set InfFileName=cabinet.inf", ".Set RptFileName=cabinet.rpt",
    ]
    for original, key in entries:
        os.link(original, source / key)
        directives.append(f"{Path(source.name) / key} {key}")
    instructions = cabinet.parent / "cabinet.ddf"
    instructions.write_text("\n".join(directives) + "\n", encoding="ascii", newline="\r\n")
    makecab = Path(os.environ["SystemRoot"]) / "System32/makecab.exe"
    result = subprocess.run([str(makecab), "/F", instructions.name], cwd=cabinet.parent, capture_output=True)
    if result.returncode or not cabinet.is_file():
        message = (result.stdout + result.stderr).decode("utf-8", errors="replace").splitlines()[-15:]
        raise RuntimeError("makecab did not produce the installer cabinet:\n" + "\n".join(message))


def build_payload_tables(payload: Path) -> tuple[list, list, list, list, str]:
    inputs = sorted(path for path in payload.rglob("*") if path.is_file())
    grouped = {}
    for path in inputs:
        grouped.setdefault(path.parent.relative_to(payload), []).append(path)
    required = {parent for directory in grouped for parent in (directory, *directory.parents)}
    root = Path(".")
    directory_ids = {root: "INSTALLDIR"}
    directories = [
        ("TARGETDIR", None, "SourceDir"),
        ("LocalAppDataFolder", "TARGETDIR", "."),
        ("UserPrograms", "LocalAppDataFolder", "Programs"),
        ("INSTALLDIR", "UserPrograms", "AICODING|AI Coding Assistant"),
        ("DesktopFolder", "TARGETDIR", "."),
        ("ProgramMenuFolder", "TARGETDIR", "."),
    ]
    for number, directory in enumerate(sorted(required - {root}, key=lambda p: (len(p.parts), p.as_posix())), 1):
        key = f"D{number:07}"
        directory_ids[directory] = key
        directories.append((key, directory_ids[directory.parent], f"{key}|{directory.name}"))

    components = [("Shortcuts", identifier("shortcuts"), "INSTALLDIR", REGISTERED_64_BIT | REGISTRY_KEY_PATH,
                   None, "ShortcutRegistration")]
    files = []
    cabinet_entries = []
    launcher_key = ""
    for directory, paths in grouped.items():
        directory_key = directory_ids[directory]
        component = f"C_{directory_key}"
        flags = REGISTERED_64_BIT
        if directory.parts[:1] == ("example",):
            flags |= PERMANENT | NEVER_OVERWRITE  # Keep edits to the installed sample project on uninstall.
        components.append((component, identifier(f"directory-{directory.as_posix()}"), directory_key,
                           flags, None, f"F{len(files) + 1:07}"))
        for path in paths:
            index = len(files) + 1
            key = f"F{index:07}"
            files.append((key, component, f"{key}|{path.name}", path.stat().st_size, None, None, 512, index))
            cabinet_entries.append((str(path), key))
            if directory == root and path.name == LAUNCHER:
                launcher_key = key

    if not launcher_key:
        raise ValueError("Launcher not found in the packaging inventory.")
    return directories, components, files, cabinet_entries, launcher_key


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Windows x64 installer from the v1 portable release.")
    parser.add_argument("--msi-only", type=Path, metavar="PATH", help="Build just the MSI for validation.")
    options = parser.parse_args()
    dist = (PROJECT / "dist").resolve()
    if dist.parent != PROJECT or options.msi_only is not None and not options.msi_only.resolve().is_relative_to(PROJECT):
        raise SystemExit("Build outputs must stay within the project.")
    payload = dist / PORTABLE_NAME
    release = dist / RELEASE_NAME
    if options.msi_only is None and release.exists():
        raise SystemExit(f"The installer folder already exists: {release}")

    with TemporaryDirectory(prefix="installer-build-", dir=dist) as temp:
        staging = Path(temp).resolve()
        if staging.parent != dist:
            raise RuntimeError("Unexpected staging directory.")
        msi = staging / "AI-Coding-Assistant.msi"
        build_msi(payload, msi)
        if options.msi_only is not None:
            target = options.msi_only.resolve()
            if target.exists():
                raise FileExistsError(target)
            msi.rename(target)
            print(target)
            return

        output = staging / RELEASE_NAME
        output.mkdir()
        compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([
            str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
            "/reference:System.Windows.Forms.dll", f"/resource:{msi},ProductPackage",
            f"/out:{output / SETUP_NAME}", str(PROJECT / "packaging" / "Setup.cs"),
        ], check=True)
        (output / "README.md").write_text(INSTRUCTIONS, encoding="utf-8", newline="\n")
        (output / "安装说明.txt").write_text(QUICK_START, encoding="utf-8-sig", newline="\r\n")
        if output.resolve().parent != staging or release.resolve().parent != dist or release.exists():
            raise RuntimeError("Unexpected installer destination.")
        output.rename(release)
        print(release)


INSTRUCTIONS = f"""# {PRODUCT} v{VERSION} · Windows x64 安装版

1. 双击 `{SETUP_NAME}`，在提示中选择「确定」，等安装完成。
2. 双击桌面上的「{PRODUCT}」。也可以在 Windows 开始菜单中搜索同名应用。
3. 首次打开显示随附的示例项目。选中 `test_add_demo.py` 并点击「运行」，可验证本地 Python 环境。

安装只作用于当前 Windows 用户。默认安装目录为 `%LOCALAPPDATA%\\Programs\\AI Coding Assistant`。安装包内含 Python 3.12 和 MCP 时间服务。

打开自己的项目时，使用顶部「文件」菜单。使用 AI 功能时，在软件右侧填入自己的 DeepSeek API Key。

需要卸载时，打开 Windows「设置 → 应用 → 已安装的应用」，找到「{PRODUCT}」并选择「卸载」。编辑过的示例项目会保留。"""

QUICK_START = f"""{PRODUCT} v{VERSION} · Windows x64 安装版

双击 {SETUP_NAME} 并确认安装。
安装完成后，双击桌面的「{PRODUCT}」启动。
详细步骤和卸载说明见 README.md。
"""


if __name__ == "__main__":
    main()
