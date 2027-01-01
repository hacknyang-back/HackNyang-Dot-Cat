"""창 표시 설정. 감시 간격과 그림의 움직임은 별개다."""
import tkinter as tk
from tkinter import ttk

import ui
import roster


class Preferences:
    def __init__(self, app):
        self.app = app
        self.root = ui.window(app, "화면 설정", 310)
        ui.label(self.root, "화면 설정", 13, bold=True)
        for title, variable, choices in [
            ("테마 · 다시 켜면 적용", app.theme, ("시스템", "라이트", "다크")),
            ("고양이 크기", app.scale, ("작게", "보통", "크게")),
            ("움직임", app.motion, ("멈춤", "절약", "보통")),
            ("한 줄에 최대", app.columns, ("자동","1","2","3","4","5","6"))]:
            r = ui.row(self.root, pady=5)
            ui.label(r, title, side="left")
            box = ttk.Combobox(r, textvariable=variable, values=choices, state="readonly", width=10)
            box.pack(side="right")
            box.bind("<<ComboboxSelected>>", app.resize_cats)
        ui.line(self.root, app)
        self.vars = {}
        for title, key, choices in (("표시 대상", "mode", roster.MODES), ("읽은 응답 숨김", "delay", roster.DELAYS),
                                    ("오래된 기록 숨김", "age", roster.AGES)):
            row = ui.row(self.root)
            ui.label(row,title,side="left")
            variable = self.vars[key] = tk.StringVar(value=app.roster.options[key])
            box = ttk.Combobox(row,textvariable=variable,values=list(choices),state="readonly",width=10)
            box.pack(side="right")
            box.bind("<<ComboboxSelected>>", self.save)
        ui.button(ui.row(self.root),"목록 설정 초기화 · 등록과 숨김 유지",self.reset,size=8)
        for title, variable in [("항상 위",app.top), ("Windows 알림",app.alerts)]:
            tk.Checkbutton(self.root, text=title, font=(ui.FONT, 9), variable=variable,
                           command=app.apply_top).pack(anchor="w")
        ui.line(self.root, app)
        ui.label(self.root, "트레이 고양이를 누르면 창이 돌아와요.", 8, ui.FAINT)
        bar = ui.row(self.root)
        ui.button(bar, "트레이에 숨기기", self.hide)
        ui.button(bar, "닫기", self.root.destroy, "right")
        ui.keep_inside(app, self.root)

    def save(self, event=None):
        options = {k:v.get() for k,v in self.vars.items()}
        self.app.apply_choice(self.app.roster.change,options=options,remember=False)

    def reset(self):
        for key, v in self.vars.items():
            v.set(roster.DEFAULT[key])
        self.save()

    def hide(self):
        self.root.destroy()
        self.app.root.withdraw()
