# -*- coding: utf-8 -*-
"""
ML 模型: 特征工程 + XGBoost, 预测大小球/亚盘, 与泊松模型对打。
特征(全部赛前可得, 无泄漏):
  1. 市场特征: AvgH/AvgD/AvgA 隐含概率 + Avg>2.5 大球隐含概率 (庄家共识)
  2. 状态特征: 主/客队近5场进球/失球/积分/胜率 + 主场/客场近5场
  3. 体能赛程: 休息天数 + 一周双赛标志
  4. 实力特征: Elo 差值 + 赛季场均进球/失球

用法:
    python ml_model.py                    # 英超滚动回测
    python ml_model.py --league 西甲       # 聚焦单一联赛
"""
import csv
import io
import math
import sys
import urllib.request
from collections import defaultdict, deque
from datetime import datetime

import numpy as np
import xgboost as xgb

from football_predictor import split_line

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
        date = row.get("Date") or ""
        try:
            dt = datetime.strptime(date, "%d/%m/%Y")
        except ValueError:
            dt = datetime(2000, 1, 1)
        rows.append({
            "h": h, "a": a, "hg": hg, "ag": ag, "season": season, "date": dt,
            "avg_h": pf(row.get("AvgH")), "avg_d": pf(row.get("AvgD")),
            "avg_a": pf(row.get("AvgA")),
            "avg_over": pf(row.get("Avg>2.5")),
            "avg_under": pf(row.get("Avg<2.5")),
            # 多家公司赔率(用于算分歧度, 伤停/消息的市场反应代理)
            "odds_h": [pf(row.get(c)) for c in
                       ["B365H", "BWH", "IWH", "PSH", "WHH", "VCH"]],
            "odds_d": [pf(row.get(c)) for c in
                       ["B365D", "BWD", "IWD", "PSD", "WHD", "VCD"]],
            "odds_over": [pf(row.get(c)) for c in
                          ["B365>2.5", "P>2.5", "Max>2.5", "Avg>2.5"]],
            "b365_over": pf(row.get("B365>2.5")),
            "b365_under": pf(row.get("B365<2.5")),
            "ahh": pf(row.get("AHh")),
            "ahh_home": pf(row.get("B365AHH")),
            "ahh_away": pf(row.get("B365AHA")),
        })
    rows.sort(key=lambda r: r["date"])
    return rows


def actual_result(x, line):
    o = 0.0
    for sub, w in split_line(line):
        m = x - sub
        r = 1.0 if m > 0 else (-1.0 if m < 0 else 0.0)
        o += w * r
    return o


class TeamState:
    """滚动维护单队状态, 特征只在赛前计算"""

    def __init__(self):
        self.recent = deque(maxlen=5)          # (进球, 失球, 积分)
        self.home_recent = deque(maxlen=5)     # (进球, 失球)
        self.away_recent = deque(maxlen=5)
        self.last_date = None
        self.elo = 1500.0
        self.season_gf = 0
        self.season_ga = 0
        self.season_games = 0

    def _avg(self, dq, idx):
        if not dq:
            return 0.0
        return sum(x[idx] for x in dq) / len(dq)

    def features(self, cur_date):
        rest = (cur_date - self.last_date).days if self.last_date else 14
        midweek = 1 if (self.last_date and 0 < rest <= 3) else 0
        gf5 = self._avg(self.recent, 0)
        ga5 = self._avg(self.recent, 1)
        pts5 = self._avg(self.recent, 2)
        wins = sum(1 for x in self.recent if x[2] > 1)
        wr5 = wins / len(self.recent) if self.recent else 0.0
        hgf = self._avg(self.home_recent, 0)
        hga = self._avg(self.home_recent, 1)
        agf = self._avg(self.away_recent, 0)
        aga = self._avg(self.away_recent, 1)
        sgf = self.season_gf / self.season_games if self.season_games else 1.2
        sga = self.season_ga / self.season_games if self.season_games else 1.2
        return [gf5, ga5, pts5, wr5, hgf, hga, agf, aga, rest, midweek, sgf, sga]

    def update(self, gf, ga, is_home, date):
        pts = 3 if gf > ga else (1 if gf == ga else 0)
        self.recent.append((gf, ga, pts))
        if is_home:
            self.home_recent.append((gf, ga))
        else:
            self.away_recent.append((gf, ga))
        self.season_gf += gf
        self.season_ga += ga
        self.season_games += 1
        self.last_date = date


def elo_update(r_home, r_away, gf, ga, k=25.0):
    if gf > ga:
        actual_h, actual_a = 1.0, 0.0
    elif gf == ga:
        actual_h, actual_a = 0.5, 0.5
    else:
        actual_h, actual_a = 0.0, 1.0
    exp_h = 1.0 / (1.0 + 10 ** ((r_away - r_home) / 400.0))
    exp_a = 1.0 - exp_h
    return r_home + k * (actual_h - exp_h), r_away + k * (actual_a - exp_a)


def build_features(rows):
    """按时间遍历, 为每场构建赛前特征向量, 同时更新状态(无泄漏)"""
    states = defaultdict(TeamState)
    X = []
    meta = []  # 保存每场的原始信息用于标签/回测
    for r in rows:
        hs = states[r["h"]]
        as_ = states[r["a"]]
        f_home = hs.features(r["date"])
        f_away = as_.features(r["date"])
        # 市场隐含概率
        mkt = [0.0, 0.0, 0.0]
        if r["avg_h"] and r["avg_d"] and r["avg_a"]:
            inv = [1 / r["avg_h"], 1 / r["avg_d"], 1 / r["avg_a"]]
            s = sum(inv)
            mkt = [x / s for x in inv]
        mkt_over = 1 / r["avg_over"] if r["avg_over"] else 0.5
        elo_diff = hs.elo - as_.elo
        # 赔率分歧度: 多家公司赔率标准差/均值, 反映市场不确定度(伤停/消息代理)
        def _disp(vals):
            v = [x for x in vals if x]
            if len(v) < 2:
                return 0.0
            m = sum(v) / len(v)
            return (sum((x - m) ** 2 for x in v) / len(v)) ** 0.5 / m
        disp_h = _disp(r["odds_h"])
        disp_d = _disp(r["odds_d"])
        disp_over = _disp(r["odds_over"])
        feat = f_home + f_away + mkt + [mkt_over, elo_diff, disp_h, disp_d, disp_over]
        X.append(feat)
        meta.append(r)
        # 更新状态(赛后)
        hs.update(r["hg"], r["ag"], True, r["date"])
        as_.update(r["ag"], r["hg"], False, r["date"])
        hs.elo, as_.elo = elo_update(hs.elo, as_.elo, r["hg"], r["ag"])
    return np.array(X, dtype=float), meta


def make_labels(meta, kind):
    y = []
    keep = []
    for r in meta:
        if kind == "ou":
            y.append(1 if r["hg"] + r["ag"] >= 3 else 0)
            keep.append(r)
        else:  # 亚盘: 上盘赢盘=1, 输盘=0, 走盘剔除
            if r["ahh"] is None:
                continue
            line = -r["ahh"]
            o = actual_result(r["hg"] - r["ag"], line)
            if abs(o) < 1e-9:
                continue  # 走盘剔除
            y.append(1 if o > 0 else 0)
            keep.append(r)
    return np.array(y, dtype=int), keep


def bet_eval(meta_keep, preds, kind):
    """用 B365 真实水位 + 模型概率下 EV>0 的注, 返回盈亏列表"""
    bets = []
    for r, p in zip(meta_keep, preds):
        if kind == "ou":
            if r["b365_over"] is None or r["b365_under"] is None:
                continue
            net_over = r["b365_over"] - 1.0
            net_under = r["b365_under"] - 1.0
            ev_over = p * net_over - (1 - p)
            ev_under = (1 - p) * net_under - p
            over = r["hg"] + r["ag"] >= 3
            if ev_over > 0:
                bets.append(net_over if over else -1.0)
            elif ev_under > 0:
                bets.append(net_under if not over else -1.0)
        else:
            if r["ahh_home"] is None or r["ahh_away"] is None:
                continue
            line = -r["ahh"]
            upper_net = (r["ahh_home"] if line > 0 else r["ahh_away"]) - 1.0
            lower_net = (r["ahh_away"] if line > 0 else r["ahh_home"]) - 1.0
            ev_upper = p * upper_net - (1 - p)
            ev_lower = (1 - p) * lower_net - p
            o = actual_result(r["hg"] - r["ag"], line)
            if ev_upper > 0:
                bets.append(upper_net if o > 0 else -1.0)
            elif ev_lower > 0:
                bets.append(lower_net if o < 0 else -1.0)
    return bets


def bet_eval_margin(meta_keep, preds, kind, margin=0.0):
    """分歧下注: 只在模型概率与市场去抽水隐含概率偏离 >= margin 时下注"""
    bets = []
    for r, p in zip(meta_keep, preds):
        if kind == "ou":
            if None in (r["b365_over"], r["b365_under"], r["avg_over"], r["avg_under"]):
                continue
            inv_o = 1 / r["avg_over"]
            inv_u = 1 / r["avg_under"]
            p_mkt = inv_o / (inv_o + inv_u)  # 市场去抽水大球概率
            over = r["hg"] + r["ag"] >= 3
            if p > p_mkt + margin:
                bets.append((r["b365_over"] - 1) if over else -1.0)
            elif p < p_mkt - margin:
                bets.append((r["b365_under"] - 1) if not over else -1.0)
        else:
            if r["ahh_home"] is None or r["ahh_away"] is None:
                continue
            line = -r["ahh"]
            upper_net = (r["ahh_home"] if line > 0 else r["ahh_away"]) - 1.0
            lower_net = (r["ahh_away"] if line > 0 else r["ahh_home"]) - 1.0
            inv_u = 1 / (1 + upper_net)
            inv_l = 1 / (1 + lower_net)
            p_mkt = inv_u / (inv_u + inv_l)  # 市场去抽水上盘概率
            o = actual_result(r["hg"] - r["ag"], line)
            if p > p_mkt + margin:
                bets.append(upper_net if o > 0 else -1.0)
            elif p < p_mkt - margin:
                bets.append(lower_net if o < 0 else -1.0)
    return bets


def report(name, bets):
    n = len(bets)
    if n == 0:
        print(f"  {name}: 无 EV>0 注")
        return
    wins = sum(1 for b in bets if b > 0)
    pnl = sum(bets)
    print(f"  {name}: 下注 {n} 场, 盈利注 {wins}({wins/n*100:.1f}%), "
          f"盈亏 {pnl:+.2f} 单位, ROI {pnl/n*100:+.2f}%")


def main():
    argv = sys.argv[1:]
    lg = "英超"
    if "--league" in argv:
        lg = argv[argv.index("--league") + 1]
    code = LEAGUE_CODES.get(lg, "E0")
    # 博彩赔率数据从 1920 赛季起才有, 1718/1819 无赔率列
    seasons = ["1920", "2021", "2122", "2223", "2324", "2425"]

    cache = {}
    for sn in seasons:
        cache[sn] = parse_season(fetch(sn, code), sn)
        print(f"  下载 {lg} {sn}: {len(cache[sn])} 场")

    # 训练一次, 存所有滚动预测, 再按不同 margin 评估
    results = []  # (kind, keep_te, preds_k)
    for i in range(2, len(seasons)):
        train = cache[seasons[i - 2]] + cache[seasons[i - 1]]
        test = cache[seasons[i]]
        X_tr, meta_tr = build_features(train)
        X_te, meta_te = build_features(test)
        for kind in ["ou", "ah"]:
            y_tr, keep_tr = make_labels(meta_tr, kind)
            if len(keep_tr) == 0:
                continue
            keep_ids = {id(r) for r in keep_tr}
            X_tr_k = np.array([x for x, r in zip(X_tr, meta_tr) if id(r) in keep_ids])
            model = xgb.XGBClassifier(
                n_estimators=300, max_depth=4, learning_rate=0.05,
                subsample=0.8, colsample_bytree=0.8, eval_metric="logloss",
                tree_method="hist", n_jobs=4, random_state=42)
            model.fit(X_tr_k, y_tr)
            preds_all = model.predict_proba(X_te)[:, 1]
            _, keep_te = make_labels(meta_te, kind)
            keep_ids_te = {id(r) for r in keep_te}
            preds_k = [p for p, r in zip(preds_all, meta_te) if id(r) in keep_ids_te]
            results.append((kind, keep_te, preds_k))
        print(f"  {seasons[i]} 测试完成")

    print(f"\n{lg} ML(XGBoost) 分歧下注策略对比:")
    for margin in [0.0, 0.03, 0.05, 0.08]:
        all_bets = {"ou": [], "ah": []}
        for kind, keep_te, preds_k in results:
            bets = bet_eval_margin(keep_te, preds_k, kind, margin)
            all_bets[kind] += bets
        print(f"\n  分歧阈值 margin={margin:.2f}")
        report("大小球 2.5", all_bets["ou"])
        report("亚盘(实际让球盘)", all_bets["ah"])


if __name__ == "__main__":
    main()
