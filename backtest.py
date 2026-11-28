# -*- coding: utf-8 -*-
"""
真实水位回测: 模型概率 vs Bet365 真实赔率, 只下 EV>0 的注, 检验长期能否盈利。
数据源 football-data.co.uk (含 B365 大小球2.5赔率 + 亚盘让球/水位)。

用法:
    python backtest.py                 # 英超 2122+2223 训练, 2324 测试
    python backtest.py --league 西甲
    python backtest.py --dc
"""
import csv
import io
import sys
import urllib.request
from collections import defaultdict

from football_predictor import PoissonModel, settle, ev_of, split_line, win_rate

LEAGUE_CODES = {"英超": "E0", "西甲": "SP1", "德甲": "D1", "意甲": "I1", "法甲": "F1"}


def fetch(season, code):
    url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return raw.decode("utf-8-sig", errors="replace")


def pf(s):
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def parse_season(text, season):
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        h = (row.get("HomeTeam") or "").strip()
        a = (row.get("AwayTeam") or "").strip()
        try:
            hg, ag = int(row.get("FTHG")), int(row.get("FTAG"))
        except (ValueError, TypeError):
            continue
        if not h or not a:
            continue
        rows.append({
            "h": h, "a": a, "hg": hg, "ag": ag, "season": season,
            "b365_over": pf(row.get("B365>2.5")),   # 大球 decimal 赔率(含本金)
            "b365_under": pf(row.get("B365<2.5")),  # 小球 decimal 赔率
            "ahh": pf(row.get("AHh")),              # 主队让球(负=主让, 正=主受)
            "ahh_home": pf(row.get("B365AHH")),     # 主队亚盘水位(decimal)
            "ahh_away": pf(row.get("B365AHA")),     # 客队亚盘水位(decimal)
        })
    return rows


def actual_result(x, line):
    o = 0.0
    for sub, w in split_line(line):
        m = x - sub
        r = 1.0 if m > 0 else (-1.0 if m < 0 else 0.0)
        o += w * r
    return o


def profit(o, net_odds):
    """结算 o ∈ {-1,-0.5,0,0.5,1} → 每押 1 元净盈亏。net_odds 为净赔率(赢赚多少)"""
    if o > 0.999:
        return net_odds
    if o < -0.999:
        return -1.0
    if abs(o) < 0.001:
        return 0.0
    if o > 0:
        return net_odds / 2
    return -0.5


def invert(res):
    return {"full_win": res["full_loss"], "half_win": res["half_loss"],
            "push": res["push"], "half_loss": res["half_win"],
            "full_loss": res["full_win"]}


def backtest_ou(rows, model):
    """大小球 2.5: 模型大球概率 vs B365 赔率"""
    bets = []
    for r in rows:
        if r["b365_over"] is None or r["b365_under"] is None:
            continue
        try:
            probs, _, _ = model.score_probs(r["h"], r["a"])
        except KeyError:
            continue
        p_over = win_rate(settle(probs, lambda s: s[0] + s[1], 2.5))
        net_over = r["b365_over"] - 1.0
        net_under = r["b365_under"] - 1.0
        ev_over = p_over * net_over - (1 - p_over)
        ev_under = (1 - p_over) * net_under - p_over
        over = (r["hg"] + r["ag"]) >= 3
        if ev_over > 0:
            bets.append(net_over if over else -1.0)
        elif ev_under > 0:
            bets.append(net_under if not over else -1.0)
    return bets


def backtest_ah(rows, model):
    """亚盘: 用每场实际让球盘, 模型 vs B365 水位"""
    bets = []
    for r in rows:
        if r["ahh"] is None or r["ahh_home"] is None or r["ahh_away"] is None:
            continue
        try:
            probs, _, _ = model.score_probs(r["h"], r["a"])
        except KeyError:
            continue
        line = -r["ahh"]  # 主队让球数(正=主让)
        res = settle(probs, lambda s: s[0] - s[1], line)
        # 上盘 = 让球方: line>0 主让→主队, line<0 客让→客队
        upper_net = (r["ahh_home"] if line > 0 else r["ahh_away"]) - 1.0
        lower_net = (r["ahh_away"] if line > 0 else r["ahh_home"]) - 1.0
        ev_upper = ev_of(res, upper_net)
        ev_lower = ev_of(invert(res), lower_net)
        o = actual_result(r["hg"] - r["ag"], line)
        if ev_upper > 0:
            bets.append(profit(o, upper_net))
        elif ev_lower > 0:
            bets.append(profit(-o, lower_net))
    return bets


def report(name, bets):
    n = len(bets)
    if n == 0:
        print(f"{name}: 无 EV>0 注")
        return
    wins = sum(1 for b in bets if b > 0)
    pnl = sum(bets)
    print(f"{name}: 下注 {n} 场, 盈利注 {wins} 场({wins/n*100:.1f}%), "
          f"盈亏 {pnl:+.2f} 单位, ROI {pnl/n*100:+.2f}%")


def main():
    argv = sys.argv[1:]
    lg = "英超"
    if "--league" in argv:
        lg = argv[argv.index("--league") + 1]
    code = LEAGUE_CODES.get(lg, "E0")
    use_dc = "--dc" in argv
    roll = "--roll" in argv

    if roll:
        seasons = ["1718", "1819", "1920", "2021", "2122", "2223", "2324", "2425"]
        cache = {}
        for sn in seasons:
            cache[sn] = parse_season(fetch(sn, code), sn)
            print(f"  下载 {lg} {sn}: {len(cache[sn])} 场")
        all_ou, all_ah = [], []
        for i in range(2, len(seasons)):
            train = cache[seasons[i - 2]] + cache[seasons[i - 1]]
            test = cache[seasons[i]]
            model = PoissonModel()
            model.train([(r['h'], r['a'], r['hg'], r['ag']) for r in train],
                        method="dc" if use_dc else "poisson")
            ou = backtest_ou(test, model)
            ah = backtest_ah(test, model)
            all_ou += ou
            all_ah += ah
            print(f"  {seasons[i]} 测试: 大小球下注 {len(ou)} 场, 亚盘下注 {len(ah)} 场")
        print(f"\n{lg} 滚动回测汇总 (模型: {'Dixon-Coles' if use_dc else '双泊松'})")
        report("大小球 2.5", all_ou)
        report("亚盘(实际让球盘)", all_ah)
        return

    train_rows = []
    for sn in ["2122", "2223"]:
        train_rows += parse_season(fetch(sn, code), sn)
    test_rows = parse_season(fetch("2324", code), "2324")
    print(f"{lg}: 训练 {len(train_rows)} 场, 测试 {len(test_rows)} 场 (真实 B365 水位回测)")

    model = PoissonModel()
    model.train([(r['h'], r['a'], r['hg'], r['ag']) for r in train_rows],
                method="dc" if use_dc else "poisson")
    print(f"模型: {'Dixon-Coles rho=' + format(model.rho, '.3f') if use_dc else '双泊松'}")

    report("大小球 2.5", backtest_ou(test_rows, model))
    report("亚盘(实际让球盘)", backtest_ah(test_rows, model))


if __name__ == "__main__":
    main()
