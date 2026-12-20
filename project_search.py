import re
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import ttk

from desktop_theme import size_window
from file_edit import normalize_newlines
from project_paths import project_items


RESULT_LIMIT = 200
FILE_LIMIT = 1024 * 1024


@dataclass(frozen=True)
class SearchHit:
    path: Path
    line: int
    excerpt: str


def search_project(workspace: Path, query: str, stop: Event) -> tuple[list[SearchHit], bool]:
    if not query or stop.is_set():
        return [], False
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    results = []
    pending = [workspace]

    while pending and not stop.is_set():
        directory = pending.pop()
        try:
            entries = project_items(workspace, directory)
        except (OSError, RuntimeError):
            continue
        folders = []
        for path, kind in entries:
            if stop.is_set():
                return results, False
            if kind == "directory":
                folders.append(path)
                continue
            try:
                if path.resolve() != path:
                    continue
                with path.open("rb") as source:
                    data = source.read(FILE_LIMIT + 1)
                if len(data) > FILE_LIMIT or b"\x00" in data:
                    continue
                content = normalize_newlines(data.decode("utf-8-sig"))
            except (OSError, UnicodeError, RuntimeError):
                continue
            for number, line in enumerate(content.split("\n"), start=1):
                if stop.is_set():
                    return results, False
                match = pattern.search(line)
                if match is None:
                    continue
                if len(results) == RESULT_LIMIT:
                    return results, True
                start = max(0, match.start() - 38)
                end = start + 160
                excerpt = line[start:end].replace("\t", " ").strip()
                if start:
                    excerpt = "…" + excerpt
                if end < len(line):
                    excerpt += "…"
                results.append(SearchHit(path, number, excerpt))
        pending.extend(reversed(folders))
    return results, False


class ProjectSearchWindow(tk.Toplevel):
    def __init__(self, parent: tk.Tk, workspace: Path, open_hit: Callable[[SearchHit], bool]) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.open_hit = open_hit
        self.stop = Event()
        self.poll_job: str | None = None
        self.hits: list[SearchHit] = []
        self.title("搜索项目")
        size_window(self, (820, 430), (490, 290))
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _event: self.close())

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x", pady=(0, 9))
        ttk.Label(toolbar, text="搜索文字").pack(side="left", padx=(0, 8))
        self.query = ttk.Entry(toolbar)
        self.query.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(toolbar, text="搜索", width=0, style="Accent.TButton", command=self.start).pack(side="right")
        self.query.bind("<Return>", lambda _event: self.start())

        results = ttk.Frame(body)
        results.pack(fill="both", expand=True)
        results.columnconfigure(0, weight=1)
        results.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(results, columns=("file", "line", "excerpt"), show="headings",
                                  selectmode="browse", style="Project.Treeview")
        self.table.heading("file", text="文件")
        self.table.heading("line", text="行号")
        self.table.heading("excerpt", text="匹配内容")
        self.table.column("file", width=235, minwidth=130)
        self.table.column("line", width=54, minwidth=54, stretch=False, anchor="e")
        self.table.column("excerpt", width=410, minwidth=145)
        self.table.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(results, orient="vertical", command=self.table.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.bind("<Double-1>", self._open_clicked)
        self.table.bind("<Return>", lambda _event: self._open_selected())
        self.status = tk.StringVar(self, value="搜索已保存的项目文件。双击结果跳转到对应行。")
        ttk.Label(body, textvariable=self.status, style="Muted.TLabel").pack(anchor="w", pady=(10, 0))
        self.query.focus_set()

    def start(self) -> None:
        query = self.query.get()
        if not query:
            self.status.set("请输入要搜索的文字。")
            return
        self._cancel_search()
        self.stop = Event()
        stop = self.stop
        self.hits = []
        self.table.delete(*self.table.get_children())
        self.status.set("正在搜索项目…")
        replies: Queue[tuple[list[SearchHit], bool] | Exception] = Queue()

        def search() -> None:
            try:
                replies.put(search_project(self.workspace, query, stop))
            except Exception as error:
                replies.put(error)

        Thread(target=search, daemon=True).start()
        self.poll_job = self.after(50, self._poll, replies)

    def _poll(self, replies: Queue[tuple[list[SearchHit], bool] | Exception]) -> None:
        self.poll_job = None
        try:
            outcome = replies.get_nowait()
        except Empty:
            self.poll_job = self.after(50, self._poll, replies)
            return
        if isinstance(outcome, Exception):
            self.status.set("搜索失败，请重试。")
            return
        self.hits, capped = outcome
        for index, hit in enumerate(self.hits):
            self.table.insert("", "end", iid=str(index), values=(
                hit.path.relative_to(self.workspace).as_posix(), hit.line, hit.excerpt,
            ))
        if capped:
            self.status.set(f"显示前 {RESULT_LIMIT} 条匹配。可以缩小关键词范围。")
        elif self.hits:
            self.status.set(f"找到 {len(self.hits)} 条匹配。双击结果跳转。")
        else:
            self.status.set("未找到匹配内容。")

    def _open_clicked(self, event) -> None:
        if self.table.identify_row(event.y):
            self._open_selected()

    def _open_selected(self) -> None:
        selection = self.table.selection()
        if selection and self.open_hit(self.hits[int(selection[0])]):
            self.close()

    def _cancel_search(self) -> None:
        self.stop.set()
        if self.poll_job is not None:
            self.after_cancel(self.poll_job)
            self.poll_job = None

    def close(self) -> None:
        self._cancel_search()
        self.destroy()
