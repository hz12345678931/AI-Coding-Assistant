import builtins
import keyword
import tkinter as tk
import tokenize
from collections.abc import Callable
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from tkinter import ttk
from tkinter.font import Font

from assistant_reply import FENCE, HEADING, INLINE
from desktop_theme import ACCENT, EDITOR, INK, MUTED, PANEL, SELECT, SURFACE, update_scrollbar
from file_edit import normalize_newlines


def file_extension(path: Path) -> str:
    # An exact name like .md is also a type hint in the file tree.
    return (path.suffix or (path.name if path.name.startswith(".") else "")).casefold()


def file_language(path: Path) -> str:
    suffix = file_extension(path)
    if suffix in {".py", ".pyw", ".pyi"}:
        return "Python"
    if suffix in {".md", ".markdown"}:
        return "Markdown"
    return "纯文本"


@dataclass(frozen=True)
class SourceSelection:
    start: str
    end: str

    @property
    def first_line(self) -> int:
        return int(self.start.split(".")[0])

    @property
    def line_label(self) -> str:
        last_line, column = map(int, self.end.split("."))
        if column == 0:
            last_line -= 1
        first_line = self.first_line
        return str(first_line) if first_line == last_line else f"{first_line}–{last_line}"


@dataclass
class EditorTab:
    frame: ttk.Frame
    label: ttk.Button
    close: ttk.Button
    dirty: bool = False


class EditorTabs(ttk.Frame):
    def __init__(self, parent: tk.Misc, activate: Callable[[Path], bool], close: Callable[[Path], bool]) -> None:
        super().__init__(parent)
        self._activate = activate
        self._close = close
        self._tabs: dict[Path, EditorTab] = {}
        self._active: Path | None = None
        self._layout_job: str | None = None
        self._busy = False
        style = ttk.Style(self)
        style.configure("EditorTab.TButton", padding=(6, 4), foreground=MUTED)
        style.configure("EditorTabClose.TButton", padding=(4, 4), foreground=MUTED)
        style.configure("Selected.EditorTab.TFrame", background=PANEL)
        style.configure("Selected.EditorTab.TButton", background=PANEL, foreground=ACCENT)
        style.configure("Selected.EditorTabClose.TButton", background=PANEL, foreground=INK)

        self.columnconfigure(1, weight=1)
        self._viewport = tk.Canvas(self, width=1, height=1, background=SURFACE, borderwidth=0, highlightthickness=0)
        self._viewport.grid(row=0, column=1, sticky="ew")
        self._items = ttk.Frame(self._viewport)
        self._viewport.create_window(0, 0, anchor="nw", window=self._items)
        self._previous = ttk.Button(self, text="‹", width=0, command=lambda: self._viewport.xview_scroll(-1, "pages"))
        self._next = ttk.Button(self, text="›", width=0, command=lambda: self._viewport.xview_scroll(1, "pages"))
        self._previous.grid(row=0, column=0, sticky="ns")
        self._next.grid(row=0, column=2, sticky="ns")
        self._empty = ttk.Label(self, text="未打开文件", style="Muted.TLabel")
        self._empty.grid(row=0, column=1, sticky="w", pady=(4, 4))
        self._previous.grid_remove()
        self._next.grid_remove()
        self._viewport.grid_remove()
        self._items.bind("<Configure>", self._schedule_layout)
        self.bind("<Configure>", self._schedule_layout)

    def add(self, path: Path) -> None:
        frame = ttk.Frame(self._items)
        label = ttk.Button(frame, width=0, style="EditorTab.TButton", command=lambda: self._activate(path))
        label.pack(side="left")
        close = ttk.Button(frame, text="×", width=0, style="EditorTabClose.TButton", command=lambda: self._close(path))
        close.pack(side="left")
        frame.pack(side="left", padx=(0, 2))
        self._tabs[path] = EditorTab(frame, label, close)
        self._refresh_labels()
        self._schedule_layout()

    def remove(self, path: Path) -> None:
        self._tabs.pop(path).frame.destroy()
        if self._active == path:
            self._active = None
        self._refresh_labels()
        self._schedule_layout()

    def select(self, path: Path | None) -> None:
        if path == self._active:
            return
        if self._active is not None:
            self._set_selected(self._tabs[self._active], False)
        self._active = path
        if path is not None:
            self._set_selected(self._tabs[path], True)
        self._schedule_layout()

    @staticmethod
    def _set_selected(tab: EditorTab, selected: bool) -> None:
        prefix = "Selected." if selected else ""
        tab.frame.configure(style=f"{prefix}EditorTab.TFrame" if selected else "TFrame")
        tab.label.configure(style=f"{prefix}EditorTab.TButton")
        tab.close.configure(style=f"{prefix}EditorTabClose.TButton")

    def set_dirty(self, path: Path, dirty: bool) -> None:
        tab = self._tabs[path]
        if tab.dirty != dirty:
            tab.dirty = dirty
            self._refresh_labels()
            self._schedule_layout()

    def set_busy(self, busy: bool) -> None:
        if self._busy != busy:
            self._busy = busy
            state = "disabled" if busy else "normal"
            for tab in self._tabs.values():
                tab.label.configure(state=state)
                tab.close.configure(state=state)

    def _refresh_labels(self) -> None:
        names: dict[str, int] = {}
        for path in self._tabs:
            names[path.name] = names.get(path.name, 0) + 1
        for path, tab in self._tabs.items():
            name = path.as_posix() if names[path.name] > 1 else path.name
            if len(name) > 34:
                name = f"{name[:10]}…{name[-23:]}"
            tab.label.configure(text=f"{name} ●" if tab.dirty else name)

    def _schedule_layout(self, _event=None) -> None:
        if self._layout_job is None:
            self._layout_job = self.after_idle(self._layout)

    def _layout(self) -> None:
        self._layout_job = None
        if not self._tabs:
            self._viewport.grid_remove()
            self._previous.grid_remove()
            self._next.grid_remove()
            self._empty.grid()
            return
        self._empty.grid_remove()
        self._viewport.grid()
        width, height = self._items.winfo_reqwidth(), self._items.winfo_reqheight()
        self._viewport.configure(height=height, scrollregion=(0, 0, width, height))
        if width <= self.winfo_width():
            self._previous.grid_remove()
            self._next.grid_remove()
            self._viewport.xview_moveto(0)
            return
        self._previous.grid()
        self._next.grid()
        if self._active is None:
            return
        tab = self._tabs[self._active].frame
        viewport_width = max(1, self.winfo_width() - self._previous.winfo_reqwidth() - self._next.winfo_reqwidth())
        left = self._viewport.canvasx(0)
        tab_left, tab_width = tab.winfo_x(), tab.winfo_reqwidth()
        tab_right = tab_left + tab_width
        if tab_width >= viewport_width or tab_left < left:
            destination = tab_left
        else:
            destination = max(left, tab_right - viewport_width)
        if destination != left:
            self._viewport.xview_moveto(destination / width)

    def destroy(self) -> None:
        if self._layout_job is not None:
            self.after_cancel(self._layout_job)
        super().destroy()


class SourceEditor(ttk.Frame):
    def __init__(self, parent: tk.Misc, font: tuple[str, int], on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self.on_change = on_change
        self.code_font = Font(root=self, font=font)
        self.gutter_job: str | None = None
        self.highlight_job: str | None = None
        self.completion_revision = 0
        self._completion: str | None = None
        self._completion_visible = False
        self._completion_job: str | None = None
        self.language = "纯文本"
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        self.gutter = tk.Canvas(self, width=42, background=EDITOR, highlightthickness=0)
        self.gutter.grid(row=0, column=0, sticky="ns")
        self.text = tk.Text(self, width=1, height=1, wrap="word", state="disabled",
                            font=self.code_font, undo=True, background=EDITOR, foreground=INK, insertbackground=ACCENT,
                            padx=9, pady=6, relief="flat", highlightthickness=0,
                            exportselection=False, selectbackground=SELECT, selectforeground=INK,
                            inactiveselectbackground=SELECT)
        self.text.grid(row=0, column=1, sticky="nsew")
        self.vertical = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.vertical.grid(row=0, column=2, sticky="ns")
        self.horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.text.xview)
        self.horizontal.grid(row=1, column=1, sticky="ew")
        self.text.configure(yscrollcommand=self._scroll_update, xscrollcommand=self._horizontal_scroll)
        self.text.bind("<<Modified>>", self._modified)
        self.text.bind("<Configure>", self._resized)
        self.text.bind("<Map>", self._resized, add="+")
        self.text.tag_configure("search_destination", background=SELECT)
        self.syntax_colors = {"keyword": "#cdb7f8", "literal": "#f3cb94", "comment": "#a1b7a6",
                              "builtin": "#88d8eb", "heading": "#88d8eb"}
        for name, color in self.syntax_colors.items():
            self.text.tag_configure(name, foreground=color)
        self.text.tag_raise("sel")
        self._build_completion_preview()
        self._watch_completion_context()

    def show(self, content: str, *, editable: bool = False, language: str = "纯文本",
             preserve_position: bool = False) -> None:
        caret = self.text.index("insert") if preserve_position else "1.0"
        x, y = (self.text.xview()[0], self.text.yview()[0]) if preserve_position else (0.0, 0.0)
        self.language = language
        self.text.configure(state="normal", wrap="none" if language == "Python" else "word")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", normalize_newlines(content))
        self.text.mark_set("insert", caret)
        self.text.xview_moveto(x)
        self.text.yview_moveto(y)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.set_editable(editable)
        self._schedule_gutter()
        self._schedule_highlight()

    def set_editable(self, editable: bool) -> None:
        if not editable and self.text.cget("state") == "normal":
            self._invalidate_completion()
        self.text.configure(state="normal" if editable else "disabled")

    def content(self) -> str:
        return self.text.get("1.0", "end-1c")

    def selection(self) -> SourceSelection | None:
        ranges = self.text.tag_ranges("sel")
        if not ranges:
            return None
        start = self.text.index(ranges[0])
        end = self.text.index(ranges[1])
        document_end = self.text.index("end-1c")
        if self.text.compare(end, ">", document_end):
            end = document_end
        if self.text.compare(start, "<", end):
            return SourceSelection(start, end)
        return None

    @property
    def has_completion(self) -> bool:
        return self._completion is not None

    def show_completion(self, text: str) -> bool:
        self.hide_completion()
        if not text.strip() or self.text.cget("state") != "normal" or self.selection() is not None:
            return False
        caret = self.text.bbox("insert")
        if caret is None:
            return False
        text = normalize_newlines(text)
        self._show_completion_details(text, caret[0])
        self._completion = text
        self._draw_completion()
        if not self._completion_visible:
            self.hide_completion()
        return self._completion_visible

    def hide_completion(self) -> None:
        self._completion = None
        self._completion_visible = False
        if self._completion_job is not None:
            self.after_cancel(self._completion_job)
            self._completion_job = None
        self._completion_canvas.place_forget()
        self._completion_details.grid_remove()

    def take_completion(self) -> str | None:
        completion = self._completion if self._completion_visible else None
        self.hide_completion()
        return completion

    def _watch_completion_context(self) -> None:
        # Tk class bindings and programmatic edits both call this same widget command.
        # Observe it directly so moving away and back still invalidates pending work.
        widget = str(self.text)
        original = f"{widget}_document"
        notify = self.text.register(self._invalidate_completion)
        self.tk.call("rename", widget, original)
        self.tk.call("proc", widget, "args", f"""
            set operation [lindex $args 0]
            set caret [expr {{$operation eq "mark" && [lrange $args 1 2] eq "set insert"}}]
            if {{$caret}} {{set old [{original} index insert]}}
            set result [{original} {{*}}$args]
            if {{$operation in {{insert delete replace}} ||
                ($operation eq "edit" && [lindex $args 1] in {{undo redo}}) ||
                ($caret && $old ne [{original} index insert]) ||
                ($operation eq "tag" && [lrange $args 1 2] eq "add sel")}} {{
                {notify}
            }}
            return $result
        """)
        self.text.bind("<Destroy>", lambda _event: self.tk.call("rename", widget, ""), add="+")

    def _invalidate_completion(self) -> None:
        self.completion_revision += 1
        self.hide_completion()
        self.text.event_generate("<<CompletionContextChanged>>", when="tail")

    def _schedule_completion(self) -> None:
        if self.has_completion and self._completion_job is None:
            self._completion_job = self.after_idle(self._draw_completion)

    def _build_completion_preview(self) -> None:
        self._completion_canvas = tk.Canvas(self.text, borderwidth=0, highlightthickness=0,
                                            background=EDITOR, takefocus=False)
        self._completion_canvas.bind("<ButtonPress-1>", self._forward_preview_click)
        self._completion_canvas.bind("<MouseWheel>", lambda event: self.text.event_generate("<MouseWheel>", delta=event.delta))

        self._completion_details = ttk.Frame(self, padding=(6, 3))
        self._completion_details.columnconfigure(0, weight=1)
        self._completion_details_label = ttk.Label(self._completion_details, style="Muted.TLabel")
        self._completion_details_label.grid(row=0, column=0, sticky="w")
        self._completion_details_text = tk.Text(
            self._completion_details, width=1, height=1, wrap="char", font=self.code_font,
            state="disabled", background=EDITOR, foreground=MUTED, highlightthickness=0,
            relief="flat", padx=6, pady=3, takefocus=False,
        )
        self._completion_details_text.grid(row=1, column=0, sticky="ew")
        self._completion_details_text.tag_configure("completion_suffix", foreground=INK)
        self._completion_details_text.bind("<FocusIn>", lambda _event: self.text.focus_set())
        scrollbar = ttk.Scrollbar(self._completion_details, orient="vertical",
                                  command=self._completion_details_text.yview, takefocus=False)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self._completion_details_text.configure(yscrollcommand=scrollbar.set)

    def _show_completion_details(self, text: str, caret_x: int) -> None:
        first, newline, remaining = text.partition("\n")
        prefix = self.text.get("insert linestart", "insert").expandtabs()
        inline_width = self.code_font.measure((prefix + first).expandtabs()[len(prefix):])
        padding = int(self.text.cget("padx"))
        clipped = caret_x < padding or caret_x + inline_width > self.text.winfo_width() - padding
        if not newline and not clipped:
            return

        self._completion_details_label.configure(text="补全预览" if clipped else "补全续行")
        details = text if clipped else remaining
        preview = self._completion_details_text
        preview.configure(state="normal", height=min(4, details.count("\n") + 1))
        preview.delete("1.0", "end")
        preview.insert("1.0", details)
        preview.insert("end", self.text.get("insert", "insert lineend"), ("completion_suffix",))
        preview.configure(state="disabled")
        preview.yview_moveto(0)
        self._completion_details.grid(row=2, column=0, columnspan=3, sticky="ew")
        # The new panel reduces the editor height. Keep the original caret in view.
        self.update_idletasks()
        self.text.see("insert")
        self.update_idletasks()

    def _draw_completion(self) -> None:
        self._completion_job = None
        self._completion_visible = False
        self._completion_canvas.place_forget()
        if self._completion is None:
            return
        caret = self.text.bbox("insert")
        if caret is None:
            self._invalidate_completion()
            return

        x, y, _, height = caret
        horizontal_padding = int(self.text.cget("padx"))
        right = self.text.winfo_width() - horizontal_padding
        prefix = self.text.get("insert linestart", "insert").expandtabs()
        suffix = self.text.get("insert", "insert lineend")
        first, newline, _ = self._completion.partition("\n")
        preview_line = (prefix + first).expandtabs()[len(prefix):]
        after = ""
        if newline:
            if not preview_line.strip():
                preview_line += "↵"
        else:
            completed = prefix + preview_line
            after = (completed + suffix).expandtabs()[len(completed):]

        preview_width = self.code_font.measure(preview_line)
        width = max(preview_width + self.code_font.measure(after),
                    self.code_font.measure((prefix + suffix).expandtabs()[len(prefix):]))
        left = max(horizontal_padding, x)
        clip_width = min(right, x + width) - left
        if clip_width > 0:
            canvas = self._completion_canvas
            canvas.delete("all")
            canvas.create_text(x - left, 0, text=preview_line, fill=MUTED, anchor="nw", font=self.code_font)
            if after:
                canvas.create_text(x - left + preview_width, 0, text=after, fill=INK, anchor="nw", font=self.code_font)
            canvas.place(x=left, y=y, width=clip_width, height=height, bordermode="outside")

        inline_fits = clip_width > 0 and x >= horizontal_padding and x + preview_width <= right
        self._completion_visible = bool(self._completion_details.winfo_manager() or inline_fits)
        if not self._completion_visible:
            self._invalidate_completion()

    def _forward_preview_click(self, event) -> None:
        x = event.x_root - self.text.winfo_rootx()
        y = event.y_root - self.text.winfo_rooty()
        self._invalidate_completion()
        self.text.event_generate("<ButtonPress-1>", x=x, y=y, state=event.state)

    def go_to_line(self, line: int) -> int:
        last = int(self.text.index("end-1c").split(".")[0])
        line = min(max(1, line), last)
        start = f"{line}.0"
        self.text.tag_remove("search_destination", "1.0", "end")
        self.text.tag_add("search_destination", start, f"{start} lineend")
        self.text.mark_set("insert", start)
        self.text.see(start)
        self.text.focus_set()
        return line

    def _modified(self, _event) -> None:
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.on_change()
            self._schedule_highlight()
        self._schedule_gutter()

    def _schedule_highlight(self) -> None:
        if self.highlight_job is not None:
            self.after_cancel(self.highlight_job)
        self.highlight_job = self.after(150, self._highlight)

    def _highlight(self) -> None:
        self.highlight_job = None
        for name in self.syntax_colors:
            self.text.tag_remove(name, "1.0", "end")
        if self.language == "纯文本" or self.text.compare("1.0 + 200000 chars", "<", "end-1c"):
            return
        content = self.content()
        if self.language == "Python":
            self._highlight_python(content)
        else:
            self._highlight_markdown(content)

    def _highlight_python(self, content: str) -> None:
        colors = {tokenize.COMMENT: "comment", tokenize.STRING: "literal", tokenize.NUMBER: "literal"}
        try:
            for token in tokenize.generate_tokens(StringIO(content).readline):
                color = colors.get(token.type)
                if token.type == tokenize.NAME:
                    if keyword.iskeyword(token.string) or keyword.issoftkeyword(token.string):
                        color = "keyword"
                    elif not token.string.startswith("_") and hasattr(builtins, token.string):
                        color = "builtin"
                if color:
                    self.text.tag_add(color, self._index(*token.start), self._index(*token.end))
        except (tokenize.TokenError, SyntaxError):
            # Incomplete code is normal while typing. Keep the tokens already highlighted.
            pass

    def _highlight_markdown(self, content: str) -> None:
        fence = ""
        for number, line in enumerate(content.split("\n"), 1):
            if fence:
                marker = line.strip()
                if len(marker) >= len(fence) and set(marker) == {fence[0]}:
                    fence = ""
                self.text.tag_add("literal", f"{number}.0", f"{number}.end")
            elif opening := FENCE.match(line):
                fence = opening[1]
                self.text.tag_add("literal", f"{number}.0", f"{number}.end")
            else:
                if HEADING.match(line):
                    self.text.tag_add("heading", f"{number}.0", f"{number}.end")
                for inline in INLINE.finditer(line):
                    self.text.tag_add("literal", self._index(number, inline.start()), self._index(number, inline.end()))

    @staticmethod
    def _index(line: int, column: int) -> str:
        return f"{line}.0 + {column} chars"

    def _scroll_update(self, first: str, last: str) -> None:
        update_scrollbar(self.vertical, first, last)
        self._schedule_gutter()
        self._schedule_completion()

    def _horizontal_scroll(self, first: str, last: str) -> None:
        if self.language == "Python":
            update_scrollbar(self.horizontal, first, last)
        else:
            self.horizontal.grid_remove()
        self._schedule_completion()

    def _resized(self, _event) -> None:
        self._schedule_gutter()
        self._schedule_completion()

    def _schedule_gutter(self) -> None:
        if self.gutter_job is None:
            self.gutter_job = self.after_idle(self._draw_gutter)

    def _draw_gutter(self) -> None:
        self.gutter_job = None
        if not self.text.winfo_ismapped():
            return
        self.gutter.delete("all")
        last_line = int(self.text.index("end-1c").split(".")[0])
        width = max(42, self.code_font.measure(str(last_line)) + 16)
        self.gutter.configure(width=width)
        first = int(self.text.index("@0,0").split(".")[0])
        bottom = self.text.winfo_height() - 1
        last = min(last_line, int(self.text.index(f"@0,{bottom}").split(".")[0]))
        for line in range(first, last + 1):
            # A wrapped line can continue at the top while its number is already offscreen.
            if position := self.text.dlineinfo(f"{line}.0"):
                self.gutter.create_text(width - 8, position[1], text=str(line), anchor="ne",
                                        font=self.code_font, fill=MUTED)

    def destroy(self) -> None:
        for job in (self.gutter_job, self.highlight_job, self._completion_job):
            if job is not None:
                self.after_cancel(job)
        super().destroy()
