"""[?] 도움말: 노드에서 SSH 켜는 법, tmux 안에서 Claude 켜는 법, 막히면 볼 것. 명령마다 [복사]가 있다."""
import os
import subprocess
import tkinter as tk

import config
import shortcut
import ui
from ui import CODE_FONT, FAINT, INK

NODE, HERE, ADMIN = "그 컴퓨터(노드)의 터미널", "이 PC의 PowerShell", "이 PC의 PowerShell (관리자 권한)"

# (단추 이름, 어디서 하는지, [(무엇을 왜 하는지, 명령이나 "")]). 우분투와 데비안에서 쓰는 명령이다.
# 노드의 명령은 tests/node_check.py가 진짜 우분투에서 돌려 본다.
PAGES = [
    ("목록 관리", "Ctrl+L로 표시 중인 고양이를 키보드로 고르세요.", [
        ("고양이를 눌러 [목록에서 제거]하면 복원할 때까지 화면과 기록에서만 사라집니다. AI와 예약은 계속 실행됩니다.", ""),
        ("[이번만 숨기기]는 다시 켜면 풀립니다. [숨김]에서 검색해 복원하거나 [되돌리기]로 취소하세요.", ""),
        ("[+ 등록]에서 후보를 고르거나 ID를 붙여 넣으세요. nyang으로 시작했다면 노드를 고르고 [시작 요청 읽기] 후 연결하세요.", ""),
        ("[설정]에서 자동·혼합·수동을 고릅니다. 수동으로 바꾸기 전 [현재 표시 모두 등록]을 쓰면 편해요.", ""),
        ("[정리]에서 기록만 선택하고 숨기세요. 실행 카드·보관함·초안에는 영향이 없습니다.", ""),
        ("신호가 없는 등록은 연결 대기입니다. 요청 진행 중인 독립 CLI의 승인 여부는 원래 창에서 확인하세요.", ""),
    ]),
    ("작업 기록", "고양이를 누르고 [작업 기록]을 여세요.", [
        ("제품과 작업 이름을 쓰고 저장하면 그때부터 상태 변화를 기록해요. 응답 종료와 개발 완료는 달라요.", ""),
        ("[보관함]에서 상태를 바꾸세요. 다른 컴퓨터의 같은 제품은 연결명을 똑같이 적고 검색하세요.", ""),
        ("[초안 보관]에서 보관 기간을 직접 골라야 글이 남아요. 지우려면 비운 뒤 저장하세요.", ""),
        ("Codex 예약은 시작 전에만 취소할 수 있어요. 외부에서 삭제했다면 원래 대화와 큐를 확인하고, 쉴 때 [대조 후 해제]로 잠금만 풀어요.", ""),
    ]),
    ("1. SSH 켜기", NODE + "에서 한 번만 해요. 우분투와 데비안의 명령이에요.", [
        ("SSH 서버를 깔아요. 이 PC가 그 컴퓨터로 들어가는 문이에요.", "sudo apt update && sudo apt install -y openssh-server"),
        ("지금 켜고, 컴퓨터를 다시 켜도 저절로 켜지게 해요.", "sudo systemctl enable --now ssh"),
        ("사용자이름을 봐요. 주소에서 @ 앞에 적어요.", "whoami"),
        ("주소를 봐요. 여럿이면 192.168.이나 10.으로 시작하는 것을 @ 뒤에 적어요.", "hostname -I"),
        ("지문을 봐요. 처음 연결할 때 터미널에 나오는 것과 같은지 견줘요. 다르면 다른 컴퓨터예요.",
         "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"),
        ("이제 냥이 창의 [노드]에서 사용자이름@주소를 넣고 [연결]을 누르세요.", ""),
    ]),
    ("2. Claude 켜기", NODE + "에서 해요. tmux 안에서 켜야 냥이 창에서 글을 넣을 수 있어요.", [
        ("Claude Code가 없으면 깔아요. 끝나면 터미널을 새로 열어요. (공식 설치 명령)", "curl -fsSL https://claude.ai/install.sh | bash"),
        ("tmux를 깔아요. 터미널을 닫아도 그 안의 Claude가 계속 돌게 해 줘요.", "sudo apt install -y tmux"),
        ("work라는 tmux를 열어요. 이미 있으면 거기로 들어가요.", "tmux new -A -s work"),
        ("일할 폴더로 간 다음 Claude를 켜요. 곧 고양이가 나타나요.", "claude"),
        ("끄지 않고 나오려면 Ctrl+B를 눌렀다 떼고 D를 눌러요.", ""),
        ("tmux 밖에서 켠 Claude를 옮기려면, 그 창에서 /exit로 끄고 tmux 안의 같은 폴더에서 켜요. 대화가 이어져요.",
         "claude --continue"),
    ]),
    ("3. 막히면", "고양이나 [연결]이 하는 말로 찾으세요.", [
        ("\"컴퓨터에 닿지 않아요\" — 두 컴퓨터가 같은 네트워크에 있는지 보고, 노드에서 SSH가 켜져 있는지 봐요. active면 켜진 거예요.",
         "systemctl is-active ssh"),
        ("SSH가 켜져 있는데도 안 되면 노드의 방화벽이 막고 있을 수 있어요. 아래는 SSH만 여는 명령이에요.", "sudo ufw allow OpenSSH"),
        ("\"claude를 찾지 못했어요\" — 노드에서 claude가 어디 있는지 봐요. 아무것도 안 나오면 아직 안 깔렸어요.", "command -v claude"),
        ("\"지문이 바뀌었어요\" — 그 컴퓨터를 새로 깐 것이 확실할 때만, 이 PC에서 옛 지문을 지우고 다시 [연결]을 눌러요. "
         "주소는 바꿔 적으세요. 까닭을 모르면 지우지 말고 주인에게 물어보세요.", "ssh-keygen -R study.example"),
        ("열쇠에 암호가 있을 때 — 열쇠를 맡아 두는 ssh-agent를 켜요. " + ADMIN + "에서 해요.",
         "Set-Service ssh-agent -StartupType Automatic; Start-Service ssh-agent"),
        ("그다음 보통 PowerShell에서 열쇠를 맡겨요. 열쇠의 암호는 여기서 한 번만 쳐요.", "ssh-add"),
        ("\"tmux 밖이에요\" — [2. Claude 켜기]의 맨 아래를 보세요. \"확인하지 못했어요\"면 그 터미널에서 직접 쓰세요.", ""),
    ]),
    ("4. Codex", "Windows와 SSH 노드에서 같은 계정의 공유 서버에 연결해요.", [
        ("[노드] → [고치기]에서 감시할 AI와 감지한 버전을 확인하세요. Codex는 tmux 없이도 돼요.", ""),
        ("CLI 미감지 시 codex --version과 PATH를 확인하세요. Windows는 %APPDATA%\\npm도 찾아요.", ""),
        ("서버 미연결 시 같은 계정과 CODEX_HOME을 확인하세요. 0.180.0에서 공유 서버가 없다면 "
         "codex app-server --listen unix:// 를 켜고 다른 창에서 새 작업을 codex --remote unix:// 로 시작하세요.", ""),
        ("공유 목록 밖에서도 쓰기 잠금과 사용자 대화 색인이 맞으면 대화와 요청 상태가 보여요. "
         "진행 중인 턴의 승인·입력 대기는 원래 창에서 확인하세요.", ""),
        ("[감지 진단]에서 노드별 조회 시각과 누락 사유를 살펴보세요. [다시 확인]은 조회만 요청해요. "
         "[Codex 기록]의 과거 대화와 잠금만 확인한 대화에는 글을 보낼 수 없어요.", ""),
        ("서버 0.180.0에서 다음 작업을 예약해요. 대기열 등록과 실제 시작은 따로 확인해요. "
         "미확인이라면 원래 CLI를 확인하고 중복으로 보내지 마세요.", ""),
        ("승인과 질문은 원래 CLI에서만 처리해요. [재개 안내]는 명령만 복사해요. "
         "실행 중인 대화를 다시 열지 마세요.", ""),
    ]),
]


class HelpWindow:
    def __init__(self, app):
        self.app, self.wide = app, app.px(400)
        self.root = ui.window(app, "도움말", 400)
        bar = ui.row(self.root)
        self.tabs = [ui.button(bar, page[0], lambda i=i: self.show(i)) for i, page in enumerate(PAGES)]
        self.body = ui.row(self.root)
        ui.line(self.root, app)
        bar = ui.row(self.root)
        ui.button(bar, "바탕 화면에 바로가기 만들기", self.make_link, size=8)
        ui.button(bar, "설정 폴더 열기", self.open_folder, size=8)
        ui.label(bar, f"dot-cat {config.VERSION}", 8, FAINT, side="right", fill="none")
        self.note = ui.label(self.root, wrap=self.wide)
        self.show(0)

    def show(self, number):
        for i, tab in enumerate(self.tabs):
            tab.config(relief="sunken" if i == number else "raised")
        for child in self.body.winfo_children():
            child.destroy()
        _, where, steps = PAGES[number]
        ui.label(self.body, where, 8, FAINT, wrap=self.wide)
        for why, command in steps:
            ui.label(self.body, why, wrap=self.wide, pady=(self.app.px(6), 0))
            if command:
                self.command(command)
        self.note.config(text="")
        ui.keep_inside(self.app, self.root)

    def command(self, text):
        bar = ui.row(self.body, pady=0)
        ui.button(bar, "복사", lambda: self.copy(text), "right", 8)
        line = tk.Text(bar, font=(CODE_FONT, 9), fg=INK, bg=ui.SOFT, relief="flat", width=10, wrap="word",
                       height=1 + len(text) // 50, padx=4, pady=2)
        line.insert("1.0", text)
        line.config(state="disabled")   # 고칠 수는 없고 골라 복사할 수는 있다
        line.pack(side="left", fill="x", expand=True)

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.note.config(text=f"복사했어요: {text}")

    def make_link(self):
        self.note.config(text="만드는 중…")
        self.root.update_idletasks()
        problem = shortcut.make()
        self.note.config(text=problem or "바탕 화면에 dot-cat 바로가기를 만들었어요. 이 프로그램의 폴더를 옮기면 다시 만드세요.")

    def open_folder(self):
        try:
            os.makedirs(config.DATA, exist_ok=True)
            subprocess.Popen(["explorer", os.path.realpath(config.DATA)])
        except OSError:
            self.note.config(text=f"열지 못했어요. 폴더: {config.DATA}")
