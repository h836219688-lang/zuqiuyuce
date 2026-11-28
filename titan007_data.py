# -*- coding: utf-8 -*-
"""
球探网(titan007) 完整数据模块。

三个数据源(均已逆向, 需带 ?r=007 + 时间戳参数):
  1. bfdata_ut.js  当前比分快照: 含队名/比分/状态/亚盘盘口/大小球盘口/未来赛程
  2. panlu_ut.js   历史盘路: 含球队id/比分/亚盘盘口(近期历史)
  3. alias3.txt    球队 id -> 中文队名映射

用法:
    from titan007_data import fetch_bfdata, fetch_panlu, fetch_alias
    matches = fetch_bfdata()              # 当前比赛(含未来赛程+盘口)
    alias = fetch_alias()                 # {球队id: 中文名}
    records = fetch_panlu()               # 历史盘口记录
"""
import re
import time
import urllib.request

BASE = "https://livestatic.titan007.com/vbsxml/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

STATUS_MAP = {
    "0": "未开赛", "1": "上半场", "2": "中场", "3": "下半场",
    "4": "完场", "5": "加时", "-1": "取消/推迟", "-11": "推迟", "-14": "腰斩",
}

# bfdata 69 字段 -> 语义
BF_FIELDS = {
    0: "match_id", 2: "league", 5: "home", 8: "away",
    11: "kickoff", 13: "status", 14: "home_score", 15: "away_score",
    16: "ht_home", 17: "ht_away", 18: "home_red", 19: "away_red",
    20: "home_yellow", 21: "away_yellow", 24: "home_rank", 25: "away_rank",
    29: "asian_line", 37: "home_id", 38: "away_id", 43: "year",
    45: "league_id", 46: "ou_line",
}


def _fetch(path):
    ts = str(int(time.time() * 1000))
    url = BASE + path + "?r=007" + ts
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Referer": "https://live.titan007.com/"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_alias():
    """球队 id -> 中文队名"""
    d = _fetch("alias3.txt")
    alias = {}
    for m in re.findall(r"(\d+)\^3\^([^,]+)", d):
        alias[m[0]] = m[1]
    return alias


def parse_bfdata(text):
    """解析 bfdata_ut.js 的 A 数组"""
    matches = []
    for e in re.findall(r'A\[\d+\]="([^"]*)"', text):
        f = e.split("^")
        m = {"status_text": STATUS_MAP.get(f[13], f[13])}
        for idx, name in BF_FIELDS.items():
            m[name] = f[idx] if idx < len(f) else ""
        matches.append(m)
    return matches


def fetch_bfdata():
    """当前比分快照(含未来赛程+盘口)"""
    return parse_bfdata(_fetch("bfdata_ut.js"))


def parse_panlu(text):
    """解析 panlu_ut.js 历史盘路记录。
    字段: 联赛,颜色,日期,主队id,客队id,主比分,客比分,半场主,半场客,盘口[,水位...]"""
    records = []
    for m in re.findall(r"p\[\d+\]=\[([^\]]*)\]", text):
        f = [x.strip().strip("'") for x in m.split(",")]
        if len(f) < 10:
            continue
        records.append({
            "league": f[0], "date": f[2], "home_id": f[3], "away_id": f[4],
            "home_score": f[5], "away_score": f[6],
            "ht_home": f[7], "ht_away": f[8], "line": f[9],
            "extra": f[10:],
        })
    return records


def fetch_panlu():
    """历史盘路记录"""
    return parse_panlu(_fetch("panlu_ut.js"))


def filter_leagues(matches, leagues):
    """按联赛中文名过滤(如 ['英超','西甲','日职联'])"""
    if not leagues:
        return matches
    return [m for m in matches if m["league"] in leagues]


def resolve_names(records, alias):
    """把盘路记录的球队id替换为队名"""
    for r in records:
        r["home_name"] = alias.get(r["home_id"], r["home_id"])
        r["away_name"] = alias.get(r["away_id"], r["away_id"])
    return records


if __name__ == "__main__":
    print("=== 球探数据源测试 ===")
    alias = fetch_alias()
    print(f"球队别名表: {len(alias)} 支球队")

    bf = fetch_bfdata()
    print(f"当前比分快照: {len(bf)} 场")

    pl = fetch_panlu()
    print(f"历史盘路记录: {len(pl)} 条")
    if pl:
        print(f"  样例: {pl[0]}")

    # 未来赛程(未开赛)
    future = [m for m in bf if m["status"] == "0"]
    print(f"  未来赛程(未开赛): {len(future)} 场, 含盘口 {sum(1 for m in future if m['asian_line'])} 场")
