"""도트 고양이 그림. 24x24 글자 그림을 메모리 안의 PNG로 바꾼다.

얼굴이 좌우 대칭이라 왼쪽 12칸만 그리고 뒤집어 붙인다.
꼬리, 앞발, 노트북처럼 대칭이 아닌 것은 그 위에 덧그린다.
"""
import base64
import struct
import zlib

SIZE = 24

# 글자 하나가 점 하나: . 투명  o 테두리  f 털  l 밝은 털  p 분홍  e 눈  w 흰색
HEAD = """
............
...oo.......
...ofo......
...olpo.....
...ofppooooo
...offfffsfs
..olfffffsfs
..olfffffffl
..offfffffll
..osffffflll
..offfffllll
..osffffllll
...osfffllll
....oooooooo
""".split()

BODY = """
.....offffff
....offfffll
....offfflll
....offfflll
....offfflll
....offfffll
....offoffff
....oooooooo
""".split()

# 덧그리기: (줄, 칸, 글자들). 글자들 안의 빈칸은 "그대로 둔다"는 뜻이다.
EYES_OPEN = [(8, 6, "ee"), (9, 5, "ewe"), (10, 6, "ee"), (8, 16, "ee"), (9, 15, "ewe"), (10, 16, "ee")]
EYES_SHUT = [(9,5,"e  e"), (10,6,"ee"), (9,15,"e  e"), (10,16,"ee")]
EYES_HAPPY = [(8, 6, "ee"), (9, 5, "e  e"), (8, 16, "ee"), (9, 15, "e  e")]
EYES_DOWN = [(8, 6, "ee"), (9, 6, "we"), (10, 6, "ee"), (8, 16, "ee"), (9, 16, "we"), (10, 16, "ee")]
NOSE = [(10, 11, "ee"), (11, 11, "pp"), (12, 9, "ee  ee"), (10,1,"oo"), (10,21,"oo"), (12,1,"oo"), (12,21,"oo")]
CHEEKS = [(11, 4, "pp"), (11, 18, "pp")]
TAIL_UP = [(14,21,"oo"), (15,20,"ollo"), (16,20,"osso"), (17,20,"offo"), (18,19,"ofsso"), (19,18,"offfo"), (20,18,"osso"), (21,18,"ooo")]
TAIL_DOWN = [(17,21,"oo"),(18,20,"ollo"), (19,19,"osflo"), (20,18,"offso"), (21,18,"oooo")]
LAPTOP = [(16,4,"oooooooooooooooo"), (17,4,"oWWWWWWWWWWWWWWo"), (18,4,"oggggggggggggggo"),
          (19,4,"oggggggwwggggggo"), (20,4,"oggggggggggggggo"), (21,3,"oooooooooooooooooo"),
          (22,3,"ovvvvvvvvvvvvvyvvo"), (23,4,"oooooooooooooooo")]
PAW_LEFT = [(14,5,"ooo"), (15,4,"ollwo"), (16,4,"ollwo"), (17,5,"ooo"), (16,16,"ooo"), (17,15,"olllo"), (18,16,"ooo")]
PAW_RIGHT = [(y, SIZE-x-len(dots), dots[::-1]) for y,x,dots in PAW_LEFT]
WAVE_HIGH = [(8, 0, "oo"), (9, 0, "llo"), (10, 0, "llo"), (11, 0, "ofo"), (12, 0, "offo"), (13, 1, "offo"), (14, 2, "offf"), (15, 3, "off")]
WAVE_LOW = [(12, 0, "oo"), (13, 0, "llo"), (14, 0, "llfo"), (15, 0, "offff"), (16, 1, "offff"), (17, 2, "oo")]
SPARK_A = [(3, 0, "y"), (2, 22, "y"), (12, 23, "y")]
SPARK_B = [(5, 1, "y"), (4, 23, "y"), (1, 20, "y"), (14, 0, "y")]
SLEEP_A = [(0, 7, "zzzz"), (1, 9, "z"), (2, 8, "z"), (3, 7, "zzzz")]
SLEEP_B = [(0, 12, "zzzz"), (1, 14, "z"), (2, 13, "z"), (3, 12, "zzzz")]
QUESTION = [(0, 10, "zzz"), (1, 11, "zz"), (3, 11, "z")]
CUT = [(0, 10, "r  r"), (1, 11, "rr"), (2, 11, "rr"), (3, 10, "r  r")]

FACE = NOSE + CHEEKS

# 옷. 몸 위에, 그러나 앞발이나 노트북보다는 아래에 그린다. 대문자는 옷에만 쓰는 색이다 (WEAR_COLORS).
WEARS = {
    "": ("없음", []),
    "cap": ("베레모", [(0,10,"oo"), (1,8,"ooooooo"), (2,6,"oTTTTTTTTo"), (3,5,"oTTWWTTTTTTo"),
                     (4,6,"oTTTTTTTTo"), (5,7,"oooooooo")]),
    "headset": ("헤드셋", [(2,7,"oooooooooo"), (3,6,"oBBBBBBBBBBo"), (4,5,"oo        oo"),
                        (6,1,"ooo"), (7,0,"oBBo"), (8,0,"oVVo"), (9,1,"ooo"),
                        (6,20,"ooo"), (7,20,"oBBo"), (8,20,"oVVo"), (9,20,"ooo"),
                        (10,20,"o"),(11,19,"o"),(12,16,"ooo")]),
    "scarf": ("목도리", [(13, 4, "oRRRRRRRRRRRRRRo"), (14, 4, "oRQRRQRRQRRQRRQo"), (15, 4, "ooooooooooRRRooo"),
                      (16, 13, "oRQRo"), (17, 13, "oRRRo"), (18, 13, "oQRQo"), (19, 13, "ooooo")]),
    "bow": ("리본", [(13, 7, "ooo    ooo"), (14, 7, "oBBBooBBBo"), (15, 7, "oBBoVVoBBo"), (16, 7, "oBBBooBBBo"),
                    (17, 7, "ooo    ooo")]),
    "flower": ("꽃핀", [(2, 17, "FF FF"), (3, 17, "FFYFF"), (4, 18, "YYY"), (5, 17, "FFYFF"), (6, 17, "FF FF")]),
    "stripes": ("줄무늬 옷", [(14, 6, "WWWWWWWWWWWW"), (15, 5, "SSSSSSSSSSSSSS"), (16, 5, "WWWWWWWWWWWWWW"),
                         (17, 5, "SSSSSSSSSSSSSS"), (18, 5, "WWWWWWWWWWWWWW"), (19, 5, "SSSSSSSSSSSSSS")]),
    "overalls": ("멜빵바지", [(14, 7, "DD      DD"), (15, 7, "DD      DD"), (16, 7, "YDDDDDDDDY"), (17, 6, "DDDDDDDDDDDD"),
                          (18, 5, "DDDDEEEEEEDDDD"), (19, 5, "DDDDEEEEEEDDDD"), (20, 5, "DDoDDDDDDDDoDD")]),
}
WEAR_COLORS = {"T":"#31b8a2", "R": "#d9534f", "Q": "#f7d9c4", "B": "#4f86c6", "V": "#2f5d95", "F": "#f7a8c4", "Y": "#f5b301",
               "W": "#fbfbf6", "S": "#4f7cac", "D": "#4a6fa5", "E": "#6f93c4"}
FRAMES = {  # 상태마다 두 장
    "busy": [EYES_DOWN + FACE + TAIL_DOWN + LAPTOP + PAW_LEFT, EYES_DOWN + FACE + TAIL_DOWN + LAPTOP + PAW_RIGHT],
    "waiting": [EYES_OPEN + FACE + TAIL_UP + WAVE_HIGH, EYES_OPEN + FACE + TAIL_DOWN + WAVE_LOW],
    "done": [EYES_HAPPY + FACE + TAIL_UP + SPARK_A, EYES_HAPPY + FACE + TAIL_DOWN + SPARK_B],
    "idle": [EYES_SHUT + FACE + TAIL_DOWN + SLEEP_A, EYES_SHUT + FACE + TAIL_DOWN + SLEEP_B],
    "stopped": [EYES_SHUT + FACE + TAIL_DOWN] * 2,
    "unknown": [EYES_OPEN + NOSE + TAIL_DOWN + QUESTION] * 2,
    "lost": [EYES_SHUT + NOSE + TAIL_DOWN + CUT] * 2,
}

FURS = [  # (털, 밝은 털, 이름). 순서를 바꾸면 고르지 않은 고양이의 색이 달라진다
    ("#f0a04b", "#fde3bf", "치즈"), ("#8d99ae", "#dfe5ee", "회색"), ("#5b5560", "#a9a3ad", "까망"),
    ("#f4efe6", "#ffffff", "하양"), ("#a9744f", "#ecd2b8", "갈색"), ("#e9c46a", "#fff3cf", "노랑"),
    ("#c58fa0", "#f7dfe5", "분홍"), ("#7fa88b", "#dcecdf", "풀빛"),
]
GREY = ("#c9c9c9", "#e6e6e6")
COLORS = {"o": "#3b3038", "p": "#f2a0a8", "e": "#2a2228", "w": "#ffffff", "g": "#7585b1", "v": "#acbdd9",
          "y": "#f5b301", "z": "#6c7a99", "r": "#d9534f"}


def fur_for(name):
    """같은 이름이면 언제 켜도 같은 털색."""
    return FURS[zlib.crc32(name.encode("utf-8")) % len(FURS)]


def draw(state, frame, wear=""):
    state = {"approval": "waiting", "failed": "stopped", "running": "stopped"}.get(state, state)
    """점 글자의 24x24 목록."""
    rows = [list(half + half[::-1]) for half in HEAD + BODY]
    rows += [["."] * SIZE for _ in range(SIZE - len(rows))]
    feet = [(19,6,"oo        oo"), (20,5,"ollo      ollo"), (21,5,"ollo      ollo"), (22,6,"oo        oo")]
    for y, x, dots in feet + WEARS[wear][1] + FRAMES[state][frame]:
        for i, dot in enumerate(dots):
            if dot != " ":
                rows[y][x + i] = dot
    if state == "idle":
        # 잠들면 몸을 웅크리고 앞발에 얼굴을 얹는다.
        rows[:18] = [["."]*SIZE for _ in range(2)] + rows[:16]
        rows[16][6:18] = list("ollloffolllo")
        rows[17][6:18] = list("oooooffooooo")
    if state == "done" and frame:
        rows = rows[1:] + [["."]*SIZE]
    return rows


def png(state, frame, fur, scale, wear=""):
    """tkinter의 PhotoImage(data=...)에 그대로 넣을 수 있는 PNG."""
    clothes = WEAR_COLORS
    if state in ("unknown", "lost"):   # 옷까지 잿빛이어야 한눈에 다르다
        fur, clothes = GREY, {dot: "#dcdcdc" if dot in "QWEV" else "#aeaeae" for dot in WEAR_COLORS}
    colors = {**COLORS, **clothes, "f": fur[0], "l": fur[1]}
    colors["s"] = "#"+"".join(f"{int(int(fur[0][i:i+2],16)*.76):02x}" for i in (1,3,5))
    rgba = {dot: bytes.fromhex(c[1:]) + b"\xff" for dot, c in colors.items()}
    rgba["."] = b"\0\0\0\0"
    raw = b""
    for row in draw(state, frame, wear):
        raw += (b"\0" + b"".join(rgba[dot] * scale for dot in row)) * scale

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    side = SIZE * scale
    return base64.b64encode(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b""))
