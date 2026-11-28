# -*- coding: utf-8 -*-
"""
价值注检测: 泊松模型胜平负概率 vs Pinnacle 真实独赢赔率。

之前系统用固定参考水位 0.90 算 EV(近似), 现在用 The Odds API 的真实赔率,
算 EV = 模型概率 × 赔率 - 1, 只推荐 EV > 安全边际 的价值注。

数据源:
  - 模型: football-data.co.uk 英超历史(泊松)
  - 赔率: The Odds API soccer_epl(Pinnacle, 行业最低抽水)

用法: python value_bet.py [--sport soccer_epl] [--margin 0.03]
"""
import sys

from football_predictor import PoissonModel
import fetch_data
from odds_api import fetch_parsed, SOCCER_LEAGUES
from betting_advice import TEAM_CN2EN, LEAGUE_CN

# football-data 队名 -> The Odds API 队名(反查 TEAM_CN2EN)
CN2EN_REVERSE = {v: k for k, v in TEAM_CN2EN.items()}
# 额外: The Odds API 用完整名, football-data 用缩写
NAME_MAP = {
    "Man United": "Manchester United", "Man City": "Manchester City",
    "Nott'm Forest": "Nottingham Forest", "Tottenham": "Tottenham Hotspur",
    "Wolves": "Wolverhampton Wanderers", "Newcastle": "Newcastle United",
    "West Ham": "West Ham United", "Leicester": "Leicester City",
    "Sheffield United": "Sheffield United", "Aston Villa": "Aston Villa",
    "Leeds": "Leeds United", "Coventry": "Coventry City",
    "Ipswich": "Ipswich Town", "Brighton": "Brighton and Hove Albion",
    "Bournemouth": "Bournemouth", "Everton": "Everton",
    "Crystal Palace": "Crystal Palace", "Fulham": "Fulham",
    "Brentford": "Brentford", "Chelsea": "Chelsea",
    "Arsenal": "Arsenal", "Liverpool": "Liverpool",
    "Southampton": "Southampton", "Burnley": "Burnley",
}


def to_odds_name(name):
    """football-data 队名 -> The Odds API 队名"""
    return NAME_MAP.get(name, CN2EN_REVERSE.get(name, name))


def main():
    argv = sys.argv[1:]
    sport = "soccer_epl"
    if "--sport" in argv:
        sport = argv[argv.index("--sport") + 1]
    margin = 0.03
    if "--margin" in argv:
        margin = float(argv[argv.index("--margin") + 1])

    lg_name = SOCCER_LEAGUES.get(sport, sport)
    # 训练模型(用 football-data 对应联赛)
    fd_code = {"soccer_epl": "E0", "soccer_spain_la_liga": "SP1",
               "soccer_germany_bundesliga": "D1", "soccer_italy_serie_a": "I1",
               "soccer_france_ligue_one": "F1"}.get(sport, "E0")
    print(f"训练泊松模型({lg_name}, football-data {fd_code})...")
    matches = []
    for sn in fetch_data.season_codes(4):
        try:
            matches += fetch_data.parse(fetch_data.fetch(sn, fd_code))
        except Exception as e:
            print(f"  {sn} 失败: {e}")
    model = PoissonModel()
    model.train(matches, method="dc")
    print(f"  完成: {len(model.attack)} 支球队, rho={model.rho:.3f}\n")

    # 拉真实赔率
    print(f"拉 The Odds API 赔率({lg_name}, Pinnacle)...")
    odds = fetch_parsed(sport)
    print(f"  {len(odds)} 场有赔率\n")

    print("=" * 72)
    print(f"价值注检测 ({lg_name} | 模型 vs Pinnacle 独赢赔率 | 安全边际 {margin*100:.0f}%)")
    print("=" * 72)
    bets = []
    for m in odds:
        if not m["h2h"]:
            continue
        home_odds_name = m["home"]
        away_odds_name = m["away"]
        # 找 football-data 队名(反查)
        home_fd = None
        away_fd = None
        for fd_name, odds_name in NAME_MAP.items():
            if odds_name == home_odds_name:
                home_fd = fd_name
            if odds_name == away_odds_name:
                away_fd = fd_name
        if not home_fd or not away_fd:
            continue
        try:
            probs, lh, la = model.score_probs(home_fd, away_fd)
        except KeyError:
            continue
        p_hw = sum(p for (x, y), p in probs.items() if x > y)
        p_dr = sum(p for (x, y), p in probs.items() if x == y)
        p_aw = sum(p for (x, y), p in probs.items() if x < y)
        # 模型概率 -> 对应赔率键
        model_probs = {home_odds_name: p_hw, "Draw": p_dr, away_odds_name: p_aw}
        # EV 各方向
        evs = []
        for name, p in model_probs.items():
            price = m["h2h"].get(name)
            if not price:
                continue
            ev = p * price - 1.0
            evs.append((name, p, price, ev))
        if not evs:
            continue
        best = max(evs, key=lambda x: x[3])
        name, p, price, ev = best
        flag = "★" if ev > margin else ("·" if ev > 0 else " ")
        print(f"{flag} {m['home']} vs {m['away']} | 模型 {p*100:.0f}% vs 赔率 {price:.2f} → EV {ev*100:+.1f}%")
        if ev > margin:
            bets.append((m, name, p, price, ev))
    print()
    if bets:
        print(f"■ 价值注(>安全边际): {len(bets)} 场")
        for m, name, p, price, ev in bets:
            print(f"  ★ {m['home']} vs {m['away']} → 下注 {name} @{price:.2f} "
                  f"(模型{p*100:.0f}%, EV {ev*100:+.1f}%)")
    else:
        print("■ 无价值注 —— 模型概率未显著高于庄家赔率(正常, 说明庄家定价有效)")


if __name__ == "__main__":
    main()
