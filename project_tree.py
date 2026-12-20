import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk

from desktop_theme import ACCENT, EDITOR, INK, MUTED, PANEL, display_scale, update_scrollbar
from project_icons import make_project_icons
from project_paths import project_items
from source_editor import file_language


FILE_ICONS = {"Python": "python", "Markdown": "markdown"}
ROOT_NODE = "."


class ProjectTree(ttk.Frame):
    def __init__(
        self,
        parent: tk.PanedWindow,
        workspace: Path,
        open_file: Callable[[Path], bool],
        refresh_project: Callable[[], None],
        *,
        create_item: Callable[[Path, str, bool], Path | None],
        open_created_file: Callable[[Path], bool] | None = None,
        search_project: Callable[[], None],
    ) -> None:
        super().__init__(parent, padding=(0, 0, 8, 0))
        self.workspace = workspace
        self.open_file = open_file
        self.open_created_file = open_created_file or open_file
        self.create_item = create_item
        self.active_file: Path | None = None
        self.busy = False
        self.icons = make_project_icons(self)
        self._creation_target: tuple[Path, bool] | None = None
        self._pending_name = tk.StringVar(self)
        self._destination_text = tk.StringVar(self)
        self._hint_after: str | None = None
        self._hint: tk.Toplevel | None = None

        style = ttk.Style(self)
        style.configure("ProjectAction.TButton", padding=(2, 3))
        style.configure("ProjectInline.TFrame", background=EDITOR)
        style.configure("ProjectInline.TLabel", background=EDITOR)
        style.configure("ProjectDestination.TLabel", background=EDITOR, foreground=MUTED)
        style.map("ProjectInline.TEntry", bordercolor=[("focus", ACCENT)])

        header = ttk.Frame(self)
        header.pack(fill="x", pady=(0, 8))
        self.search_button = self._toolbar_button(header, "search", "搜索项目 · Ctrl+Shift+F", search_project)
        self.refresh_button = self._toolbar_button(header, "refresh", "刷新项目文件", refresh_project)
        self.new_folder_button = self._toolbar_button(header, "new_folder", "新建文件夹", lambda: self._begin_create(True))
        self.new_file_button = self._toolbar_button(header, "new_file", "新建文件", lambda: self._begin_create(False))
        heading = ttk.Label(header, text="项目文件", style="PaneHeading.TLabel")
        heading.pack(side="left", fill="x", expand=True)
        full_heading_width = heading.winfo_reqwidth()
        heading.bind("<Configure>", lambda event: heading.configure(
            text="项目文件" if event.width >= full_heading_width else "项目"))

        listing = ttk.Frame(self)
        listing.pack(fill="both", expand=True)
        listing.columnconfigure(0, weight=1)
        listing.rowconfigure(1, weight=1)
        self._name_row = ttk.Frame(listing, style="ProjectInline.TFrame", padding=(7, 3, 3, 4))
        self._name_row.grid(row=0, column=0, columnspan=2, sticky="ew")
        self._name_row.grid_remove()
        self._destination_label = ttk.Label(self._name_row, textvariable=self._destination_text,
                                            anchor="w", width=1, style="ProjectDestination.TLabel")
        self._destination_label.pack(fill="x", pady=(0, 3))
        self._destination_label.bind("<Enter>", self._schedule_destination_hint)
        self._destination_label.bind("<Leave>", self._hide_hint)
        name_controls = ttk.Frame(self._name_row, style="ProjectInline.TFrame")
        name_controls.pack(fill="x")
        self._name_icon = ttk.Label(name_controls, style="ProjectInline.TLabel")
        self._name_icon.pack(side="left", padx=(0, 4))
        self.name_entry = ttk.Entry(name_controls, textvariable=self._pending_name, width=1, style="ProjectInline.TEntry")
        self.name_entry.pack(side="left", fill="x", expand=True)
        self.name_entry.bind("<Return>", self._submit_create)
        self.name_entry.bind("<Escape>", self._escape_create)
        self._pending_name.trace_add("write", self._update_name_icon)
        self.tree = ttk.Treeview(listing, show="tree", selectmode="browse", style="Project.Treeview")
        self.tree.tag_configure("directory", foreground="#c0bac9")
        scale = display_scale(self)
        self.tree.column("#0", width=round(172 * scale), minwidth=round(120 * scale))
        self.tree.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=lambda first, last: update_scrollbar(scrollbar, first, last))
        self.tree.bind("<<TreeviewOpen>>", self._expand)
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self.bind("<Destroy>", self._hide_hint, add="+")
        self.refresh()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        if busy:
            self._clear_create()
            self._hide_hint()
        self.tree.configure(selectmode="none" if busy else "browse")
        for button in (self.search_button, self.refresh_button, self.new_file_button, self.new_folder_button):
            button.configure(state="disabled" if busy else "normal")

    def set_workspace(self, workspace: Path) -> None:
        self._clear_create()
        self.workspace = workspace
        self.active_file = None
        roots = self.tree.get_children()
        if roots:
            self.tree.delete(*roots)
        self.refresh()

    def refresh(self) -> None:
        if not self.tree.exists(ROOT_NODE):
            self.tree.insert("", 0, iid=ROOT_NODE, text=self.workspace.name or str(self.workspace),
                             tags=("directory",), image=self.icons["folder"], open=True)
        self._sync(ROOT_NODE, self.workspace)

    def reveal_root(self) -> None:
        self.refresh()
        self.tree.item(ROOT_NODE, open=True)
        self.tree.see(ROOT_NODE)

    def _toolbar_button(self, parent: ttk.Frame, icon: str, label: str, action: Callable[[], None]) -> ttk.Button:
        button = ttk.Button(parent, text=label, image=self.icons[icon], compound="none", width=0,
                            style="ProjectAction.TButton", command=action)
        button.pack(side="right", padx=(1, 0))
        for event in ("<Enter>", "<FocusIn>"):
            button.bind(event, lambda _event: self._schedule_hint(button, label), add="+")
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress-1>"):
            button.bind(event, self._hide_hint, add="+")
        return button

    def _schedule_hint(self, widget: ttk.Widget, label: str) -> None:
        self._hide_hint()
        if not self.busy:
            self._hint_after = self.after(500, self._show_hint, widget, label)

    def _show_hint(self, widget: ttk.Widget, label: str) -> None:
        self._hint_after = None
        hint = tk.Toplevel(self, background=PANEL, borderwidth=1, relief="solid")
        hint.overrideredirect(True)
        hint.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 3}")
        tk.Label(hint, text=label, foreground=INK, background=PANEL, padx=6, pady=3).pack()
        self._hint = hint

    def _hide_hint(self, _event=None) -> None:
        if self._hint_after is not None:
            self.after_cancel(self._hint_after)
            self._hint_after = None
        if self._hint is not None:
            self._hint.destroy()
            self._hint = None

    def _begin_create(self, is_directory: bool) -> None:
        if self.busy:
            return
        self._hide_hint()
        destination = self._selected_directory()
        target = (destination, is_directory)
        if self._creation_target != target:
            self._creation_target = target
            self._pending_name.set("")
        self._destination_text.set(f"新建于 {destination.name or destination}")
        self._name_row.grid()
        self.name_entry.focus_set()

    def _selected_directory(self) -> Path:
        selected = self.tree.selection()
        if selected:
            item = selected[0]
            if self.tree.tag_has("directory", item):
                return self.workspace / item
            if self.tree.tag_has("file", item):
                return (self.workspace / item).parent
        return self.workspace

    def _schedule_destination_hint(self, _event=None) -> None:
        if self._creation_target is not None:
            self._schedule_hint(self._destination_label, str(self._creation_target[0]))

    def _update_name_icon(self, *_args) -> None:
        if self._creation_target is not None:
            _, is_directory = self._creation_target
            icon = "folder" if is_directory else self._file_icon(Path(self._pending_name.get()))
            self._name_icon.configure(image=self.icons[icon])

    def _clear_create(self) -> None:
        if self._creation_target is not None:
            self._creation_target = None
            self._pending_name.set("")
            self._name_row.grid_remove()
            self._hide_hint()

    def _escape_create(self, _event=None) -> str:
        self._clear_create()
        self.tree.focus_set()
        return "break"

    def _submit_create(self, _event=None) -> str:
        if self._creation_target is None or self.busy:
            return "break"
        destination, is_directory = self._creation_target
        path = self.create_item(destination, self._pending_name.get(), is_directory)
        if path is None:
            self.name_entry.focus_set()
            return "break"

        self._clear_create()
        self.refresh()
        relative = path.relative_to(self.workspace)
        self._open_ancestors(relative)
        item = relative.as_posix()
        if not self.tree.exists(item):
            return "break"
        self.tree.focus(item)
        if is_directory:
            self.tree.selection_set(item)
            self._sync(item, path)
            self.tree.item(item, open=True)
            self.tree.see(item)
            self.tree.focus_set()
        elif self.open_created_file(path):
            self.show_file(path)
        return "break"

    @staticmethod
    def _file_icon(path: Path) -> str:
        return FILE_ICONS.get(file_language(path), "file")

    def show_file(self, path: Path | None, *, select: bool = True) -> None:
        if select:
            self.active_file = path
        if path is None:
            if self.tree.selection():
                self.tree.selection_remove(*self.tree.selection())
            return
        relative = path.relative_to(self.workspace)
        self._open_ancestors(relative)
        item = relative.as_posix()
        if self.tree.exists(item):
            if select and self.tree.selection() != (item,):
                self.tree.selection_set(item)
            self.tree.see(item)
        elif select and self.tree.selection():
            self.tree.selection_remove(*self.tree.selection())

    def _open_ancestors(self, relative: Path) -> None:
        for directory in reversed(relative.parents):
            node = directory.as_posix()
            if not self.tree.exists(node):
                break
            if not self.tree.item(node, "open"):
                self._sync(node, self.workspace / directory)
                self.tree.item(node, open=True)

    def _sync(self, node: str, directory: Path) -> None:
        try:
            entries = project_items(self.workspace, directory)
        except (OSError, RuntimeError):
            existing = self.tree.get_children(node)
            if existing:
                self.tree.delete(*existing)
            self.tree.insert(node, "end", iid=f"{node}/", text="无法读取目录", tags=("placeholder",))
            return

        stale = set(self.tree.get_children(node))
        for index, (path, kind) in enumerate(entries):
            item = path.relative_to(self.workspace).as_posix()
            stale.discard(item)
            if self.tree.exists(item) and not self.tree.tag_has(kind, item):
                self.tree.delete(item)
            if self.tree.exists(item):
                self.tree.move(item, node, index)
            else:
                icon = "folder" if kind == "directory" else self._file_icon(path)
                self.tree.insert(node, index, iid=item, text=path.name, tags=(kind,), image=self.icons[icon])
                if kind == "directory":
                    self.tree.insert(item, "end", iid=f"{item}/", tags=("placeholder",))
            if kind == "directory" and self.tree.item(item, "open"):
                self._sync(item, path)
        if stale:
            self.tree.delete(*stale)

    def _expand(self, _event) -> None:
        node = self.tree.focus()
        if node and self.tree.tag_has("directory", node):
            self._sync(node, self.workspace / node)

    def _select(self, _event) -> None:
        items = self.tree.selection()
        if not items or not self.tree.tag_has("file", items[0]):
            return
        path = self.workspace / items[0]
        if path == self.active_file:
            return
        if not self.open_file(path):
            self.tree.selection_remove(*items)
            if self.active_file is not None:
                self.show_file(self.active_file)
