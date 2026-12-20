import os
import re
from codecs import BOM_UTF8
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from difflib import SequenceMatcher, unified_diff
from pathlib import Path
from tempfile import NamedTemporaryFile


LINE_ENDING = re.compile(r"\r\n|\r(?!\n)|(?<!\r)\n")


class EditError(Exception):
    """A proposed edit could not be safely applied."""


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def restore_line_endings(original: str, revised: str) -> str:
    parts = re.split(f"({LINE_ENDING.pattern})", original)
    endings = parts[1::2]
    newline = endings[0] if endings else "\n"
    if len(set(endings)) < 2:
        return revised.replace("\n", newline)

    old_lines = [body + ending for body, ending in zip(parts[::2], endings)]
    if parts[-1]:
        old_lines.append(parts[-1])
    revised_lines = re.findall(r"[^\n]*\n|[^\n]+$", revised)
    matcher = SequenceMatcher(None, [normalize_newlines(line) for line in old_lines], revised_lines)
    result = []
    for operation, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if operation == "equal":
            result.extend(old_lines[old_start:old_end])
        else:
            result.extend(line.replace("\n", newline) for line in revised_lines[new_start:new_end])
    return "".join(result)


def numbered_lines(content: str | Iterable[str], *, start: int = 1) -> str:
    lines = content.splitlines() if isinstance(content, str) else content
    return "\n".join(
        f"{number:>4}  {line}" for number, line in enumerate(lines, start=start)
    )


def replace_once(content: str, old: str, new: str) -> str:
    old = normalize_newlines(old)
    new = normalize_newlines(new)
    if not old:
        raise EditError("模型没有给出要替换的原文。")
    if old == new:
        raise EditError("模型给出的新旧内容相同。")
    try:
        new.encode("utf-8")
    except UnicodeEncodeError:
        raise EditError("模型建议中有无法写入 UTF-8 文件的字符。") from None

    # Match line endings as a unit while keeping all other characters literal.
    separator = f"(?:{LINE_ENDING.pattern})"
    pattern = re.compile(separator.join(re.escape(line) for line in old.split("\n")))
    match = pattern.search(content)
    if match is None:
        raise EditError("文件里找不到模型建议替换的原文。请把要求说得更具体。")
    if pattern.search(content, match.start() + 1) is not None:
        raise EditError("要替换的原文出现了多次。请指定更具体的位置。")

    line_ending = LINE_ENDING.search(match[0]) or LINE_ENDING.search(content)
    if line_ending is not None:
        new = new.replace("\n", line_ending[0])
    return content[:match.start()] + new + content[match.end():]


def preview_diff(content: str, updated: str, file_name: str) -> str:
    diff = unified_diff(
        normalize_newlines(content).splitlines(keepends=True),
        normalize_newlines(updated).splitlines(keepends=True),
        fromfile=f"修改前/{file_name}",
        tofile=f"修改后/{file_name}",
    )
    text = "".join(line if line.endswith("\n") else f"{line}\n\\ 文件末尾无换行符\n" for line in diff)
    # Show control characters as text so they cannot alter the terminal preview.
    return "".join(char if char.isprintable() or char in "\t\n" else ascii(char)[1:-1] for char in text)


def save_edit(path: Path, original: bytes, updated: str) -> bytes:
    encoding = "utf-8-sig" if original.startswith(BOM_UTF8) else "utf-8"
    saved = updated.encode(encoding)
    with _temporary_sibling(path, saved) as temporary_path:
        if path.read_bytes() != original:
            raise EditError("文件在预览后发生了变化。请重新生成修改建议。")
        temporary_path.replace(path)
    return saved


def save_new_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _temporary_sibling(path, content) as temporary_path:
        # Windows rename and POSIX hard-link creation both fail if the destination exists.
        if os.name == "nt":
            temporary_path.rename(path)
        else:
            path.hardlink_to(temporary_path)


@contextmanager
def _temporary_sibling(path: Path, content: bytes) -> Iterator[Path]:
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".write-", suffix=".tmp", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        yield temporary_path
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
