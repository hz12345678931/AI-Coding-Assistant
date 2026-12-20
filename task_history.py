import json
import tkinter as tk
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from uuid import uuid4

from desktop_theme import EDGE, EDITOR, INK, SELECT, size_window
from file_edit import save_new_file
from project_paths import HISTORY_DIRECTORY


STATUS_LABELS = {"completed": "已结束", "stopped": "已停止", "interrupted": "中断"}


@dataclass(frozen=True)
class TaskRecord:
    started_at: str
    state: str
    instruction: str
    transcript: str


def _history_path(workspace: Path) -> Path:
    path = workspace / HISTORY_DIRECTORY
    if path.resolve() != path:
        raise OSError("The project history directory points to a different location.")
    return path


def save_task_record(workspace: Path, record: TaskRecord) -> None:
    started = datetime.fromisoformat(record.started_at)
    file_name = f"{started:%Y%m%dT%H%M%S%f}-{uuid4().hex}.json"
    data = json.dumps(asdict(record), ensure_ascii=False).encode("utf-8")
    save_new_file(_history_path(workspace) / file_name, data)


def load_task_records(workspace: Path) -> dict[str, TaskRecord]:
    history = _history_path(workspace)
    if not history.is_dir():
        return {}
    records = {}
    for path in sorted(history.glob("*.json"), reverse=True):
        try:
            if path.resolve() != path:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            record = TaskRecord(**data)
            if (
                record.state not in STATUS_LABELS
                or not isinstance(record.instruction, str)
                or not isinstance(record.transcript, str)
                or datetime.fromisoformat(record.started_at).tzinfo is None
            ):
                continue
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
        records[path.name] = record
    return records


class TaskHistoryWindow(tk.Toplevel):
    def __init__(self, parent: tk.Tk, workspace: Path) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.records: dict[str, TaskRecord] = {}
        self.title("任务历史")
        size_window(self, (1000, 510), (650, 315))
        self.transient(parent)
        self.bind("<Escape>", lambda _event: self.destroy())

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x", pady=(0, 8))
        self.status = tk.StringVar(self)
        ttk.Label(toolbar, textvariable=self.status, style="Muted.TLabel").pack(side="left")
        ttk.Button(toolbar, text="刷新", width=0, command=self.reload).pack(side="right")

        panes = tk.PanedWindow(body, orient="horizontal", background=EDGE,
                               sashwidth=5, sashrelief="groove", borderwidth=0)
        panes.pack(fill="both", expand=True)
        listing = ttk.Frame(panes)
        details = ttk.Frame(panes)
        panes.add(listing, width=435, minsize=285, stretch="always")
        panes.add(details, width=510, minsize=240, stretch="always")

        self.table = ttk.Treeview(listing, columns=("time", "state", "task"), show="headings",
                                  selectmode="browse", style="Project.Treeview")
        self.table.heading("time", text="开始时间")
        self.table.heading("state", text="状态")
        self.table.heading("task", text="任务")
        self.table.column("time", width=150, minwidth=130, stretch=False)
        self.table.column("state", width=65, minwidth=55, stretch=False)
        self.table.column("task", width=190, minwidth=65)
        vertical = ttk.Scrollbar(listing, orient="vertical", command=self.table.yview)
        vertical.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=vertical.set)
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self._show_selected)

        self.detail = tk.Text(details, state="disabled", wrap="word", width=1, height=1,
                              font=("Consolas", 11), padx=10, pady=7, relief="flat",
                              background=EDITOR, foreground=INK, selectbackground=SELECT, highlightthickness=0)
        vertical = ttk.Scrollbar(details, orient="vertical", command=self.detail.yview)
        vertical.pack(side="right", fill="y")
        self.detail.configure(yscrollcommand=vertical.set)
        self.detail.pack(side="left", fill="both", expand=True, padx=(4, 0))
        self.reload()

    def reload(self) -> None:
        selected = self.table.selection()
        try:
            self.records = load_task_records(self.workspace)
        except (OSError, RuntimeError):
            self.status.set("无法读取任务历史。")
            return
        self.table.delete(*self.table.get_children())
        for name, record in self.records.items():
            started = datetime.fromisoformat(record.started_at).astimezone()
            self.table.insert("", "end", iid=name, values=(
                started.strftime("%Y-%m-%d %H:%M"), STATUS_LABELS[record.state],
                record.instruction.splitlines()[0] if record.instruction else "",
            ))
        if self.records:
            item = selected[0] if selected and selected[0] in self.records else next(iter(self.records))
            self.table.selection_set(item)
            self.table.see(item)
            self.status.set(f"{len(self.records)} 条本地任务记录")
        else:
            self.status.set("还没有本地任务记录。")
        self._show_selected()

    def _show_selected(self, _event=None) -> None:
        selection = self.table.selection()
        record = self.records.get(selection[0]) if selection else None
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if record is not None:
            self.detail.insert("1.0", f"任务要求\n{record.instruction}\n\n{record.transcript}")
        self.detail.configure(state="disabled")
