import sys
from tkinter import Misc, Tk, Toplevel, ttk


SURFACE = "#1d1c20"
PANEL = "#2a282e"
EDITOR = "#17171a"
EDGE = "#35323b"
INK = "#ece9ef"
MUTED = "#aaa4b2"
SELECT = "#41364f"
ACCENT = "#c5aff1"
DISABLED = "#797380"
ERROR = "#f1a3af"
UI_FONT = ("Microsoft YaHei UI", 10)
CODE_FONT = ("Consolas", 11)


def enable_windows_dpi_awareness() -> None:
    if sys.platform == "win32":
        from ctypes import WinDLL

        # Tk 8.6 can lay out fonts at the system DPI once Windows stops virtualizing it to 96.
        WinDLL("user32").SetProcessDPIAware()


def display_scale(window: Misc) -> float:
    return round(window.winfo_fpixels("1i")) / 96 if sys.platform == "win32" else 1.0


def size_window(window: Tk | Toplevel, size: tuple[int, int], minimum: tuple[int, int]) -> None:
    scale = display_scale(window)
    width = min(round(size[0] * scale), window.winfo_screenwidth())
    available_height = max(1, window.winfo_screenheight() - round(48 * scale))
    height = min(round(size[1] * scale), available_height)
    window.geometry(f"{width}x{height}")
    window.minsize(min(round(minimum[0] * scale), width), min(round(minimum[1] * scale), height))


def configure_desktop(root: Misc) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=UI_FONT, foreground=INK, background=SURFACE, fieldbackground=EDITOR,
                    borderwidth=0, bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE, troughcolor=EDITOR,
                    arrowcolor=MUTED, selectbackground=SELECT, selectforeground=INK)
    style.configure("Workspace.TLabel", foreground=MUTED)
    style.configure("PaneHeading.TLabel", foreground=MUTED, font=("Microsoft YaHei UI", 10, "bold"))
    style.configure("Section.TLabel", font=("Microsoft YaHei UI", 11, "bold"))
    style.configure("Muted.TLabel", foreground=MUTED, font=("Microsoft YaHei UI", 9))
    style.configure("Dirty.TLabel", foreground="#ffca87")
    style.configure("TButton", padding=(8, 5), background=SURFACE, relief="flat", focuscolor=ACCENT)
    style.map("TButton", background=[("pressed", SELECT), ("active", PANEL)], foreground=[("disabled", DISABLED)])
    style.configure("Quiet.TButton", foreground=MUTED)
    style.map("Quiet.TButton", foreground=[("disabled", DISABLED), ("active", INK)])
    style.configure("Accent.TButton", background=ACCENT, foreground=EDITOR, padding=(11, 5),
                    font=("Microsoft YaHei UI", 10, "bold"))
    style.map("Accent.TButton", background=[("disabled", EDGE), ("pressed", "#aa90dd"), ("active", "#d7c3ff")],
              foreground=[("disabled", DISABLED), ("!disabled", EDITOR)])
    style.configure("Run.TButton", foreground="#a8d4b3", background=PANEL, padding=(9, 5))
    style.configure("TreeRefresh.TButton", padding=(7, 3))
    style.configure("TMenubutton", background=SURFACE, padding=(7, 4), relief="flat")
    style.map("TMenubutton", background=[("active", EDGE)], foreground=[("disabled", DISABLED)])
    style.configure("Composer.TFrame", background=PANEL)
    style.configure("Composer.TLabel", background=PANEL, foreground=MUTED, font=("Microsoft YaHei UI", 9))
    style.configure("Composer.TMenubutton", background=PANEL, padding=(3, 4), font=("Microsoft YaHei UI", 9))
    style.configure("TNotebook", borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.layout("TNotebook.Tab", [
        ("Notebook.padding", {"sticky": "nswe", "children": [("Notebook.label", {"sticky": "nswe"})]}),
    ])
    style.configure("TNotebook.Tab", padding=(9, 5), borderwidth=0, background=SURFACE, foreground=MUTED)
    style.map("TNotebook.Tab", foreground=[("selected", ACCENT), ("active", INK)])
    style.configure("TCheckbutton", indicatorbackground=PANEL, indicatorforeground=ACCENT,
                    upperbordercolor=EDGE, lowerbordercolor=EDGE)
    style.map("TCheckbutton", indicatorbackground=[("selected", SELECT), ("active", EDGE)])
    style.configure("TEntry", borderwidth=1, bordercolor=EDGE, lightcolor=EDITOR, darkcolor=EDITOR,
                    insertcolor=INK, padding=(6, 4))
    style.map("TEntry", bordercolor=[("focus", ACCENT)])
    style.configure("Treeview", background=EDITOR, fieldbackground=EDITOR, relief="flat",
                    rowheight=max(24, int(float(root.tk.call("tk", "scaling")) * 18)))
    style.configure("Project.Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=MUTED)
    style.map("Project.Treeview", background=[("selected", SELECT)], foreground=[("selected", INK)])
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", INK)])
    style.configure("Treeview.Heading", background=PANEL, foreground=INK)
    style.map("Treeview.Heading", background=[("active", EDGE)])
    for kind in ("Vertical", "Horizontal"):
        style.layout(f"{kind}.TScrollbar", [
            (f"{kind}.Scrollbar.trough", {"sticky": "nswe", "children": [
                (f"{kind}.Scrollbar.thumb", {"expand": True, "sticky": "nswe"}),
            ]}),
        ])
        style.configure(f"{kind}.TScrollbar", background=EDGE, borderwidth=0, arrowsize=7,
                        lightcolor=EDGE, darkcolor=EDGE, relief="flat")
        style.map(f"{kind}.TScrollbar", background=[("active", "#504a5a")])


def update_scrollbar(scrollbar: ttk.Scrollbar, first: str, last: str) -> None:
    scrollbar.set(first, last)
    if float(first) == 0 and float(last) == 1:
        scrollbar.grid_remove()
    else:
        scrollbar.grid()
