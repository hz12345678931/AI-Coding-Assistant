from pathlib import Path, PureWindowsPath


HISTORY_DIRECTORY = ".ai-history"
HIDDEN_DIRECTORIES = {
    ".git", ".venv", ".aws", ".codex", ".agents", "__pycache__", "build", "dist", HISTORY_DIRECTORY,
}


def is_env_file(path: Path) -> bool:
    name = path.name.partition(":")[0].rstrip(" .").casefold()
    return name == ".env" or name.startswith(".env.")


def _check_project_directory(workspace: Path, directory: Path) -> None:
    if not directory.is_relative_to(workspace) or directory.resolve(strict=True) != directory or not directory.is_dir():
        raise OSError("Directory is unavailable, outside the project, or a link.")


def new_project_item_path(workspace: Path, parent: Path, name: str, *, directory: bool) -> Path:
    if not name.strip():
        raise ValueError("请输入文件名或文件夹名。")
    if name.endswith((".", " ")) or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in name):
        raise ValueError("请输入一个名称，名称不能包含路径符号或以空格、句点结尾。")
    if PureWindowsPath(name).is_reserved():
        raise ValueError("这是 Windows 的保留名称，请换一个名称。")
    _check_project_directory(workspace, parent)
    if any(part.casefold() in HIDDEN_DIRECTORIES for part in parent.relative_to(workspace).parts):
        raise OSError("Directory is hidden in the project tree.")

    path = parent / name
    if (directory and name.casefold() in HIDDEN_DIRECTORIES) or (not directory and is_env_file(path)):
        raise ValueError("这个名称会被项目文件栏隐藏，请换一个名称。")
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    return path


def project_items(workspace: Path, directory: Path) -> list[tuple[Path, str]]:
    _check_project_directory(workspace, directory)

    entries = []
    for path in directory.iterdir():
        try:
            if path.is_symlink() or path.is_junction():
                continue
            if path.is_dir():
                if path.name.casefold() not in HIDDEN_DIRECTORIES:
                    entries.append((path, "directory"))
            elif path.is_file() and not is_env_file(path):
                entries.append((path, "file"))
        except OSError:
            continue
    entries.sort(key=lambda entry: (entry[1] != "directory", entry[0].name.casefold(), entry[0].name))
    return entries
