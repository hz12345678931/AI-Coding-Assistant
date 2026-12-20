import os
import re
import tkinter as tk
from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import filedialog, messagebox, ttk

from agent import run_agent
from assistant_reply import append_reply, configure_reply
from deepseek import DEFAULT_MODEL, PRO_MODEL, DeepSeekError, ask_deepseek, complete_code, suggest_edit
from desktop_theme import (ACCENT, CODE_FONT, EDGE, EDITOR, ERROR, INK, MUTED, PANEL, SELECT,
                           SURFACE, UI_FONT, configure_desktop, display_scale,
                           enable_windows_dpi_awareness, size_window, update_scrollbar)
from file_edit import EditError, normalize_newlines, numbered_lines, preview_diff, replace_once, restore_line_endings, save_edit
from project_paths import is_env_file, new_project_item_path
from project_search import ProjectSearchWindow, SearchHit
from project_tree import ProjectTree
from python_runner import python_interpreters, run_python_file
from source_editor import EditorTabs, SourceEditor, SourceSelection, file_extension, file_language
from task_history import TaskHistoryWindow, TaskRecord, save_task_record


RUN_OUTPUT_LIMIT = 80_000
RUN_REFERENCE_LIMIT = 24_000
AUTO_COMPLETION_DELAY_MS = 300
COMPLETION_PREFIX_BYTES = 2_600
COMPLETION_SUFFIX_BYTES = 1_000
COMPLETION_WAITING = "正在请求 DeepSeek 补全…"
COMPLETION_ACCEPTING = "已按 Tab，正在等待补全…"
COMPLETION_READY = "补全建议 · Tab 接受 · Esc 隐藏"
CHAT_MODELS = {"DeepSeek Flash": DEFAULT_MODEL, "DeepSeek Pro": PRO_MODEL}
CHAT_MODES = ("聊天", "运行任务", "预览修改")
CHAT_CONTEXT_TURNS = 6


@dataclass(frozen=True)
class EditPreview:
    path: Path
    original: bytes
    updated: str
    diff: str


@dataclass(frozen=True)
class SourceDraft:
    path: Path
    original: bytes
    baseline: str


@dataclass
class OpenDocument:
    requested: Path
    draft: SourceDraft
    editor: SourceEditor

    def modified(self) -> bool:
        return self.editor.content() != self.draft.baseline


@dataclass(frozen=True)
class CompletionContext:
    path: Path
    caret: str
    revision: int


@dataclass(frozen=True)
class TaskLog:
    text: str
    failed: bool = False


@dataclass(frozen=True)
class TaskReview:
    preview: str
    decision: Queue[bool]
    command: bool = False


@dataclass(frozen=True)
class FileCreated:
    path: Path


@dataclass(frozen=True)
class ActiveTaskRecord:
    instruction: str
    api_key: str
    started_at: str


@dataclass(frozen=True)
class PendingMessage:
    instruction: str
    model_name: str
    mode: str


@dataclass(frozen=True)
class ScriptOutput:
    text: str
    failed: bool = False


@dataclass(frozen=True)
class ScriptFinished:
    exit_code: int | None = None
    error: str = ""


@dataclass(frozen=True)
class RunReference:
    file: Path
    status: str
    exit_code: int | None
    output: str

    def context(self) -> str:
        code = str(self.exit_code) if self.exit_code is not None else "无退出码"
        output = self.output.rstrip() or "（脚本没有输出）"
        return f"脚本：{self.file.as_posix()}\n状态：{self.status}\n退出码：{code}\n\n{output}"


class DesktopAssistant:
    def __init__(self, root: tk.Tk, workspace: Path) -> None:
        self.root = root
        self.display_scale = display_scale(root)
        self.workspace = workspace.resolve()
        self.open_documents: dict[Path, OpenDocument] = {}
        self.active_document: OpenDocument | None = None
        self.completion_context: CompletionContext | None = None
        self.completion_accept_on_arrival: CompletionContext | None = None
        self.completion_timer: str | None = None
        self.completion_in_flight = False
        self.accepted_completion_revision: int | None = None
        self.search_window: ProjectSearchWindow | None = None
        self.history_window: TaskHistoryWindow | None = None
        self.active_task_record: ActiveTaskRecord | None = None
        self.pending_message: PendingMessage | None = None
        self.chat_context: list[tuple[str, str]] = []
        self.pending_edit: EditPreview | None = None
        self.busy = False
        self.results: Queue[str | EditPreview | Exception | TaskLog | TaskReview | FileCreated] = Queue()
        self.task_stop: Event | None = None
        self.script_stop: Event | None = None
        self.script_file: Path | None = None
        self.script_capture = ""
        self.script_output_clipped = False
        self.last_run: RunReference | None = None
        self.run_attachment: RunReference | None = None
        self.python_options: dict[str, Path] = {}
        self.python_selections: dict[Path, Path] = {}
        self.review_window: tk.Toplevel | None = None
        self.closing = False
        self.api_key = tk.StringVar(root, value=os.environ.get("DEEPSEEK_API_KEY", ""))
        self.auto_completion_enabled = tk.BooleanVar(root, value=False)
        self.workspace_label = tk.StringVar(root, value=self.workspace.name or str(self.workspace))
        self.workspace_path = tk.StringVar(root, value=str(self.workspace))
        self.chat_model = tk.StringVar(root, value=next(iter(CHAT_MODELS)))
        self.chat_mode = tk.StringVar(root, value=CHAT_MODES[0])
        self.file_label = tk.StringVar(root, value="未打开文件")
        self.language_label = tk.StringVar(root)
        self.python_path = tk.StringVar(root)
        self.python_label = tk.StringVar(root)
        self.script_status = tk.StringVar(root)
        self.question_scope = tk.StringVar(root)
        self.status = tk.StringVar(root, value="就绪")
        self._build()
        self.api_key.trace_add("write", lambda *_args: self._cancel_completion())
        self.chat_mode.trace_add("write", self._chat_mode_changed)
        self._load_python_options()
        self._update_buttons()

    @property
    def file_path(self) -> Path | None:
        return self.active_document.requested if self.active_document is not None else None

    @property
    def draft(self) -> SourceDraft | None:
        return self.active_document.draft if self.active_document is not None else None

    @property
    def source_editor(self) -> SourceEditor:
        return self.active_document.editor if self.active_document is not None else self.empty_editor

    @property
    def source_view(self) -> tk.Text:
        return self.source_editor.text

    def _build(self) -> None:
        self.root.title("我的 AI 编程助手")
        size_window(self.root, (1240, 740), (900, 540))
        self.root.configure(background=SURFACE)
        configure_desktop(self.root)

        shell = ttk.Frame(self.root, padding=(13, 10))
        shell.pack(fill="both", expand=True)

        toolbar = ttk.Frame(shell)
        toolbar.pack(fill="x", pady=(0, 7))
        self.file_menu_button = ttk.Menubutton(toolbar, text="文件", width=0)
        self.file_menu_button.pack(side="left")
        file_menu = tk.Menu(self.file_menu_button, tearoff=False, background=PANEL, foreground=INK,
                            activebackground=SELECT, activeforeground=INK)
        file_menu.add_command(label="打开项目…", command=self.open_workspace)
        file_menu.add_command(label="打开文件…", accelerator="Ctrl+O", command=self.open_file)
        self.file_menu_button.configure(menu=file_menu)
        ttk.Label(toolbar, textvariable=self.workspace_label, style="Workspace.TLabel", width=1).pack(
            side="left", fill="x", expand=True, padx=(12, 0))

        panes = tk.PanedWindow(shell, orient="horizontal", background=EDGE,
                               sashwidth=2, sashrelief="flat", borderwidth=0)
        panes.pack(fill="both", expand=True)
        self.project_tree = ProjectTree(
            panes, self.workspace, self._open_path, self._refresh_project,
            create_item=self._create_project_item, open_created_file=self._open_created_file,
            search_project=self.open_search,
        )
        source_panel = ttk.Frame(panes, padding=(11, 0, 11, 0))
        assistant_panel = ttk.Frame(panes, padding=(12, 0, 0, 0))
        panes.add(self.project_tree, width=self._pixels(207), minsize=self._pixels(150), stretch="never")
        panes.add(source_panel, width=self._pixels(590), minsize=self._pixels(330), stretch="always")
        panes.add(assistant_panel, width=self._pixels(414), minsize=self._pixels(337), stretch="always")
        self._build_source_panel(source_panel)
        self._build_assistant_panel(assistant_panel)

        footer = ttk.Frame(shell)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Label(footer, textvariable=self.workspace_path, style="Muted.TLabel", width=48, anchor="e").pack(
            side="right", padx=(12, 1))
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel", width=1).pack(side="left", fill="x", expand=True)
        self.root.bind("<Control-o>", lambda _event: self.open_file())
        self.root.bind("<Control-Shift-F>", self._search_shortcut)
        self.root.bind("<Control-s>", self._save_shortcut)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _pixels(self, size: int) -> int:
        return round(size * self.display_scale)

    def _build_assistant_panel(self, parent: ttk.Frame) -> None:
        header = ttk.Frame(parent)
        header.pack(fill="x", pady=(0, 3))
        ttk.Label(header, text="AI 助手", style="PaneHeading.TLabel").pack(side="left", padx=(3, 0))
        self.key_button = ttk.Button(header, text="API Key…", style="Quiet.TButton", command=self._toggle_key_panel)
        self.key_button.pack(side="right")
        self.history_button = ttk.Button(header, text="任务历史…", style="Quiet.TButton", command=self.open_history)
        self.history_button.pack(side="right")
        self.key_panel = ttk.Frame(parent)
        self.key_entry = ttk.Entry(self.key_panel, textvariable=self.api_key, show="•", width=10)
        self.key_entry.pack(side="left", fill="x", expand=True, padx=(3, 5))
        self.key_entry.bind("<Return>", self._close_key_panel)
        self.key_entry.bind("<Escape>", self._close_key_panel)
        ttk.Button(self.key_panel, text="完成", command=self._close_key_panel).pack(side="right")

        composer = ttk.Frame(parent, style="Composer.TFrame", padding=(7, 5, 7, 7))
        composer.pack(side="bottom", fill="x", pady=(10, 0))
        self.scope_label = ttk.Label(composer, textvariable=self.question_scope, style="Composer.TLabel", width=1)
        self.scope_label.pack(fill="x", padx=5, pady=(0, 2))
        self._build_run_attachment(composer)
        self.prompt = tk.Text(composer, width=1, height=3, wrap="word", font=UI_FONT,
                              background=PANEL, foreground=INK, insertbackground=ACCENT, selectbackground=SELECT,
                              relief="flat", highlightthickness=0, borderwidth=0, padx=6, pady=4)
        self.prompt.pack(fill="x")
        self.prompt_placeholder = ttk.Label(self.prompt, text="输入消息…", style="Composer.TLabel", cursor="xterm")
        self.prompt_placeholder.bind("<Button-1>", lambda _event: self.prompt.focus_set())
        self.prompt.bind("<<Modified>>", self._prompt_edited)
        self.prompt.bind("<FocusIn>", self._update_composer)
        self.prompt.bind("<FocusOut>", self._update_composer)
        self.prompt.bind("<Control-Return>", self._submit_prompt)
        controls = ttk.Frame(composer, style="Composer.TFrame")
        controls.pack(fill="x", pady=(4, 0))
        self.send_button = ttk.Button(controls, text="发送", width=0, style="Accent.TButton", command=self._submit_prompt)
        self.send_button.pack(side="right", padx=(3, 0))
        self.mode_button, self.mode_menu = self._composer_menu(controls, self.chat_mode, CHAT_MODES)
        self.model_button, _ = self._composer_menu(controls, self.chat_model, tuple(CHAT_MODELS))

        self.output_tabs = ttk.Notebook(parent)
        self.output_tabs.pack(fill="both", expand=True)
        self.reply_tab = ttk.Frame(self.output_tabs)
        self.log_tab = ttk.Frame(self.output_tabs)
        self.preview_tab = ttk.Frame(self.output_tabs)
        self.output_tabs.add(self.reply_tab, text="对话")
        self.output_tabs.add(self.log_tab, text="工具日志")
        self.output_tabs.add(self.preview_tab, text="修改预览")
        self.output_tabs.hide(self.preview_tab)
        self.result_view = self._viewer(self.reply_tab, wrap="word", background=SURFACE, font=UI_FONT, padding=(9, 9))
        self.log_view = self._viewer(self.log_tab, wrap="word")
        self.log_view.tag_configure("error", foreground=ERROR)
        configure_reply(self.result_view)
        self.result_view.tag_configure("empty", foreground=MUTED, spacing1=14, wrap="word")
        self.result_view.tag_configure("speaker", foreground=MUTED, font=("Microsoft YaHei UI", 9, "bold"),
                                       spacing1=12, spacing3=4)
        self.result_view.tag_configure("user_speaker", foreground=ACCENT, justify="right", rmargin=10)
        self.result_view.tag_configure("user_message", foreground="#e2d3f8", justify="right", lmargin1=56, lmargin2=56,
                                       rmargin=10, spacing2=3, spacing3=9)
        self.result_view.tag_configure("chat_error", foreground=ERROR, spacing3=4)
        self.result_view.tag_configure("chat_note", foreground=MUTED, spacing3=4)
        self._show_empty_chat()

        review = ttk.Frame(self.preview_tab)
        review.pack(side="bottom", fill="x", pady=(5, 0))
        self.apply_button = ttk.Button(review, text="应用修改", style="Accent.TButton", command=self.apply_edit)
        self.discard_button = ttk.Button(review, text="取消预览", command=self.discard_edit)
        self.apply_button.pack(side="left", padx=(0, 8))
        self.discard_button.pack(side="left")
        self.preview_view = self._viewer(self.preview_tab, wrap="none")
        self._diff_colors(self.preview_view)
        self.output_tabs.bind("<<NotebookTabChanged>>", lambda _event: self._update_review_buttons())

    @staticmethod
    def _composer_menu(parent: ttk.Frame, choice: tk.StringVar,
                       options: tuple[str, ...]) -> tuple[ttk.Menubutton, tk.Menu]:
        button = ttk.Menubutton(parent, textvariable=choice, width=0, style="Composer.TMenubutton", direction="above")
        menu = tk.Menu(button, tearoff=False, background=PANEL, foreground=INK, selectcolor=ACCENT,
                       activebackground=SELECT, activeforeground=INK)
        for option in options:
            menu.add_radiobutton(label=option, variable=choice, value=option)
        button.configure(menu=menu)
        button.pack(side="left")
        return button, menu

    def _build_source_panel(self, parent: ttk.Frame) -> None:
        header = ttk.Frame(parent)
        header.pack(fill="x", pady=(0, 5))
        file_actions = ttk.Frame(header)
        file_actions.pack(side="right")
        self.auto_completion_button = ttk.Checkbutton(
            file_actions, text="自动补全", variable=self.auto_completion_enabled, command=self._toggle_auto_completion,
        )
        self.save_file_button = ttk.Button(file_actions, text="保存", width=0, command=self.save_file)
        self.save_file_button.pack(side="left", padx=(0, 5))
        self.run_file_button = ttk.Button(file_actions, text="▶ 运行", width=0, style="Run.TButton",
                                          command=self.run_current_file)
        self.run_file_button.pack(side="left")
        self.editor_tabs = EditorTabs(header, self._select_tab, self._close_tab)
        self.editor_tabs.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.root.bind("<Control-w>", self._close_current_tab)

        context = ttk.Frame(parent)
        context.pack(fill="x", pady=(0, 6))
        self.python_button = ttk.Menubutton(context, textvariable=self.python_label, direction="below")
        self.python_button.pack(side="right")
        self.python_menu = tk.Menu(self.python_button, tearoff=False, background=PANEL, foreground=INK,
                                   selectcolor=ACCENT, activebackground=SELECT, activeforeground=INK)
        self.python_button.configure(menu=self.python_menu)
        ttk.Label(context, textvariable=self.language_label, style="Muted.TLabel").pack(side="left")

        self.editor_panes = tk.PanedWindow(parent, orient="vertical", background=EDGE,
                                          sashwidth=2, sashrelief="flat", borderwidth=0)
        self.editor_panes.pack(fill="both", expand=True)
        self.editor_container = ttk.Frame(self.editor_panes)
        self.editor_container.columnconfigure(0, weight=1)
        self.editor_container.rowconfigure(0, weight=1)
        self.editor_panes.add(self.editor_container, minsize=self._pixels(80), stretch="always")
        self.empty_editor = SourceEditor(self.editor_container, CODE_FONT, lambda: None)
        self.empty_editor.grid(row=0, column=0, sticky="nsew")

        self.run_panel = ttk.Frame(self.editor_panes, padding=(0, 5, 0, 0))
        output_header = ttk.Frame(self.run_panel)
        output_header.pack(fill="x", pady=(0, 5))
        self.hide_output_button = ttk.Button(output_header, text="隐藏", width=0, style="TreeRefresh.TButton",
                                             command=lambda: self.editor_panes.forget(self.run_panel))
        self.hide_output_button.pack(side="right")
        self.stop_script_button = ttk.Button(output_header, text="停止运行", width=0, style="TreeRefresh.TButton",
                                             command=self.stop_script)
        self.explain_output_button = ttk.Button(output_header, text="解释这次输出", width=0,
                                                style="TreeRefresh.TButton", command=self._attach_run_output)
        self.script_status_label = ttk.Label(output_header, width=1, style="Section.TLabel", anchor="w")
        self.script_status_label.pack(side="left", fill="x", expand=True)
        self.run_output = self._viewer(self.run_panel, wrap="word")
        self.run_output.tag_configure("error", foreground=ERROR)

    def _new_source_editor(self) -> SourceEditor:
        def changed() -> None:
            if editor is self.source_editor:
                self._source_changed()

        editor = SourceEditor(self.editor_container, CODE_FONT, changed)
        view = editor.text
        view.bind("<<Selection>>", self._update_question_scope)
        view.bind("<<Selection>>", self._check_completion_context, add="+")
        view.bind("<<CompletionContextChanged>>", self._check_completion_context)
        view.bind("<FocusOut>", self._cancel_completion, add="+")
        view.bind("<Tab>", self._accept_completion)
        # More specific Tk bindings leave shortcuts alone without treating Num Lock as Alt.
        for modifier in ("Shift", "Control", "Alt"):
            view.bind(f"<{modifier}-Tab>", lambda _event: None)
        view.bind("<Escape>", self._hide_completion_shortcut)
        return editor

    @staticmethod
    def _viewer(parent: ttk.Frame, *, wrap: str, background: str = EDITOR, font=CODE_FONT,
                padding: tuple[int, int] = (10, 6)) -> tk.Text:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        view = tk.Text(frame, width=1, height=1, wrap=wrap, state="disabled", font=font,
                       background=background, foreground=INK, selectbackground=SELECT,
                       padx=padding[0], pady=padding[1], relief="flat", borderwidth=0, highlightthickness=0)
        view.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(frame, orient="vertical", command=view.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        view.configure(yscrollcommand=partial(update_scrollbar, vertical))
        if wrap == "none":
            horizontal = ttk.Scrollbar(frame, orient="horizontal", command=view.xview)
            horizontal.grid(row=1, column=0, sticky="ew")
            view.configure(xscrollcommand=partial(update_scrollbar, horizontal))
        return view

    @staticmethod
    def _diff_colors(view: tk.Text) -> None:
        view.tag_configure("added", foreground="#ade8bc", background="#264436")
        view.tag_configure("removed", foreground="#ffb5bc", background="#502f3a")
        view.tag_configure("header", foreground=MUTED)

    @staticmethod
    def _show(view: tk.Text, text: str, *, diff: bool = False) -> None:
        view.configure(state="normal")
        view.delete("1.0", "end")
        view.insert("1.0", text)
        if diff:
            for number, line in enumerate(text.splitlines(), start=1):
                if line.startswith(("--- ", "+++ ", "@@ ")):
                    tag = "header"
                elif line.startswith("-"):
                    tag = "removed"
                elif line.startswith("+"):
                    tag = "added"
                else:
                    continue
                view.tag_add(tag, f"{number}.0", f"{number}.end")
        view.configure(state="disabled")

    def _append_task_log(self, text: str, *, failed: bool = False) -> None:
        self.log_view.configure(state="normal")
        tags = ("error",) if failed else ()
        self.log_view.insert("end", normalize_newlines(text).rstrip() + "\n", tags)
        self.log_view.configure(state="disabled")
        self.log_view.see("end")

    def _hide_edit_preview(self) -> None:
        self.pending_edit = None
        if self.output_tabs.select() == str(self.preview_tab):
            self.output_tabs.select(self.reply_tab)
        self.output_tabs.hide(self.preview_tab)
        self._show(self.preview_view, "")

    def _show_empty_chat(self) -> None:
        self.result_view.configure(state="normal")
        self.result_view.delete("1.0", "end")
        self.result_view.insert("1.0", "可以直接聊天，也可以打开文件后询问代码。", ("empty",))
        self.result_view.configure(state="disabled")

    def _reset_conversation(self) -> None:
        self.chat_context.clear()
        self._reset_run_output()
        self.prompt.delete("1.0", "end")
        self._show_empty_chat()
        self._show(self.log_view, "")
        self._hide_edit_preview()
        self.output_tabs.select(self.reply_tab)

    def _toggle_key_panel(self) -> None:
        if self.key_panel.winfo_manager():
            self._close_key_panel()
        else:
            self._open_key_panel()

    def _open_key_panel(self) -> None:
        self.key_panel.pack(before=self.output_tabs, fill="x", pady=(0, 6))
        self.key_entry.focus_set()

    def _close_key_panel(self, _event=None) -> str:
        self.key_panel.pack_forget()
        self.prompt.focus_set()
        return "break"

    def _prompt_edited(self, _event=None) -> None:
        if self.prompt.edit_modified():
            self.prompt.edit_modified(False)
            self._update_composer()

    def _chat_mode_changed(self, *_args) -> None:
        self._update_question_scope()
        self._update_composer()

    def _update_composer(self, _event=None) -> None:
        text = self.prompt.get("1.0", "end-1c")
        if not text and self.root.focus_get() != self.prompt:
            self.prompt_placeholder.place(x=6, y=4)
        else:
            self.prompt_placeholder.place_forget()
        can_send = bool(text.strip()) and (self.chat_mode.get() != CHAT_MODES[2] or self.file_path is not None)
        if self.task_stop is not None:
            stopping = self.task_stop.is_set()
            self.send_button.configure(text="停止", state="disabled" if stopping else "normal")
        else:
            self.send_button.configure(text="发送", state="normal" if can_send and not self.busy else "disabled")

    def _submit_prompt(self, _event=None) -> str:
        if self.task_stop is not None:
            if _event is None and not self.task_stop.is_set():
                self.stop_task()
        elif not self.busy and self.prompt.get("1.0", "end-1c").strip():
            mode = self.chat_mode.get()
            if mode == CHAT_MODES[1]:
                self.start_task()
            else:
                self.start_request(editing=mode == CHAT_MODES[2])
        return "break"

    def _append_chat_message(self, label: str, text: str, *, tag: str = "reply") -> None:
        view = self.result_view
        view.configure(state="normal")
        if view.tag_ranges("empty"):
            view.delete("1.0", "end")
        speaker_tags = ("speaker", "user_speaker") if tag == "user_message" else ("speaker",)
        view.insert("end", label + "\n", speaker_tags)
        if tag == "reply":
            append_reply(view, text.rstrip() + "\n")
        else:
            view.insert("end", text.rstrip() + "\n", (tag,))
            view.configure(state="disabled")
        view.see("end-1c")

    def _begin_chat_message(self, instruction: str, api_key: str, model_name: str, mode: str, *,
                            attachment: RunReference | None = None) -> None:
        self._hide_edit_preview()
        self.key_panel.pack_forget()
        instruction = instruction.replace(api_key, "［已隐藏 API Key］")
        self.pending_message = PendingMessage(instruction, model_name, mode)
        self.output_tabs.select(self.reply_tab)
        label = "你" if mode == CHAT_MODES[0] else f"你 · {mode}"
        if attachment is not None:
            label = f"你 · 运行输出 {attachment.file.name}"
        self._append_chat_message(label, instruction, tag="user_message")
        self.prompt.delete("1.0", "end")

    def _update_buttons(self) -> None:
        self.file_menu_button.configure(state="disabled" if self.busy else "normal")
        self.project_tree.set_busy(self.busy)
        composer_state = "disabled" if self.busy else "normal"
        self.mode_button.configure(state=composer_state)
        has_file = self.file_path is not None
        self.mode_menu.entryconfigure(CHAT_MODES[2], state="normal" if has_file else "disabled")
        if not has_file and self.chat_mode.get() == CHAT_MODES[2]:
            self.chat_mode.set(CHAT_MODES[0])
        self.model_button.configure(state=composer_state)
        self.key_button.configure(state=composer_state)
        self._update_composer()
        if self.busy:
            self._cancel_completion()
        self.source_editor.set_editable(self.draft is not None and not self.busy)
        self._update_question_scope()
        self._update_review_buttons()
        self._update_draft_buttons()
        self._update_run_buttons()
        self._update_completion_button()

    def _update_question_scope(self, _event=None) -> None:
        mode = self.chat_mode.get()
        if mode != CHAT_MODES[0]:
            self.run_attachment = None
        if self.run_attachment is not None:
            self.scope_label.pack_forget()
            self.run_attachment_label.configure(text=f"运行输出 · {self.run_attachment.file.name}")
            if not self.run_attachment_row.winfo_manager():
                self.run_attachment_row.pack(before=self.prompt, fill="x", padx=5, pady=(0, 2))
            return
        self.run_attachment_row.pack_forget()
        if self.file_path is None or mode == CHAT_MODES[1]:
            self.scope_label.pack_forget()
            return
        selection = self.source_editor.selection() if mode == CHAT_MODES[0] else None
        scope = f"第 {selection.line_label} 行" if selection is not None else self.file_label.get()
        self.question_scope.set(f"引用 · {scope}")
        if not self.scope_label.winfo_manager():
            self.scope_label.pack(before=self.prompt, fill="x", padx=5, pady=(0, 2))

    def _build_run_attachment(self, composer: ttk.Frame) -> None:
        self.run_attachment_row = ttk.Frame(composer, style="Composer.TFrame")
        ttk.Button(self.run_attachment_row, text="移除", width=0, style="TreeRefresh.TButton",
                   command=self._remove_run_attachment).pack(side="right")
        ttk.Button(self.run_attachment_row, text="查看", width=0, style="TreeRefresh.TButton",
                   command=self._inspect_run_attachment).pack(side="right")
        self.run_attachment_label = ttk.Label(self.run_attachment_row, width=1, style="Composer.TLabel")
        self.run_attachment_label.pack(side="left", fill="x", expand=True)

    def _attach_run_output(self) -> None:
        reference = self.last_run
        if reference is None or self.busy or is_env_file(reference.file):
            return
        self.chat_mode.set(CHAT_MODES[0])
        self.run_attachment = reference
        self._update_question_scope()
        self.output_tabs.select(self.reply_tab)
        if not self.prompt.get("1.0", "end-1c").strip():
            self.prompt.delete("1.0", "end")
            self.prompt.insert("1.0", "请解释这次运行的输出。")
        self.prompt.focus_set()

    def _remove_run_attachment(self) -> None:
        self.run_attachment = None
        self._update_question_scope()

    def _inspect_run_attachment(self) -> None:
        reference = self.run_attachment
        if reference is None:
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("运行输出引用")
        dialog.transient(self.root)
        size_window(dialog, (640, 390), (380, 260))
        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        close = ttk.Button(body, text="关闭", command=dialog.destroy)
        close.pack(side="bottom", anchor="e", pady=(8, 0))
        self._show(self._viewer(body, wrap="word"), reference.context())
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.grab_set()
        close.focus_set()

    def _reset_run_output(self) -> None:
        if self.script_stop is not None:
            self.script_stop.set()
        self.script_file = None
        self.script_capture = ""
        self.script_output_clipped = False
        self.last_run = None
        self._remove_run_attachment()
        self.editor_panes.forget(self.run_panel)
        self._show(self.run_output, "")
        self._set_script_status("")

    def _update_review_buttons(self) -> None:
        visible = self.output_tabs.select() == str(self.preview_tab)
        review_state = "normal" if self.pending_edit is not None and not self.busy and visible else "disabled"
        self.apply_button.configure(state=review_state)
        self.discard_button.configure(state=review_state)

    def _draft_modified(self) -> bool:
        return self.active_document is not None and self.active_document.modified()

    def _update_draft_buttons(self) -> None:
        dirty = self._draft_modified()
        self.save_file_button.configure(state="normal" if dirty and not self.busy else "disabled")
        self.editor_tabs.set_busy(self.busy)
        if self.active_document is not None:
            self.editor_tabs.set_dirty(self.active_document.draft.path.relative_to(self.workspace), dirty)

    def _source_changed(self) -> None:
        if self.pending_edit is not None and self._draft_modified():
            self._hide_edit_preview()
            self._update_review_buttons()
            self.status.set("文件内容已编辑，请重新生成修改预览。")
        self._update_draft_buttons()
        if self.source_editor.completion_revision != self.accepted_completion_revision:
            self._schedule_auto_completion()

    def _show_document(self, path: Path, original: bytes, content: str) -> None:
        document = self.active_document
        assert document is not None and document.draft.path == path
        self._cancel_completion()
        document.draft = SourceDraft(path, original, normalize_newlines(content))
        document.editor.show(content, editable=not self.busy, language=file_language(path), preserve_position=True)

    def _activate_document(self, document: OpenDocument | None) -> None:
        if document is not self.active_document:
            previous = self.active_document
            if previous is not None:
                relative = previous.draft.path.relative_to(self.workspace)
                self.editor_tabs.set_dirty(relative, previous.modified())
            self._cancel_completion()
            self.accepted_completion_revision = None
            self._hide_edit_preview()
            self.source_editor.grid_remove()
            self.active_document = document
            self.source_editor.grid(row=0, column=0, sticky="nsew")
        if document is None:
            self.file_label.set("未打开文件")
            self.language_label.set("")
            self.editor_tabs.select(None)
            self.project_tree.show_file(None)
        else:
            relative = document.draft.path.relative_to(self.workspace)
            self.file_label.set(relative.as_posix())
            self.language_label.set(file_language(document.draft.path))
            self.editor_tabs.select(relative)
            requested = document.requested
            self.project_tree.show_file(requested if requested.is_relative_to(self.workspace) else document.draft.path)
        self._update_buttons()

    def _clear_documents(self) -> None:
        self._activate_document(None)
        for path, document in self.open_documents.items():
            document.editor.destroy()
            self.editor_tabs.remove(path.relative_to(self.workspace))
        self.open_documents.clear()

    def _select_tab(self, relative: Path) -> bool:
        if self.busy or self.closing:
            return False
        document = self.open_documents[self.workspace / relative]
        self._activate_document(document)
        self.status.set(f"已打开 {self.file_label.get()}。")
        self._refresh_source()
        if document is self.active_document:
            self.source_view.focus_set()
            return True
        return False

    def _close_tab(self, relative: Path) -> bool:
        return self._close_document(self.workspace / relative)

    def _close_current_tab(self, _event=None) -> str:
        if self.active_document is not None:
            self._close_document(self.active_document.draft.path)
        return "break"

    def _close_document(self, path: Path) -> bool:
        if self.busy or self.closing or path not in self.open_documents:
            return False
        document = self.open_documents[path]
        if not self._can_close_document(document):
            return False
        self._remove_document(document)
        self.source_view.focus_set()
        return True

    def _remove_document(self, document: OpenDocument) -> None:
        path = document.draft.path
        if document is self.active_document:
            order = list(self.open_documents)
            index = order.index(path)
            neighbour = order[index + 1:index + 2] or order[max(0, index - 1):index]
            self._activate_document(self.open_documents[neighbour[0]] if neighbour else None)
        self.editor_tabs.remove(path.relative_to(self.workspace))
        document.editor.destroy()
        del self.open_documents[path]

    @staticmethod
    def _read_source(path: Path) -> tuple[bytes, str]:
        original = path.read_bytes()
        content = original.decode("utf-8-sig")
        if "\x00" in content:
            raise ValueError
        return original, content

    def save_file(self) -> bool:
        if self.active_document is None:
            return False
        return self._save_document(self.active_document)

    def _save_document(self, document: OpenDocument) -> bool:
        if self.busy:
            self.status.set("请先结束当前任务，再保存文件。")
            return False
        draft = document.draft
        content = document.editor.content()
        if content == draft.baseline:
            return True
        try:
            if document.requested.resolve() != draft.path:
                raise EditError
            original_text = draft.original.decode("utf-8-sig")
            updated = restore_line_endings(original_text, content)
            saved = save_edit(draft.path, draft.original, updated)
        except EditError:
            self.status.set("磁盘上的文件有改动，草稿已保留。")
            return False
        except (OSError, UnicodeError, RuntimeError):
            self.status.set("无法保存文件，草稿已保留。")
            return False
        document.draft = SourceDraft(draft.path, saved, content)
        relative = draft.path.relative_to(self.workspace)
        self.editor_tabs.set_dirty(relative, False)
        self._update_buttons()
        self.status.set(f"已保存 {relative.as_posix()}。")
        return True

    def _save_shortcut(self, _event) -> str:
        self.save_file()
        return "break"

    def _confirm_unsaved(self, document: OpenDocument) -> bool | None:
        name = document.draft.path.relative_to(self.workspace).as_posix()
        return messagebox.askyesnocancel(
            "未保存的修改", f"是否先保存 {name}？",
            detail="选择「否」会放弃这个文件的草稿。", parent=self.root,
        )

    def _can_close_document(self, document: OpenDocument) -> bool:
        if not document.modified():
            return True
        response = self._confirm_unsaved(document)
        return response is False or (response is True and self._save_document(document))

    def _finish_all_drafts(self) -> bool:
        return all(self._can_close_document(document) for document in self.open_documents.values())

    def _finish_draft(self) -> bool:
        document = self.active_document
        if document is None or not document.modified():
            return True
        response = self._confirm_unsaved(document)
        if response is None:
            return False
        if response:
            return self._save_document(document)
        draft = document.draft
        self._show_document(draft.path, draft.original, draft.baseline)
        self._update_draft_buttons()
        return True

    def open_workspace(self) -> None:
        if self.busy:
            return
        selected = filedialog.askdirectory(parent=self.root, initialdir=self.workspace, mustexist=True,
                                          title="打开项目文件夹")
        if not selected:
            return
        try:
            workspace = Path(selected).resolve(strict=True)
            with os.scandir(workspace) as entries:
                next(entries, None)
        except (OSError, RuntimeError):
            self.status.set("无法打开这个项目文件夹，请选择可读取的目录。")
            return
        if workspace == self.workspace:
            self.project_tree.reveal_root()
            self.status.set(f"当前项目「{workspace.name or workspace}」。")
            return
        if not self._finish_all_drafts():
            return

        self._clear_documents()
        self._close_project_windows()
        self.workspace = workspace
        self.workspace_label.set(workspace.name or str(workspace))
        self.workspace_path.set(str(workspace))
        self._load_python_options()
        self._reset_conversation()
        self.project_tree.set_workspace(workspace)
        self.status.set(f"已打开项目 {workspace.name or workspace}。")
        self._update_buttons()

    def open_file(self) -> None:
        if self.busy:
            return
        selected = filedialog.askopenfilename(parent=self.root, initialdir=self.workspace,
                                              title="打开项目文件",
                                              filetypes=[("Python、Markdown 和纯文本", ("*.py", "*.pyw", "*.pyi", "*.md", "*.markdown", "*.txt")),
                                                         ("所有文件", "*")])
        if selected:
            self._open_path(Path(selected))

    def open_search(self) -> None:
        if self.busy:
            return
        if self.search_window is None or not self.search_window.winfo_exists():
            self.search_window = ProjectSearchWindow(self.root, self.workspace, self._open_search_hit)
        else:
            self.search_window.lift()
            self.search_window.query.focus_set()

    def open_history(self) -> None:
        if self.history_window is None or not self.history_window.winfo_exists():
            self.history_window = TaskHistoryWindow(self.root, self.workspace)
        else:
            self.history_window.lift()
            self.history_window.reload()

    def _search_shortcut(self, _event) -> str:
        self.open_search()
        return "break"

    def _open_search_hit(self, hit: SearchHit) -> bool:
        if not self._open_path(hit.path):
            return False
        line = self.source_editor.go_to_line(hit.line)
        self.status.set(f"已打开 {self.file_label.get()} 第 {line} 行。")
        return True

    def _open_path(self, requested: Path) -> bool:
        if self.busy or self.closing:
            return False
        try:
            path = requested.resolve()
            if not path.is_relative_to(self.workspace):
                self.status.set("请先用「打开项目…」切换到该文件所在的项目。")
                return False
            document = self.open_documents.get(path)
            if document is None:
                original, content = self._read_source(path)
        except (OSError, ValueError, RuntimeError):
            self.status.set("无法打开文件，请选择可读取的 UTF-8 文本文件。")
            return False
        needs_refresh = document is not None
        if document is None:
            draft = SourceDraft(path, original, normalize_newlines(content))
            editor = self._new_source_editor()
            editor.show(content, editable=True, language=file_language(path))
            document = self.open_documents[path] = OpenDocument(requested, draft, editor)
            self.editor_tabs.add(path.relative_to(self.workspace))
        else:
            document.requested = requested
        self._activate_document(document)
        self.status.set(f"已打开 {self.file_label.get()}。")
        if needs_refresh:
            self._refresh_source()
        return self.active_document is document

    def _create_project_item(self, parent: Path, name: str, directory: bool) -> Path | None:
        if self.busy or self.closing:
            return None
        try:
            path = new_project_item_path(self.workspace, parent, name, directory=directory)
            if directory:
                path.mkdir()
            else:
                path.open("xb").close()
        except FileExistsError:
            self.status.set(f"该文件夹中已存在「{name}」。")
            return None
        except ValueError as error:
            self.status.set(str(error))
            return None
        except (OSError, RuntimeError):
            self.status.set("无法创建，请确认目标文件夹仍在项目内并且可写。")
            return None
        if directory:
            self.status.set(f"已新建文件夹「{path.relative_to(self.workspace).as_posix()}」。")
        return path

    def _open_created_file(self, path: Path) -> bool:
        if not self._open_path(path):
            return False
        self.source_view.focus_set()
        self.status.set(f"已新建文件「{path.relative_to(self.workspace).as_posix()}」。")
        return True

    def _refresh_project(self) -> None:
        if not self._finish_draft():
            return
        self._load_python_options()
        self.project_tree.refresh()
        self._refresh_source()

    def _load_python_options(self) -> None:
        self.python_options = python_interpreters(self.workspace)
        selected = self.python_selections.get(self.workspace)
        if selected is not None and selected.is_file():
            if selected not in self.python_options.values():
                self.python_options["自选解释器"] = selected
        else:
            selected = next(iter(self.python_options.values()), None)
        self.python_menu.delete(0, "end")
        for name, path in self.python_options.items():
            self.python_menu.add_radiobutton(label=f"{name}  ·  {path}", value=str(path), variable=self.python_path,
                                             command=partial(self._select_python, path))
        if self.python_options:
            self.python_menu.add_separator()
        self.python_menu.add_command(label="浏览 Python 解释器…", command=self.choose_python)
        self.python_path.set(str(selected) if selected is not None else "")
        name = next((name for name, path in self.python_options.items() if path == selected), "选择解释器…")
        self.python_label.set(f"Python 环境 · {name}")

    def _select_python(self, path: Path) -> None:
        self.python_selections[self.workspace] = path
        self._load_python_options()
        self._update_run_buttons()
        self.status.set(f"已选择 Python 解释器 {path}。")

    def choose_python(self) -> None:
        previous = self.python_path.get()
        selected = filedialog.askopenfilename(
            parent=self.root, initialdir=Path(previous).parent if previous else self.workspace,
            title="选择 Python 解释器", filetypes=[("Python 解释器", "python*"), ("所有文件", "*")],
        )
        if not selected:
            return
        path = Path(selected)
        name = path.stem if os.name == "nt" else path.name
        if not path.is_file() or (os.name == "nt" and path.suffix.casefold() != ".exe") or not re.fullmatch(
            r"python(?:\d+(?:\.\d+)*)?", name, re.IGNORECASE
        ):
            self.status.set("请选择 Python 解释器，例如虚拟环境里的 python.exe。")
            return
        self._select_python(path)

    def _update_run_buttons(self) -> None:
        can_run = self.draft is not None and file_extension(self.draft.path) in {".py", ".pyw"}
        available = not self.busy and self.script_stop is None and not self.closing
        self.run_file_button.configure(state="normal" if available and can_run and self.python_path.get() else "disabled")
        self.python_button.configure(state="normal" if available else "disabled")
        if self.language_label.get() == "Python":
            if not self.python_button.winfo_manager():
                self.python_button.pack(side="right")
        else:
            self.python_button.pack_forget()
        stopping = self.script_stop is not None and self.script_stop.is_set()
        self.stop_script_button.configure(state="normal" if self.script_stop is not None and not stopping else "disabled")
        self.hide_output_button.configure(state="normal" if self.script_stop is None else "disabled")
        if self.script_stop is not None:
            self.explain_output_button.pack_forget()
            if not self.stop_script_button.winfo_manager():
                self.stop_script_button.pack(before=self.script_status_label, side="right", padx=(4, 6))
        else:
            self.stop_script_button.pack_forget()
            if not self.explain_output_button.winfo_manager():
                self.explain_output_button.pack(before=self.script_status_label, side="right", padx=(4, 6))
        can_explain = self.last_run is not None and not is_env_file(self.last_run.file) and not self.busy
        self.explain_output_button.configure(state="normal" if can_explain else "disabled")

    def _set_script_status(self, summary: str, *, failed: bool = False) -> None:
        self.script_status.set(summary)
        title = f"{self.script_file.name} · {summary}" if self.script_file is not None else "运行输出"
        self.script_status_label.configure(text=title, foreground=ERROR if failed else MUTED)

    def run_current_file(self) -> None:
        draft = self.draft
        if self.busy or self.closing or self.script_stop is not None or draft is None or self.file_path is None:
            return
        if file_extension(draft.path) not in {".py", ".pyw"}:
            return
        selected = self.python_path.get()
        if not selected or not Path(selected).is_file():
            self.status.set("请先选择可用的 Python 解释器。")
            return
        if self._draft_modified() and not self.save_file():
            return
        try:
            script = self.file_path.resolve(strict=True)
            assert self.draft is not None
            if script != self.draft.path or script.read_bytes() != self.draft.original:
                self.status.set("磁盘上的文件已变化，请刷新后再运行。")
                return
        except (OSError, RuntimeError):
            self.status.set("无法读取要运行的 Python 文件，请重新打开。")
            return

        self.script_stop = Event()
        self.script_file = script.relative_to(self.workspace)
        self.script_capture = ""
        self.script_output_clipped = False
        self.last_run = None
        results: Queue[ScriptOutput | ScriptFinished] = Queue()
        if str(self.run_panel) not in map(str, self.editor_panes.panes()):
            self.editor_panes.add(self.run_panel, height=self._pixels(163), minsize=self._pixels(80), stretch="never")
        self._show(self.run_output, f"文件  {script.relative_to(self.workspace)}\n解释器  {selected}\n\n")
        self._set_script_status("正在运行…")
        self._update_run_buttons()
        Thread(target=self._run_script, args=(Path(selected), script, self.workspace, results, self.script_stop),
               daemon=True).start()
        self.root.after(60, self._poll_script, results)

    @staticmethod
    def _run_script(interpreter: Path, script: Path, workspace: Path, results: Queue[ScriptOutput | ScriptFinished],
                    stop: Event) -> None:
        try:
            exit_code = run_python_file(
                interpreter, script, workspace, lambda text: results.put(ScriptOutput(text)), stop,
                error_output=lambda text: results.put(ScriptOutput(text, failed=True)),
            )
        except (OSError, ValueError) as error:
            results.put(ScriptFinished(error=f"无法运行 Python 文件。{error}"))
        else:
            results.put(ScriptFinished(exit_code=exit_code))

    def _poll_script(self, results: Queue[ScriptOutput | ScriptFinished]) -> None:
        messages = []
        finished = None
        for _ in range(30):
            try:
                result = results.get_nowait()
            except Empty:
                break
            if isinstance(result, ScriptFinished):
                finished = result
                break
            messages.append(result)
        if self.script_file is None:
            messages.clear()
        if finished is not None and self.script_file is not None:
            failed = False
            if finished.error:
                status = "运行失败"
                failed = True
                messages.append(ScriptOutput(f"\n{finished.error}", failed=True))
            elif self.script_stop is not None and self.script_stop.is_set():
                status = "已停止"
            elif finished.exit_code != 0:
                status = "运行失败"
                failed = True
            else:
                status = "运行成功"
            summary = status
            if finished.exit_code is not None and status != "已停止":
                summary = f"{status} · 退出码 {finished.exit_code}"
            self._capture_run_output(messages)
            output = self.script_capture
            if self.script_output_clipped:
                output = "[输出过长，已保留末尾]\n" + output
            key = self.api_key.get().strip()
            if key:
                output = output.replace(key, "［已隐藏 API Key］")
            self.last_run = RunReference(self.script_file, status, finished.exit_code, output)
            messages.append(ScriptOutput(f"\n[{summary}]\n", failed=failed))
            self._set_script_status(summary, failed=failed)
        elif messages:
            self._capture_run_output(messages)
        if finished is not None:
            self.script_stop = None
            self._update_run_buttons()
        if messages:
            self.run_output.configure(state="normal")
            for message in messages:
                tags = ("error",) if message.failed else ()
                self.run_output.insert("end", message.text, tags)
            length, = self.run_output.count("1.0", "end-1c", "chars") or (0,)
            if length > RUN_OUTPUT_LIMIT:
                self.run_output.delete("1.0", f"1.0 + {length - RUN_OUTPUT_LIMIT} chars")
            self.run_output.configure(state="disabled")
            self.run_output.see("end")
        if finished is None:
            self.root.after(60, self._poll_script, results)
        else:
            self._close_if_finished()

    def _capture_run_output(self, messages: list[ScriptOutput]) -> None:
        captured = self.script_capture + "".join(message.text for message in messages)
        if len(captured) > RUN_REFERENCE_LIMIT:
            self.script_output_clipped = True
        self.script_capture = captured[-RUN_REFERENCE_LIMIT:]

    def stop_script(self) -> None:
        if self.script_stop is not None:
            self.script_stop.set()
            if self.script_file is not None:
                self._set_script_status("正在停止…")
            self._update_run_buttons()

    def _update_completion_button(self) -> None:
        if self.language_label.get() == "Python":
            if not self.auto_completion_button.winfo_manager():
                self.auto_completion_button.pack(side="left", before=self.save_file_button, padx=(0, 6))
        else:
            self.auto_completion_button.pack_forget()

    def _toggle_auto_completion(self) -> None:
        self._cancel_completion()
        if not self.auto_completion_enabled.get():
            self.status.set("自动补全已关闭。")
            return
        if self.draft is not None and not self.busy:
            self.source_view.focus_set()
        if self.api_key.get().strip():
            self.status.set("自动补全已开启。输入代码后停顿片刻，即可查看建议。")
        else:
            self.status.set("自动补全已开启。请在右侧填写 DeepSeek API Key。")

    def _can_auto_complete(self) -> bool:
        draft, requested = self.draft, self.file_path
        return bool(
            self.auto_completion_enabled.get() and not self.busy and not self.closing
            and draft is not None and requested is not None and self.language_label.get() == "Python"
            and not is_env_file(requested) and not is_env_file(draft.path) and self.api_key.get().strip()
            and self.source_view.focus_get() == self.source_view and self.source_editor.selection() is None
        )

    def _schedule_auto_completion(self) -> None:
        self._cancel_completion()
        draft = self.draft
        if draft is None or not self._can_auto_complete():
            return
        context = CompletionContext(draft.path, self.source_view.index("insert"), self.source_editor.completion_revision)
        self.completion_context = context
        self.completion_timer = self.root.after(AUTO_COMPLETION_DELAY_MS, self._start_auto_completion, context)

    def _start_auto_completion(self, context: CompletionContext) -> None:
        if self.completion_context is not context:
            return
        self.completion_timer = None
        if not self._completion_is_current(context):
            self._cancel_completion()
            return
        if self.completion_in_flight:
            # The running request's poll resumes the latest ready edit when it returns.
            return
        requested = self.file_path
        try:
            if requested is None or requested.resolve(strict=True) != context.path:
                raise OSError
        except (OSError, RuntimeError):
            self._cancel_completion()
            self.status.set("文件路径已发生变化，请重新打开后再补全。")
            return

        caret = context.caret
        prefix = self.source_view.get(f"{caret} - {COMPLETION_PREFIX_BYTES} chars", caret)
        suffix_end = self.source_view.index(f"{caret} + {COMPLETION_SUFFIX_BYTES} chars")
        if self.source_view.compare(suffix_end, ">", "end-1c"):
            suffix_end = "end-1c"
        suffix = self.source_view.get(caret, suffix_end)
        # UTF-8 limits keep the request small even when the surrounding code has non-ASCII text.
        prefix = prefix.encode("utf-8", errors="ignore")[-COMPLETION_PREFIX_BYTES:].decode("utf-8", errors="ignore")
        suffix = suffix.encode("utf-8", errors="ignore")[:COMPLETION_SUFFIX_BYTES].decode("utf-8", errors="ignore")
        if not prefix.strip() and not suffix.strip():
            self._cancel_completion()
            return
        key = self.api_key.get().strip()
        self.completion_in_flight = True
        if self.completion_accept_on_arrival is not context:
            self.status.set(COMPLETION_WAITING)
        results: Queue[str | Exception] = Queue()
        Thread(target=self._request_code_completion, args=(key, prefix, suffix, results), daemon=True).start()
        self.root.after(55, self._poll_code_completion, context, results)

    @staticmethod
    def _request_code_completion(key: str, prefix: str, suffix: str, results: Queue[str | Exception]) -> None:
        try:
            result = complete_code(key, prefix, suffix)
        except DeepSeekError as error:
            results.put(error)
        except Exception:
            results.put(RuntimeError("补全请求失败，请稍后重试。"))
        else:
            results.put(result)

    def _completion_is_current(self, context: CompletionContext) -> bool:
        return (self._can_auto_complete() and self.draft is not None and self.draft.path == context.path
                and self.source_editor.completion_revision == context.revision
                and self.source_view.index("insert") == context.caret)

    def _check_completion_context(self, _event=None) -> None:
        context = self.completion_context
        if context is not None and not self._completion_is_current(context):
            self._cancel_completion()

    def _poll_code_completion(self, context: CompletionContext, results: Queue[str | Exception]) -> None:
        try:
            result = results.get_nowait()
        except Empty:
            self.root.after(55, self._poll_code_completion, context, results)
            return

        self.completion_in_flight = False
        pending = self.completion_context
        if pending is not context:
            if pending is not None and self.completion_timer is None:
                self._start_auto_completion(pending)
            return
        if not self._completion_is_current(context):
            self._cancel_completion()
            return
        if isinstance(result, Exception):
            self._cancel_completion()
            self.status.set(str(result))
        elif not result.strip():
            self._cancel_completion()
            self.status.set("DeepSeek 没有给出补全建议。")
        elif self.source_editor.show_completion(result):
            if self.completion_accept_on_arrival is context:
                self._accept_completion()
            else:
                self.status.set(COMPLETION_READY)
        else:
            self._cancel_completion()
            self.status.set("补全位置不在可见区域，请回到光标处再试。")

    def _cancel_completion(self, _event=None) -> None:
        if self.completion_timer is not None:
            self.root.after_cancel(self.completion_timer)
            self.completion_timer = None
        self.completion_accept_on_arrival = None
        if self.completion_context is None:
            return
        self.completion_context = None
        self.source_editor.hide_completion()
        if self.status.get() in {COMPLETION_WAITING, COMPLETION_ACCEPTING, COMPLETION_READY}:
            self.status.set("自动补全已开启。" if self.auto_completion_enabled.get() else "自动补全已关闭。")

    def _accept_completion(self, _event=None) -> str | None:
        context = self.completion_context
        if context is None or not self._completion_is_current(context):
            return None
        if not self.source_editor.has_completion:
            # Stop the Text widget's default indent while this exact completion is pending.
            self.completion_accept_on_arrival = context
            self.status.set(COMPLETION_ACCEPTING)
            return "break"
        suggestion = self.source_editor.take_completion()
        if suggestion is None:
            self._cancel_completion()
            return "break"
        self._cancel_completion()
        self.source_view.edit_separator()
        self.source_view.insert(context.caret, suggestion)
        self.accepted_completion_revision = self.source_editor.completion_revision
        self.source_view.edit_separator()
        self.source_view.see("insert")
        self.status.set("已插入补全，按 Ctrl+S 保存。")
        return "break"

    def _hide_completion_shortcut(self, _event=None) -> str | None:
        if self.completion_context is None:
            return None
        self._cancel_completion()
        return "break"

    def start_request(self, *, editing: bool) -> None:
        attachment = self.run_attachment if not editing else None
        requested = self.file_path if attachment is None else None
        if self.busy or (editing and requested is None):
            return
        api_key = self.api_key.get().strip()
        instruction = self.prompt.get("1.0", "end-1c").strip()
        if not instruction:
            return
        if not api_key:
            self.status.set("请输入 DeepSeek API Key，再发送消息。")
            self._open_key_panel()
            return

        model_name = self.chat_model.get()
        model = CHAT_MODELS[model_name]
        ask = partial(self._ask_question, api_key, instruction, model=model, conversation=tuple(self.chat_context),
                      attachment=attachment)
        request = partial(ask, "", "")
        status = (f"正在等待 {model_name}，引用 {attachment.file.name} 的运行输出。" if attachment is not None
                  else f"正在等待 {model_name} 回复。")
        if requested is not None:
            try:
                path = requested.resolve()
                if not path.is_relative_to(self.workspace):
                    self.status.set("请选择项目文件夹内的文件。")
                    return
                if is_env_file(requested) or is_env_file(path):
                    self.status.set(".env 或 .env.* 可能包含密钥，请换一个文件。")
                    return
                file_name = path.relative_to(self.workspace).as_posix()
                selection = self.source_editor.selection() if not editing else None
                if selection is not None:
                    selected_text = self.source_view.get(selection.start, selection.end)
                    request = partial(ask, file_name, selected_text, selection)
                    status = f"正在询问 {file_name} 第 {selection.line_label} 行的代码。"
                else:
                    if not self._finish_draft():
                        return
                    original = path.read_bytes()
                    content = original.decode("utf-8-sig")
                    if self.draft is None or self.draft.original != original or self.draft.path != path:
                        self._show_document(path, original, content)
                    if editing:
                        request = partial(self._suggest_edit, path, original, content, api_key, instruction, model=model)
                    else:
                        request = partial(ask, file_name, content)
                    status = f"正在等待 {model_name}，引用 {file_name}。"
            except (OSError, UnicodeError, RuntimeError):
                self.status.set("无法读取当前文件，请重新打开。")
                return

        mode = CHAT_MODES[2] if editing else CHAT_MODES[0]
        self._begin_chat_message(instruction, api_key, model_name, mode, attachment=attachment)
        if attachment is not None:
            self._remove_run_attachment()
        self.busy = True
        self._update_buttons()
        self.status.set(status)
        Thread(target=self._request, args=(request,), daemon=True).start()
        self.root.after(60, self._poll)

    def _ask_question(self, api_key: str, instruction: str, file_name: str, content: str,
                      selection: SourceSelection | None = None, *, model: str,
                      conversation: tuple[tuple[str, str], ...], attachment: RunReference | None = None) -> str:
        if selection is None:
            source = numbered_lines(content)
            selected_lines = ""
        else:
            lines = content.removesuffix("\n").split("\n")
            source = numbered_lines(lines, start=selection.first_line)
            selected_lines = selection.line_label
        return ask_deepseek(api_key, instruction, file_name, source, selected_lines=selected_lines,
                            model=model, conversation=conversation,
                            run_output=attachment.context() if attachment is not None else "")

    def _suggest_edit(self, path: Path, original: bytes, content: str, api_key: str, instruction: str, *,
                      model: str) -> EditPreview:
        file_name = path.relative_to(self.workspace).as_posix()
        old, new = suggest_edit(api_key, instruction, file_name, normalize_newlines(content), model=model)
        updated = replace_once(content, old, new)
        return EditPreview(path, original, updated, preview_diff(content, updated, file_name))

    def _request(self, action: Callable[[], str | EditPreview]) -> None:
        try:
            result = action()
        except (DeepSeekError, EditError) as error:
            result = error
        except Exception:
            result = RuntimeError("请求未完成。请检查输入后重试。")
        self.results.put(result)

    def start_task(self) -> None:
        if self.busy:
            return
        api_key = self.api_key.get().strip()
        instruction = self.prompt.get("1.0", "end-1c").strip()
        if not instruction:
            return
        if not api_key:
            self.status.set("请输入 DeepSeek API Key，再发送任务。")
            self._open_key_panel()
            return
        if not self._finish_draft():
            return
        stop = Event()
        self.task_stop = stop
        self.active_task_record = ActiveTaskRecord(instruction, api_key, datetime.now(timezone.utc).isoformat())
        model_name = self.chat_model.get()
        self._begin_chat_message(instruction, api_key, model_name, CHAT_MODES[1])
        self._show(self.log_view, "")
        self.busy = True
        self._update_buttons()
        self.status.set("任务运行中。")
        selected = self.python_path.get()
        interpreter = Path(selected) if selected else None
        Thread(target=self._run_task, args=(api_key, instruction, stop, interpreter, CHAT_MODELS[model_name]),
               daemon=True).start()
        self.root.after(60, self._poll)

    def _run_task(self, api_key: str, instruction: str, stop: Event, interpreter: Path | None, model: str) -> None:
        def confirm(preview: str, *, command: bool = False) -> bool:
            decision: Queue[bool] = Queue()
            self.results.put(TaskReview(preview, decision, command))
            while not stop.is_set():
                try:
                    allowed = decision.get(timeout=0.1)
                except Empty:
                    continue
                if allowed:
                    return True
                break
            raise CancelledError

        try:
            result = run_agent(self.workspace, api_key, instruction, confirm,
                               lambda text: self.results.put(TaskLog(text)), stop=stop,
                               on_create=lambda path: self.results.put(FileCreated(path)),
                               confirm_command=partial(confirm, command=True), interpreter=interpreter,
                               report_error=lambda text: self.results.put(TaskLog(text, failed=True)), model=model)
        except (DeepSeekError, CancelledError) as error:
            result = error
        except Exception:
            result = RuntimeError("任务未完成，请查看已有记录后重试。")
        self.results.put(result)

    def _show_task_review(self, review: TaskReview) -> None:
        if self.task_stop is None or self.task_stop.is_set():
            return
        dialog = tk.Toplevel(self.root)
        self.review_window = dialog
        dialog.title("确认执行命令" if review.command else "确认文件变更")
        size_window(dialog, (730, 460), (480, 280))
        dialog.transient(self.root)

        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        label = "核对命令和工作目录" if review.command else "核对文件路径和内容"
        ttk.Label(body, text=label, style="Section.TLabel").pack(anchor="w", pady=(0, 8))
        view = self._viewer(body, wrap="none")
        if not review.command:
            self._diff_colors(view)
        self._show(view, review.preview, diff=not review.command)
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(10, 0))

        def choose(allow: bool) -> None:
            self.review_window = None
            dialog.destroy()
            self.status.set("任务运行中。" if allow else "正在结束任务…")
            review.decision.put(allow)

        label = "执行命令" if review.command else "确认保存"
        ttk.Button(actions, text=label, style="Accent.TButton", command=lambda: choose(True)).pack(
            side="right", padx=(8, 0)
        )
        cancel = ttk.Button(actions, text="取消任务", command=lambda: choose(False))
        cancel.pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", lambda: choose(False))
        dialog.bind("<Escape>", lambda _event: choose(False))
        dialog.grab_set()
        cancel.focus_set()
        self.status.set("等待确认执行命令。" if review.command else "等待确认文件变更。")

    def stop_task(self) -> None:
        if self.task_stop is None:
            return
        self.task_stop.set()
        if self.review_window is not None:
            self.review_window.destroy()
            self.review_window = None
        self.status.set("正在停止任务…")
        self._update_buttons()

    def close(self) -> None:
        if self.closing:
            return
        if not self._finish_all_drafts():
            return
        self._close_project_windows()
        self.closing = True
        self._cancel_completion()
        if self.task_stop is not None:
            self.stop_task()
        self.stop_script()
        self._close_if_finished()

    def _close_if_finished(self) -> None:
        if self.closing and self.task_stop is None and self.script_stop is None:
            self.root.destroy()

    def _close_project_windows(self) -> None:
        if self.search_window is not None and self.search_window.winfo_exists():
            self.search_window.close()
        self.search_window = None
        if self.history_window is not None and self.history_window.winfo_exists():
            self.history_window.destroy()
        self.history_window = None

    def _poll(self) -> None:
        while True:
            try:
                result = self.results.get_nowait()
            except Empty:
                self.root.after(60, self._poll)
                return
            if isinstance(result, TaskLog):
                self._append_task_log(result.text, failed=result.failed)
            elif isinstance(result, TaskReview):
                self._show_task_review(result)
            elif isinstance(result, FileCreated):
                self.project_tree.refresh()
                self.project_tree.show_file(result.path, select=False)
            else:
                break

        self.busy = False
        message, self.pending_message = self.pending_message, None
        model_name = message.model_name if message is not None else self.chat_model.get()
        if self.task_stop is not None:
            self.task_stop = None
            reply = ""
            if isinstance(result, CancelledError):
                state = "stopped"
                self._append_task_log("\n任务已停止。")
                self._append_chat_message(model_name, "任务已停止。", tag="chat_note")
                self.status.set("任务已停止。")
            elif isinstance(result, Exception):
                state = "interrupted"
                self._append_task_log(f"\n任务中断。{result}", failed=True)
                self._append_chat_message(model_name, f"任务中断。{result}", tag="chat_error")
                self.status.set("任务中断，已完成的步骤见「工具日志」。")
            else:
                state = "completed"
                reply = result
                self._append_chat_message(model_name, reply)
                self.output_tabs.select(self.reply_tab)
                self.status.set("任务已结束。")
            self._save_history(state, reply)
            if self.closing:
                self._close_if_finished()
                return
            self._refresh_project()
        elif isinstance(result, EditPreview):
            self.pending_edit = result
            self._append_chat_message(model_name, "修改建议已生成，可打开「修改预览」查看差异。", tag="chat_note")
            self._show(self.preview_view, result.diff, diff=True)
            self.output_tabs.add(self.preview_tab)
            self.output_tabs.select(self.preview_tab)
            self.status.set("请核对差异。点击「应用修改」才会写入文件。")
        elif isinstance(result, Exception):
            self._append_chat_message(model_name, str(result), tag="chat_error")
            self.status.set(str(result))
        else:
            self._append_chat_message(model_name, result)
            if message is not None and message.mode == CHAT_MODES[0]:
                self.chat_context.append((message.instruction[:2500], result[:4000]))
                del self.chat_context[:-CHAT_CONTEXT_TURNS]
            self.status.set("已收到 DeepSeek 回复。")
        self._update_buttons()

    def _save_history(self, state: str, reply: str) -> None:
        task = self.active_task_record
        self.active_task_record = None
        if task is None:
            return
        logs = self.log_view.get("1.0", "end-1c").rstrip()
        transcript = "\n\n".join(part for part in (logs, reply.rstrip()) if part)
        record = TaskRecord(
            started_at=task.started_at,
            state=state,
            instruction=task.instruction.replace(task.api_key, "［已隐藏 API Key］"),
            transcript=transcript.replace(task.api_key, "［已隐藏 API Key］"),
        )
        try:
            save_task_record(self.workspace, record)
        except (OSError, UnicodeError, RuntimeError):
            self._append_task_log("无法保存本次任务历史。")
            self.status.set("本次任务历史保存失败，记录可在「工具日志」中查看。")
            return
        if self.history_window is not None and self.history_window.winfo_exists():
            self.history_window.reload()

    def _refresh_source(self) -> None:
        document = self.active_document
        if document is None:
            return
        draft = document.draft
        try:
            path = document.requested.resolve(strict=True)
            if path != draft.path:
                raise OSError
            original, content = self._read_source(path)
        except (OSError, ValueError, RuntimeError):
            if document.modified():
                self.status.set("无法重新读取文件，标签页中的草稿已保留。")
            else:
                self._remove_document(document)
                self.status.set("文件已移动或无法读取，已关闭该标签页。")
            return
        if self.pending_edit is not None and self.pending_edit.original != original:
            self._hide_edit_preview()
        if draft.original != original:
            if document.modified():
                self.status.set("磁盘上的文件有改动，标签页中的草稿已保留。")
            else:
                self._show_document(path, original, content)
        self._update_buttons()

    def apply_edit(self) -> None:
        preview = self.pending_edit
        if self.busy or preview is None:
            return
        if self._draft_modified():
            self._source_changed()
            return
        self._hide_edit_preview()
        self._update_buttons()
        try:
            if self.file_path is None or self.file_path.resolve(strict=True) != preview.path:
                raise EditError("文件路径已变化，请重新生成修改预览。")
            saved = save_edit(preview.path, preview.original, preview.updated)
        except EditError as error:
            self.status.set(str(error))
        except (OSError, RuntimeError):
            self.status.set("无法保存修改，请检查文件是否可写。")
        else:
            self._show_document(preview.path, saved, preview.updated)
            self._update_buttons()
            self.status.set(f"已保存 {self.file_label.get()}。")

    def discard_edit(self) -> None:
        if self.pending_edit is None:
            return
        self._hide_edit_preview()
        self.status.set("已取消修改。")
        self._update_buttons()


def main() -> None:
    enable_windows_dpi_awareness()
    root = tk.Tk()
    DesktopAssistant(root, Path.cwd())
    root.mainloop()


if __name__ == "__main__":
    main()
