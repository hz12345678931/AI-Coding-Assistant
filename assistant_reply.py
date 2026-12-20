import re
from tkinter import Text

from desktop_theme import ACCENT, INK, MUTED, PANEL
from file_edit import normalize_newlines


FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})[ \t]*(\S.*)?$")
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+)$")
BULLET = re.compile(r"^([ \t]*)[-+*][ \t]+(.*)$")
INLINE = re.compile(r"\x60(?P<code>[^\x60\n]+)\x60|\*\*(?P<bold>.+?)\*\*")


def configure_reply(view: Text) -> None:
    view.tag_configure("reply_body", font=("Microsoft YaHei UI", 10), spacing2=3, spacing3=2, rmargin=12)
    view.tag_configure("reply_heading", font=("Microsoft YaHei UI", 14, "bold"),
                       foreground=INK, spacing1=9, spacing3=4)
    view.tag_configure("reply_subheading", font=("Microsoft YaHei UI", 11, "bold"),
                       foreground=INK, spacing1=7, spacing3=3)
    view.tag_configure("reply_bold", font=("Microsoft YaHei UI", 10, "bold"))
    view.tag_configure("reply_inline_code", font=("Consolas", 10), background=PANEL, foreground=ACCENT)
    view.tag_configure("reply_code", font=("Consolas", 10), background=PANEL,
                       lmargin1=12, lmargin2=12, rmargin=8)
    view.tag_configure("reply_language", font=("Microsoft YaHei UI", 9, "bold"),
                       foreground=MUTED, background=PANEL, lmargin1=12,
                       spacing1=4, spacing3=2)


def _insert_inline(view: Text, text: str, tags: tuple[str, ...]) -> None:
    start = 0
    for token in INLINE.finditer(text):
        view.insert("end", text[start:token.start()], tags)
        code = token.group("code")
        if code is not None:
            view.insert("end", code, (*tags, "reply_inline_code"))
        else:
            _insert_inline(view, token.group("bold"), (*tags, "reply_bold"))
        start = token.end()
    view.insert("end", text[start:], tags)


def append_reply(view: Text, text: str) -> None:
    view.configure(state="normal")
    try:
        fence = ""
        for line in normalize_newlines(text).splitlines(keepends=True):
            content = line.removesuffix("\n")
            newline = "\n" if line.endswith("\n") else ""
            if fence:
                marker = content.strip()
                if len(marker) >= len(fence) and set(marker) == {fence[0]}:
                    fence = ""
                else:
                    view.insert("end", line, ("reply_code",))
                continue

            opening = FENCE.match(content)
            if opening:
                fence = opening[1]
                if opening[2]:
                    view.insert("end", opening[2].strip() + "\n", ("reply_language",))
                continue

            heading = HEADING.match(content)
            if heading:
                heading_text = re.sub(r"[ \t]+#+[ \t]*$", "", heading[2])
                tag = "reply_heading" if len(heading[1]) <= 2 else "reply_subheading"
                _insert_inline(view, heading_text + newline, (tag,))
                continue

            bullet = BULLET.match(content)
            if bullet:
                content = f"{bullet[1]}• {bullet[2]}"
            _insert_inline(view, content + newline, ("reply_body",))
    finally:
        view.configure(state="disabled")
