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
    "4": "完场", "-1": "完场", "-12": "完场(加时/点球)",
    "-11": "推迟", "-14": "腰斩/取消",
}
# 完场状态码(有最终比分可复盘)
FINISHED_STATUS = ("-1", "-12", "4")

# bfdata 69 字段 -> 语义
BF_FIELDS = {
    0: "match_id", 2: "league", 5: "home", 8: "away",
    11: "kickoff", 13: "status", 14: "home_score", 15: "away_score",
    16: "ht_home", 17: "ht_away", 18: "home_red", 19: "away_red",
    20: "home_yellow", 21: "away_yellow", 24: "home_rank", 25: "away_rank",
    29: "asian_line", 37: "home_id", 38: "away_id", 43: "year",
    45: "league_id", 46: "ou_line",
}


def _fetch(path, tries=3, delay=3):
    """抓取球探数据, DNS 抖动时自动重试(3 次, 间隔 3 秒)"""
    last_err = None
    for i in range(tries):
        try:
            ts = str(int(time.time() * 1000))
            url = BASE + path + "?r=007" + ts
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                       "Referer": "https://live.titan007.com/"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:
            last_err = e
            if i < tries - 1:
                time.sleep(delay)
    raise last_err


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


# ---------- 水位数据: scoreOdds_bf.txt ----------

def parse_score_odds(text):
    """解析 scoreOdds_bf.txt 的水位数据(亚盘/大小球的初盘 vs 即时盘)。
    格式: 比赛id#时间点,标志,标志,公司1id,亚盘初盘水位,盘口,水位,亚盘即时水位,盘口,水位,
          公司2id,大小球初盘水位,盘口,水位,大小球即时水位,盘口,水位,标志
    返回: [{mid, time, ah_open(主水位,盘口,客水位), ah_live, ou_open(大水位,盘口,小水位), ou_live}]"""
    out = []
    for m in text.split("^"):
        if "#" not in m:
            continue
        mid = m.split("#")[0].strip().lstrip("\ufeff")
        segs = m.split("#")[1].split(";")
        latest = segs[-1] if segs else ""
        f = latest.split(",")
        if len(f) < 17:
            continue
        try:
            out.append({
                "mid": mid, "time": f[0],
                "ah_open": (f[4], f[5], f[6]),    # 亚盘初盘
                "ah_live": (f[7], f[8], f[9]),    # 亚盘即时
                "ou_open": (f[11], f[12], f[13]),  # 大小球初盘
                "ou_live": (f[14], f[15], f[16]),  # 大小球即时
            })
        except IndexError:
            continue
    return out


def fetch_score_odds():
    """当前水位数据(亚盘/大小球 初盘 vs 即时盘)"""
    return parse_score_odds(_fetch("scoreOdds_bf.txt"))


def fetch_over_results(date_str):
    """球探完场比分页(按日期, 覆盖全球所有联赛): 返回 {match_id: {home, away, hs, as, score}}。
    date_str 格式 'YYYYMMDD'。URL: https://bf.xunlei.bet/football/Over_YYYYMMDD.htm"""
    url = f"https://bf.xunlei.bet/football/Over_{date_str}.htm"
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Referer": "https://bf.xunlei.bet/"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    d = raw.decode("gb2312", errors="replace")

    def _clean(s):
        return re.sub(r"<[^>]+>", "", s).strip()

    results = {}
    for m in re.finditer(r"sId='(\d+)'[^>]*>(.*?)</tr>", d, re.S):
        sid = m.group(1)
        tds = re.findall(r"<td[^>]*>(.*?)</td>", m.group(2), re.S)
        if len(tds) < 7:
            continue
        sm = re.match(r"(\d+)\s*[-:]\s*(\d+)", _clean(tds[4]))
        if not sm:
            continue
        entry = {
            "home": _clean(tds[3]), "away": _clean(tds[5]),
            "hs": int(sm.group(1)), "as": int(sm.group(2)),
            "score": f"{sm.group(1)}:{sm.group(2)}",
        }
        # 终盘盘口(实时盘口, 开赛时的最终盘): 正数=主让, 负数=主受
        hdp_m = re.search(r"hdp_?\w*['\"]?\s*val=['\"]([^'\"]*)['\"]", m.group(2))
        ou_m = re.search(r"ou_?\w*['\"]?\s*val=['\"]([^'\"]*)['\"]", m.group(2))
        if hdp_m and hdp_m.group(1):
            entry["ah_line"] = hdp_m.group(1)  # 亚盘终盘
        if ou_m and ou_m.group(1):
            entry["ou_line"] = ou_m.group(1)  # 大小球终盘
        results[sid] = entry
    return results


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
