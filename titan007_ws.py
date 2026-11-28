# -*- coding: utf-8 -*-
"""
球探网(titan007) 足球数据客户端 —— 完整比分 + 盘口 + 队名。

数据源(已逆向):
  1. HTTP 完整快照: livestatic.titan007.com/vbsxml/bfdata_ut.js
     JSONP 格式 var A=Array(N), 每场 69 个 ^ 分隔字段, 含队名/比分/亚盘/大小球盘口。
     定时 GET 即可拿到最新数据(含进行中比赛的实时比分)。
  2. WS 实时推送: wss://live.titan007.com/stream?channels=zqlivechange&token=xxx
     gzip 压缩的比分变化(需先 GET /commoninterface 拿 JWT), 用于秒级更新。

bfdata 关键字段(69 字段, ^ 分隔):
  0 比赛id  2 联赛名  5 主队名  8 客队名  11 开赛时间HH:MM  12 完整时间戳
  13 状态  14 主比分  15 客比分  16 半场主  17 半场客
  18 主红牌  19 客红牌  20 主黄牌  21 客黄牌
  24 主排名  25 客排名  29 亚盘让球盘  37 主队id  38 客队id
  43 年份  45 联赛id  46 大小球盘口  52 主队赔率

状态码: 0未开 1上半场 2中场 3下半场 4完场 5加时 -1取消/推迟

用法:
    from titan007_ws import fetch_matches
    for m in fetch_matches():
        print(m["home"], m["home_score"], m["away_score"], m["away"], m["asian_line"])
"""
import json
import re
import time
import urllib.parse
import urllib.request

import websocket

BF_URL = "https://livestatic.titan007.com/vbsxml/bfdata_ut.js?r=007"
TOKEN_URL = "https://live.titan007.com/commoninterface"
WS_URL = "wss://live.titan007.com/stream"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

STATUS_MAP = {
    "0": "未开赛", "1": "上半场", "2": "中场", "3": "下半场",
    "4": "完场", "5": "加时", "-1": "取消/推迟", "-11": "推迟", "-14": "腰斩",
}

# bfdata 69 字段 → 语义
BF_FIELDS = {
    0: "match_id", 1: "color", 2: "league", 5: "home", 8: "away",
    11: "kickoff", 12: "timestamp", 13: "status", 14: "home_score",
    15: "away_score", 16: "ht_home", 17: "ht_away", 18: "home_red",
    19: "away_red", 20: "home_yellow", 21: "away_yellow",
    24: "home_rank", 25: "away_rank", 29: "asian_line",
    37: "home_id", 38: "away_id", 43: "year", 45: "league_id",
    46: "ou_line", 52: "home_odds",
}


def fetch_bfdata_raw():
    """GET bfdata_ut.js 返回原始文本"""
    req = urllib.request.Request(BF_URL, headers={"User-Agent": UA,
                                                  "Referer": "https://live.titan007.com/"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace")


def parse_bfdata(text):
    """解析 bfdata_ut.js 的 A 数组, 返回比赛 dict 列表"""
    matches = []
    for e in re.findall(r'A\[\d+\]="([^"]*)"', text):
        f = e.split("^")
        m = {"status_text": STATUS_MAP.get(f[13], f[13])}
        for idx, name in BF_FIELDS.items():
            m[name] = f[idx] if idx < len(f) else ""
        matches.append(m)
    return matches


def fetch_matches():
    """完整快照: 返回当前所有比赛(含队名/比分/盘口)"""
    return parse_bfdata(fetch_bfdata_raw())


def get_token():
    req = urllib.request.Request(TOKEN_URL, headers={"User-Agent": UA,
                                                     "Referer": "https://live.titan007.com/"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace").strip()


class Titan007Client:
    """WS 实时推送客户端(秒级比分变化), 与 bfdata 快照配合使用"""

    def __init__(self, channel="zqlivechange", token=None):
        self.channel = channel
        self.token = token or get_token()
        self.ws = None

    def connect(self):
        url = (WS_URL + "?channels=" + urllib.parse.quote(self.channel)
               + "&token=" + urllib.parse.quote(self.token))
        self.ws = websocket.create_connection(
            url, timeout=20, header=["User-Agent: " + UA,
                                     "Origin: https://live.titan007.com"])
        return self.ws

    def recv_change(self, timeout=30):
        """收一条变化消息, 返回 [(频道, 变化文本)]"""
        self.ws.settimeout(timeout)
        raw = self.ws.recv()
        if isinstance(raw, str):
            obj = json.loads(raw)
        else:
            import zlib
            obj = json.loads(zlib.decompress(bytes(raw), 16 + zlib.MAX_WBITS)
                             .decode("utf-8", errors="replace"))
        return list(obj.items())

    def close(self):
        if self.ws:
            self.ws.close()


if __name__ == "__main__":
    print("=== 球探网完整比分快照(HTTP bfdata_ut.js) ===")
    matches = fetch_matches()
    print(f"共 {len(matches)} 场比赛\n")
    shown = 0
    for m in matches:
        if m["home_score"] == "" and m["away_score"] == "":
            continue
        print(f"  [{m['status_text']}] {m['home']} {m['home_score']}-{m['away_score']} {m['away']}"
              f" | 亚盘{m['asian_line']} 大小{m['ou_line']} | 排名{m['home_rank']}/{m['away_rank']}"
              f" | {m['kickoff']}")
        shown += 1
        if shown >= 15:
            break
