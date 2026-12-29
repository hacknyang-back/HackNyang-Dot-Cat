"""[꾸미기] 창: 고양이 하나의 이름, 털색, 옷을 고른다."""
import tkinter as tk

import looks
import sprites
import ui
from ui import FAINT, PAPER

CHOSEN = "#ffd166"


class DressWindow:
    def __init__(self, app, s):
        self.app, self.s, self.look = app, s, dict(app.looks.of(s))
        self.pictures = {}   # 이 창에서만 쓰는 그림. 닫을 때 화면 스레드에서 지운다
        self.root = ui.window(app, "꾸미기", 330)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        wide = app.px(330)
        ui.label(self.root, f"{s.machine} · {app.names.get((s.machine, s.key), '')}", bold=True, wrap=wide)
        ui.label(self.root, "같은 폴더에서 켠 Claude는 다음에도 이 모습이에요.", 8, FAINT, wrap=wide)
        self.preview = tk.Label(self.root, bg=PAPER)
        self.preview.pack()

        ui.label(self.root, f"이름 ({looks.LONGEST}자까지. 비우면 폴더 이름)", 8, FAINT)
        self.name = ui.field(self.root, self.look["name"])
        self.name.pack(fill="x")

        ui.label(self.root, "털색", 8, FAINT, pady=(app.px(6), 0))
        self.furs = self.choices("fur", [("", "저절로")] + [(f[0], f[2]) for f in sprites.FURS], 5)
        ui.label(self.root, "옷", 8, FAINT, pady=(app.px(6), 0))
        self.wears = self.choices("wear", [(key, name) for key, (name, _) in sprites.WEARS.items()], 3)

        bar = ui.row(self.root, pady=app.px(6))
        ui.button(bar, "이 모습으로", self.save)
        ui.button(bar, "처음대로", self.reset, "right")
        self.note = ui.label(self.root, wrap=wide)
        self.show()
        ui.keep_inside(app, self.root)

    def choices(self, kind, options, columns):
        grid, buttons = ui.row(self.root), {}
        for i, (value, text) in enumerate(options):
            made = tk.Button(grid, text=text, font=(ui.FONT, 8), compound="top",
                             command=lambda v=value: self.pick(kind, v))
            made.grid(row=i // columns, column=i % columns, sticky="nsew", padx=1, pady=1)
            grid.columnconfigure(i % columns, weight=1)
            buttons[value] = made
        return buttons

    def fur(self, chosen):
        color = chosen or sprites.fur_for(self.s.machine + self.s.cwd)[0]
        return next(f for f in sprites.FURS if f[0] == color)

    def picture(self, state, fur, wear, scale):
        key = state, fur, wear, scale
        if key not in self.pictures:
            self.pictures[key] = tk.PhotoImage(master=self.root, data=sprites.png(state, 0, self.fur(fur), scale, wear))
        return self.pictures[key]

    def pick(self, kind, value):
        self.look[kind] = value
        self.show()

    def show(self):
        """고른 것을 그림에 비춘다. 단추의 그림도 지금 고른 털색과 옷으로 바뀐다."""
        fur, wear, small = self.look["fur"], self.look["wear"], max(1, round(1.5 * self.app.unit))
        self.preview.config(image=self.picture("done", fur, wear, 2 * self.app.dot))
        for value, button in self.furs.items():
            button.config(image=self.picture("stopped", value, "", small), bg=CHOSEN if value == fur else "#f0f0f0")
        for value, button in self.wears.items():
            button.config(image=self.picture("stopped", fur, value, small), bg=CHOSEN if value == wear else "#f0f0f0")

    def reset(self):
        self.look.update(looks.PLAIN)
        self.name.delete(0, "end")
        self.save()

    def save(self):
        from catwindow import finish_hangul
        finish_hangul(self.name)   # 조합 중인 마지막 글자까지
        name = looks.clean(self.name.get())
        self.name.delete(0, "end")
        self.name.insert(0, name)
        self.look["name"] = name
        try:
            self.app.looks.choose(self.s, **self.look)
            self.note.config(text="바꿨어요. 다음에 켜도 이 모습이에요.")
        except OSError as error:
            self.note.config(text=f"지금은 바꿨지만 적어 두지 못했어요. 다음에 켜면 전의 모습이에요. ({error})")
        self.show()
        self.app.redraw()

    def close(self):
        self.root.destroy()
        self.pictures.clear()
