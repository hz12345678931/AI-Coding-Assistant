from itertools import groupby
from tkinter import Misc, PhotoImage

from desktop_theme import ACCENT, MUTED


ICON_COLORS = {
    "s": MUTED,
    "p": ACCENT,
    "c": "#7ac9bb",
    "d": "#234856",
    "b": "#85c8ef",
    "f": "#244759",
    "a": "#b3e3ff",
    "l": "#81bcd5",
}

# Each pattern sits inside a transparent 16×16 grid, starting at row 2.
ICON_ROWS = {
    "file": (
        "....ssssss......",
        "....s....ss.....",
        "....s....s.s....",
        "....s....ssss...",
        "....s.......s...",
        "....s.sssss.s...",
        "....s.......s...",
        "....s.ssss..s...",
        "....s.......s...",
        "....s.sss...s...",
        "....s.......s...",
        "....sssssssss...",
    ),
    "python": (
        "...cccccccccc...",
        "..cddddddddddc..",
        "..cdpppddddddc..",
        "..cdpddpdddddc..",
        "..cdpppddpdpdc..",
        "..cdpddddpdpdc..",
        "..cdpdddddppdc..",
        "..cddddddddpdc..",
        "..cddddddppddc..",
        "..cddddddddddc..",
        "...cccccccccc...",
        "................",
    ),
    "markdown": (
        "...bbbbbbbbbb...",
        "..bffffffffffb..",
        "..bffffffffffb..",
        "..bfafffaffafb..",
        "..bfaafaaffafb..",
        "..bfafafaffafb..",
        "..bfafffafaaab..",
        "..bfafffaffafb..",
        "..bffffffffffb..",
        "..bffffffffffb..",
        "...bbbbbbbbbb...",
        "................",
    ),
    "folder": (
        "................",
        "...llll.........",
        "..lffffllllll...",
        "..lffffffffffl..",
        "..llllllllllll..",
        "..lffffffffffl..",
        "..lffffffffffl..",
        "..lffffffffffl..",
        "..lffffffffffl..",
        "..lffffffffffl..",
        "...llllllllll...",
        "................",
    ),
    "new_file": (
        "...ssssss.......",
        "...s....ss......",
        "...s....s.s.....",
        "...s....ssss....",
        "...s.......s....",
        "...s........p...",
        "...s........p...",
        "...s......ppppp.",
        "...s........p...",
        "...s........p...",
        "...sssssss......",
        "................",
    ),
    "new_folder": (
        "................",
        "...ssss.........",
        "..s....sssssss..",
        "..s..........s..",
        "..s..........s..",
        "..s.........p...",
        "..s.........p...",
        "..s.......ppppp.",
        "..s.........p...",
        "..ssssssss..p...",
        "................",
        "................",
    ),
    "refresh": (
        "......ssss......",
        "....ss....ss.s..",
        "...s........ss..",
        "..s.......ssss..",
        "..s.............",
        "..s.............",
        ".............s..",
        ".............s..",
        "..ssss......s...",
        "..ss.......s....",
        "..s.ss...ss.....",
        "......sss.......",
    ),
    "search": (
        ".....sssss......",
        "...ss.....ss....",
        "..s.........s...",
        "..s.........s...",
        "..s.........s...",
        "..s.........s...",
        "...ss.....ss....",
        ".....ssssss.....",
        "..........ss....",
        "...........ss...",
        "............ss..",
        ".............ss.",
    ),
}


def make_project_icons(master: Misc) -> dict[str, PhotoImage]:
    scale = float(master.tk.call("tk", "scaling"))
    size = max(16, round(12 * scale))
    positions = [round(index * size / 16) for index in range(17)]
    icons = {}
    for name, rows in ICON_ROWS.items():
        image = PhotoImage(master=master, width=size, height=size)
        for y, row in enumerate(rows, start=2):
            x = 0
            for color, pixels in groupby(row):
                end = x + sum(1 for _ in pixels)
                if color != ".":
                    image.put(ICON_COLORS[color], to=(positions[x], positions[y], positions[end], positions[y + 1]))
                x = end
        icons[name] = image
    return icons
