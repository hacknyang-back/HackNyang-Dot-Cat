"""창들이 함께 쓰는 색, 글꼴, 작은 조각."""
import tkinter as tk


from tkinter import ttk
import config


def dark():
    theme = config.load_window().get("theme")
    if theme in ("라이트", "다크"):
        return theme == "다크"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return not winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
    except (ImportError, OSError):
        return False


DARK = dark()
PAPER, INK, FAINT, ALERT, CARD, SOFT, ACCENT, WARM = (
    ("#182333","#f1f5fc","#b4c1d4","#794c29","#243348","#32475e","#78decb","#ffbd92") if DARK else
    ("#f1f5f7","#203145","#52657a","#ffe0a3","#ffffff","#dfe9ef","#086f69","#a24d32"))

FONT, CODE_FONT = "Malgun Gothic", "Consolas"


def style(root, px):
    for option, value in {"*background": PAPER, "*foreground": INK, "*Button.background": SOFT,
                          "*Button.relief": "flat", "*Button.cursor": "hand2", "*Button.padX": px(6),
                          "*activeBackground": ACCENT, "*activeForeground": PAPER, "*selectColor": CARD,
                          "*Text.background": CARD, "*Entry.background": CARD, "*insertBackground": INK,
                          "*Text.relief": "flat", "*Entry.relief": "flat", "*selectBackground": ACCENT,
                          "*selectForeground": PAPER, "*disabledForeground": FAINT}.items():
        root.option_add(option, value)
    theme = ttk.Style(root)
    theme.theme_use("clam")
    theme.configure(".", background=PAPER, foreground=INK, fieldbackground=CARD, bordercolor=SOFT,
                    font=(FONT, 9), lightcolor=SOFT, darkcolor=SOFT, arrowcolor=INK)
    theme.configure("TNotebook.Tab", padding=(px(10),px(5)))
    theme.map("TNotebook.Tab", background=[("selected", ACCENT)], foreground=[("selected",PAPER)])
    theme.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", INK)],
              selectbackground=[("readonly", CARD)], selectforeground=[("readonly",INK)])
    theme.configure("Treeview", background=CARD, rowheight=px(29))
    theme.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", PAPER)])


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
    tk.Frame(parent, bg=SOFT, height=1).pack(fill="x", pady=app.px(7))
