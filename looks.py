"""고양이마다 고른 이름, 털색, 옷을 looks.json에 적는다.

세션은 켤 때마다 새로 생기므로 세션이 아니라 (컴퓨터, 폴더)에 붙인다. 같은 폴더에서 켜면 같은 고양이다.
"""
import json
import os
import unicodedata

import config
import sprites

PLAIN = {"name": "", "fur": "", "wear": ""}   # 고르지 않음. 털색은 폴더 이름으로 정해진다
LONGEST = 16


def clean(name):
    return "".join(c for c in name if unicodedata.category(c)[0] != "C").strip()[:LONGEST]


class Looks:
    def __init__(self, path=None):
        self.path, self.broken = path or os.path.join(config.DATA, "looks.json"), False
        self.looks = {}   # (컴퓨터, 폴더) -> 고른 것
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                for one in json.load(f)["cats"]:
                    self.looks[str(one["machine"]), str(one["folder"])] = self.known(one)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            self.broken = True   # 고르지 않은 것으로 치되, 다음에 적을 때 망가진 파일을 남겨 둔다

    @staticmethod
    def known(one):
        """모르는 털색이나 옷은 고르지 않은 것으로."""
        fur, wear = one.get("fur"), one.get("wear")
        return {"name": clean(str(one.get("name") or "")), "fur": fur if fur in [f[0] for f in sprites.FURS] else "",
                "wear": wear if wear in list(sprites.WEARS) else ""}

    def of(self, s):
        return self.looks.get((s.machine, s.cwd), PLAIN)

    def choose(self, s, **chosen):
        """고른 것을 적는다. 못 적으면 OSError."""
        look = self.known(chosen)
        if look == PLAIN:
            self.looks.pop((s.machine, s.cwd), None)
        else:
            self.looks[s.machine, s.cwd] = look
        self.save()

    def rename(self, old, new):
        if old != new and any(machine == old for machine, _ in self.looks):
            self.looks = {((new if m == old else m), folder): look for (m, folder), look in self.looks.items()}
            try:
                self.save()
            except OSError:
                pass  # 지금 켜 둔 동안은 그대로 보인다

    def save(self):
        if self.broken:
            os.replace(self.path, self.path + ".broken")
            self.broken = False
        config.save(self.path, {"cats": [{"machine": m, "folder": folder, **look}
                                         for (m, folder), look in self.looks.items()]})
