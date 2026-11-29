# -*- coding: utf-8 -*-
"""
The Odds API 接入: 真实赔率(独赢h2h / 让分spreads / 大小球totals)。

免费档(Starter): 每月 ~500 请求, 覆盖全球 47 个足球联赛 + 多家博彩公司。
Pinnacle(平博) 是行业最低抽水的标杆庄家, 默认优先用它的赔率。

关键端点(已实测):
  GET /v4/sports/{sport}/odds?apiKey=&markets=h2h,spreads,totals&bookmakers=pinnacle
  返回每场比赛各公司的 h2h(独赢)/spreads(让分)/totals(大小球) 赔率。

用法:
    from odds_api import fetch_odds, best_bookmaker_odds
    matches = fetch_odds('soccer_epl')
    for m in matches:
        print(m['home'], m['h2h'], m['spreads'], m['totals'])
"""
import json
import os
import time
import urllib.request

BASE = "https://api.the-odds-api.com/v4"

# 赔率缓存 TTL(秒): 2 小时。常驻进程里同联赛 2 小时才拉一次,
# 18 联赛 × 12 次/天 ≈ 216 次/月, 在免费档 500 次/月内。
_CACHE_TTL = 7200
_odds_cache = {}  # sport -> (timestamp, data)

# 足球联赛 key -> 中文名
SOCCER_LEAGUES = {
    "soccer_epl": "英超", "soccer_england_championship": "英冠",
    "soccer_spain_la_liga": "西甲", "soccer_germany_bundesliga": "德甲",
    "soccer_italy_serie_a": "意甲", "soccer_france_ligue_one": "法甲",
    "soccer_netherlands_eredivisie": "荷甲", "soccer_portugal_primeira_liga": "葡超",
    "soccer_japan_j_league": "日职联", "soccer_korea_kleague1": "韩K联",
    "soccer_usa_mls": "美职业", "soccer_australia_aleague": "澳超",
    "soccer_china_superleague": "中超", "soccer_brazil_campeonato": "巴甲",
    "soccer_argentina_primera_division": "阿甲", "soccer_uefa_champs_league": "欧冠",
    "soccer_uefa_europa_league": "欧联", "soccer_turkey_super_league": "土超",
    "soccer_russia_premier_league": "俄超", "soccer_denmark_superliga": "丹超",
}


def get_key():
    key = os.environ.get("ODDS_API_KEY", "")
    if not key and os.path.exists(".env"):
        for line in open(".env", encoding="utf-8"):
            line = line.strip()
            if line.startswith("ODDS_API_KEY="):
                key = line.split("=", 1)[1].strip()
    return key


_key_pool = None
_key_idx = 0


def get_keys():
    """返回可用 key 列表: 优先 ODDS_API_KEYS(JSON数组池), 否则单个 ODDS_API_KEY"""
    global _key_pool
    if _key_pool is not None:
        return _key_pool
    pool = os.environ.get("ODDS_API_KEYS", "")
    if pool:
        try:
            keys = json.loads(pool)
            if isinstance(keys, list) and keys:
                _key_pool = keys
                return _key_pool
        except (json.JSONDecodeError, TypeError):
            pass
    k = get_key()
    _key_pool = [k] if k else []
    return _key_pool


def next_key():
    """轮换取下一个 key(32个key轮流用, 摊薄每个key的月配额)"""
    global _key_idx
    keys = get_keys()
    if not keys:
        return ""
    k = keys[_key_idx % len(keys)]
    _key_idx += 1
    return k


def fetch_odds(sport="soccer_epl", markets="h2h,spreads,totals",
               bookmakers="pinnacle,bet365,williamhill", tries=3, delay=3):
    """拉某联赛的赔率, 返回原始 JSON 列表(自动轮换 key 池 + DNS 重试)"""
    last_err = None
    for i in range(tries):
        key = next_key()
        url = (f"{BASE}/sports/{sport}/odds?apiKey={key}"
               f"&markets={markets}&bookmakers={bookmakers}")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            last_err = e
            if i < tries - 1:
                time.sleep(delay)
    raise last_err


def parse_match(raw, prefer="pinnacle"):
    """解析单场比赛, 提取首选公司的 h2h/spreads/totals"""
    out = {
        "home": raw.get("home_team"), "away": raw.get("away_team"),
        "time": raw.get("commence_time"), "h2h": None,
        "spreads": None, "totals": None, "bookmaker": None,
    }
    bookmakers = raw.get("bookmakers", [])
    if not bookmakers:
        return out
    # 优先 prefer 公司, 否则第一家
    bk = next((b for b in bookmakers if b.get("key") == prefer), bookmakers[0])
    out["bookmaker"] = bk.get("key")
    for market in bk.get("markets", []):
        mkey = market.get("key")
        if mkey == "h2h":
            h2h = {}
            for o in market.get("outcomes", []):
                h2h[o.get("name")] = o.get("price")
            out["h2h"] = h2h
        elif mkey == "spreads":
            spreads = {}
            for o in market.get("outcomes", []):
                spreads[o.get("name")] = (o.get("point"), o.get("price"))
            out["spreads"] = spreads
        elif mkey == "totals":
            totals = {}
            for o in market.get("outcomes", []):
                totals[o.get("name")] = (o.get("point"), o.get("price"))
            out["totals"] = totals
    return out


def fetch_parsed(sport="soccer_epl", **kw):
    return [parse_match(m) for m in fetch_odds(sport, **kw)]


_scores_cache = {}  # sport -> (timestamp, data)


def fetch_scores(sport="soccer_epl", days_from=2):
    """查过去 N 天该联赛的完场比分(用于复盘结算)。
    返回 [{home, away, hs, as, score, time}], 带 TTL 缓存省配额"""
    now = time.time()
    cached = _scores_cache.get(sport)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    key = next_key()
    url = f"{BASE}/sports/{sport}/scores?apiKey={key}&daysFrom={days_from}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = json.loads(r.read().decode())
    except Exception:
        return cached[1] if cached else []
    out = []
    for m in raw:
        if not m.get("completed"):
            continue
        smap = {x.get("name"): x.get("score", "0") for x in m.get("scores", [])}
        out.append({
            "home": m.get("home_team"), "away": m.get("away_team"),
            "hs": smap.get(m.get("home_team"), "0"),
            "as": smap.get(m.get("away_team"), "0"),
            "score": f"{smap.get(m.get('home_team'),'0')}:{smap.get(m.get('away_team'),'0')}",
            "time": m.get("commence_time", ""),
        })
    _scores_cache[sport] = (now, out)
    return out


def implied_prob(h2h):
    """去抽水隐含概率: 1/赔率 归一化"""
    if not h2h:
        return None
    inv = {k: 1.0 / v for k, v in h2h.items() if v}
    s = sum(inv.values())
    return {k: v / s for k, v in inv.items()} if s else None


def value_bet(model_prob, h2h, margin=0.0):
    """价值注检测: 模型概率 vs 庄家独赢赔率。
    返回 (方向, EV)。EV = 模型概率 * 赔率 - 1, EV > margin 才是价值注。"""
    if not h2h:
        return None, 0.0
    best = None
    for name, prob in model_prob.items():
        if name not in h2h:
            continue
        ev = prob * h2h[name] - 1.0
        if best is None or ev > best[0]:
            best = (ev, name)
    return (best[1], best[0]) if best else (None, 0.0)


if __name__ == "__main__":
    print("=== The Odds API 英超赔率(Pinnacle) ===")
    for m in fetch_parsed("soccer_epl")[:5]:
        print(f"\n■ {m['home']} vs {m['away']} | {m['time']} | 公司:{m['bookmaker']}")
        if m["h2h"]:
            print(f"   独赢: {m['h2h']}")
        if m["spreads"]:
            print(f"   让分: {m['spreads']}")
        if m["totals"]:
            print(f"   大小: {m['totals']}")
