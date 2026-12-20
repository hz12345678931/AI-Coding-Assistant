import argparse
import os
import sys
from getpass import getpass
from pathlib import Path
from threading import Event

from agent import run_agent
from deepseek import DeepSeekError, ask_deepseek, suggest_edit
from file_edit import EditError, normalize_newlines, numbered_lines, preview_diff, replace_once, save_edit
from project_paths import is_env_file


def api_key_for(parser: argparse.ArgumentParser) -> str:
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        if not sys.stdin.isatty():
            parser.error("请在本机 PowerShell 中运行，以便输入 DeepSeek API Key。")
        api_key = getpass("粘贴完整 DeepSeek API Key（输入时不显示），然后按回车 > ").strip()
    if not api_key:
        parser.error("请输入完整的 DeepSeek API Key。")
    return api_key


def confirm_edit(diff: str) -> bool:
    print(diff, end="")
    return input("保存这次文件变更？输入 y 确认，直接回车取消 [y/N] ").strip().lower() == "y"


def confirm_command(preview: str) -> bool:
    print(preview, end="")
    return input("执行这条命令？输入 y 确认，直接回车取消 [y/N] ").strip().lower() == "y"


def main() -> None:
    parser = argparse.ArgumentParser(description="查看项目文件、向 DeepSeek 提问或运行 Agent。")
    parser.add_argument("file", nargs="?", type=Path, help="要打开的项目文件，例如 app.py")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ask", help="向 DeepSeek 提问，会发送选中的文件内容")
    mode.add_argument("--edit", help="请 DeepSeek 提议一处修改，会发送选中的文件内容")
    mode.add_argument("--agent", help="让 DeepSeek 读取项目文件、预览文件变更并执行命令")
    args = parser.parse_args()
    instruction = next((value for value in (args.ask, args.edit, args.agent) if value is not None), None)
    if instruction is not None:
        instruction = instruction.strip()
        if not instruction:
            parser.error("请输入问题或要做的修改。")

    workspace = Path.cwd().resolve()
    if args.agent is not None:
        if args.file is not None:
            parser.error("--agent 自己选择项目文件，请把要读的文件名写在要求里。")
        try:
            print(run_agent(workspace, api_key_for(parser), instruction, confirm_edit,
                            lambda line: print(line, file=sys.stderr, flush=True),
                            stop=Event(), confirm_command=confirm_command))
        except DeepSeekError as error:
            parser.exit(1, f"{error}\n")
        except (EOFError, KeyboardInterrupt):
            parser.exit(130, "\n已取消操作。\n")
        return
    if args.file is None:
        parser.error("请输入要打开的文件，或使用 --agent。")

    try:
        file_path = (workspace / args.file).resolve()
        if not file_path.is_relative_to(workspace):
            parser.error("请选择当前项目文件夹里的文件。")
        if instruction is not None and (is_env_file(args.file) or is_env_file(file_path)):
            parser.error(".env 或 .env.* 可能包含密钥。请换一个项目文件。")
        original = file_path.read_bytes()
        content = original.decode("utf-8-sig")
    except FileNotFoundError:
        parser.error(f"找不到文件 {args.file}。请检查文件名和路径。")
    except UnicodeDecodeError:
        parser.error(f"无法用 UTF-8 打开 {args.file}。请选择 UTF-8 文本文件。")
    except OSError as error:
        parser.error(f"无法打开 {args.file}（{error.strerror}）。")

    if instruction is None:
        if content:
            # 逐行加上行号后打印（numbered_lines 来自 file_edit）
            print(numbered_lines(content))
        return

    try:
        api_key = api_key_for(parser)

        file_name = file_path.relative_to(workspace).as_posix()
        if args.edit is None:
            print(f"正在向 DeepSeek 询问 {file_name}…", flush=True)
            print(ask_deepseek(api_key, instruction, file_name, numbered_lines(content)))
            return

        print(f"正在请 DeepSeek 为 {file_name} 提出修改…", flush=True)
        old, new = suggest_edit(api_key, instruction, file_name, normalize_newlines(content))
        updated = replace_once(content, old, new)
        if not confirm_edit(preview_diff(content, updated, file_name)):
            print("已取消修改。")
            return

        save_edit(file_path, original, updated)
        print(f"已保存 {file_name}。")
    except (DeepSeekError, EditError) as error:
        parser.exit(1, f"{error}\n")
    except OSError as error:
        parser.exit(1, f"无法完成操作（{error.strerror}）。\n")
    except (EOFError, KeyboardInterrupt):
        parser.exit(130, "\n已取消操作。\n")


if __name__ == "__main__":
    # Keep UTF-8 output when PowerShell captures the command's output.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
