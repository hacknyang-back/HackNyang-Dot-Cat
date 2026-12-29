"""창들이 함께 쓰는 색, 글꼴, 작은 조각."""
import tkinter as tk

PAPER, INK, FAINT, ALERT = "#f6f1e7", "#3b3038", "#8a7f86", "#ffd166"
FONT, CODE_FONT = "Malgun Gothic", "Consolas"


def window(app, title, width):
    """냥이 창의 왼쪽에 뜨는 작은 창. 높이는 내용에 맞는다."""
    root = tk.Toplevel(app.root, bg=PAPER, padx=app.px(10), pady=app.px(8))
    root.title(title)
    left, top, right, _ = app.work_area()
    x = app.root.winfo_x() - app.px(width + 36)
    if x < left:   # 왼쪽에 자리가 없으면 오른쪽에
        x = min(app.root.winfo_x() + app.root.winfo_width() + app.px(12), right - app.px(width + 24))
    root.geometry(f"+{max(left, x)}+{max(top, app.root.winfo_y())}")
    return root


def keep_inside(app, root):
    """내용이 늘어 창이 화면 아래로 빠지면 위로 올린다."""
    root.update_idletasks()
    _, top, _, bottom = app.work_area()
    lowest = bottom - root.winfo_reqheight() - app.px(42)
    if root.winfo_y() > lowest:
        root.geometry(f"+{root.winfo_x()}+{max(top, lowest)}")


def label(parent, text="", size=9, color=INK, bold=False, wrap=0, **pack):
    made = tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=(FONT, size, "bold" if bold else "normal"),
                    anchor="w", justify="left", wraplength=wrap)
    made.pack(**{"fill": "x", **pack})
    return made


def button(parent, text, command, side="left", size=9):
    made = tk.Button(parent, text=text, command=command, font=(FONT, size))
    made.pack(side=side, padx=2, pady=1)
    return made


def row(parent, **pack):
    made = tk.Frame(parent, bg=PAPER)
    made.pack(**{"fill": "x", "pady": 2, **pack})
    return made


def field(parent, text="", width=30):
    made = tk.Entry(parent, font=(FONT, 10), width=width)
    made.insert(0, text)
    return made


def line(parent, app):
    tk.Frame(parent, bg="#ddd3c4", height=1).pack(fill="x", pady=app.px(7))
