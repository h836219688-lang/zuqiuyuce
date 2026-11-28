# -*- coding: utf-8 -*-
"""
模型预测校准度检验: 回答"预测准不准"。
指标:
  1. 校准表: 模型预测概率(分桶) vs 实际命中率, 越贴近对角线越准
  2. Brier 分数: mean((预测概率 - 实际结果)^2), 越小越准。
     - 0.0 完美, 0.25 = 无信息(对半猜), 越接近 0 越好
  3. 平均绝对误差 MAE

数据: football-data.co.uk 英超 2122+2223 训练, 2324 测试
用法: python calibration.py [--league 西甲] [--dc]
"""
import math
import sys
from collections import defaultdict

import backtest
from football_predictor import PoissonModel, settle, win_rate


def calib_table(name, preds, actuals):
    """preds/actuals 为等长列表(预测概率, 实际0/1)。打印分桶校准表, 返回 (brier, mae)"""
    buckets = defaultdict(lambda: [0, 0])
    for p, y in zip(preds, actuals):
        lo = math.floor(p * 10) / 10
        buckets[lo][0] += y
        buckets[lo][1] += 1
    print(f"\n----- {name} 校准表 -----")
    print(f"  {'模型概率':<12} {'样本':<6} {'实际命中':<10} {'偏差':<8}")
    for lo in sorted(buckets):
        hit, tot = buckets[lo]
        if tot == 0:
            continue
        actual = hit / tot
        print(f"  {lo:.2f}-{lo+0.1:.2f}   {tot:<6} {actual*100:5.1f}%    {actual-(lo+0.05):+6.1%}")
    n = len(preds)
    brier = sum((p - y) ** 2 for p, y in zip(preds, actuals)) / n if n else 0
    mae = sum(abs(p - y) for p, y in zip(preds, actuals)) / n if n else 0
    print(f"  样本 {n} 场 | Brier 分数 {brier:.4f} (0=完美, 0.25=无信息) | 平均绝对误差 {mae:.4f}")
    return brier, mae


def main():
    argv = sys.argv[1:]
    lg = "英超"
    if "--league" in argv:
        lg = argv[argv.index("--league") + 1]
    code = backtest.LEAGUE_CODES.get(lg, "E0")
    use_dc = "--dc" in argv

    train_rows = []
    for sn in ["2122", "2223"]:
        train_rows += backtest.parse_season(backtest.fetch(sn, code), sn)
    test_rows = backtest.parse_season(backtest.fetch("2324", code), "2324")
    print(f"{lg}: 训练 {len(train_rows)} 场, 测试 {len(test_rows)} 场")

    model = PoissonModel()
    model.train([(r['h'], r['a'], r['hg'], r['ag']) for r in train_rows],
                method="dc" if use_dc else "poisson")
    print(f"模型: {'Dixon-Coles' if use_dc else '双泊松'} | 主场优势 {model.home_adv:.2f}")

    # 1. 胜平负校准(主胜概率)
    hw_preds, hw_actual = [], []
    # 2. 大小球 2.5 校准(大球概率)
    ou_preds, ou_actual = [], []
    # 3. 亚盘校准(上盘赢盘率)
    ah_preds, ah_actual = [], []

    for r in test_rows:
        try:
            probs, _, _ = model.score_probs(r["h"], r["a"])
        except KeyError:
            continue
        # 胜平负: 主胜概率
        p_hw = sum(p for (x, y), p in probs.items() if x > y)
        hw_preds.append(p_hw)
        hw_actual.append(1 if r["hg"] > r["ag"] else 0)
        # 大小球 2.5
        p_over = win_rate(settle(probs, lambda s: s[0] + s[1], 2.5))
        ou_preds.append(p_over)
        ou_actual.append(1 if r["hg"] + r["ag"] >= 3 else 0)
        # 亚盘(实际让球盘)
        if r["ahh"] is not None:
            line = -r["ahh"]
            p_upper = win_rate(settle(probs, lambda s: s[0] - s[1], line))
            o = backtest.actual_result(r["hg"] - r["ag"], line)
            if abs(o) > 1e-9:  # 去掉走盘
                ah_preds.append(p_upper)
                ah_actual.append(1 if o > 0 else 0)

    calib_table("胜平负(主胜)", hw_preds, hw_actual)
    calib_table("大小球 2.5(大球)", ou_preds, ou_actual)
    calib_table("亚盘(上盘)", ah_preds, ah_actual)

    print("\n=== 结论 ===")
    print("校准表里每桶的'实际命中'越接近'模型概率'区间的中心, 预测越准;")
    print("Brier 分数越接近 0 越准, 0.25 等于瞎猜。偏差为正=模型低估, 为负=模型高估。")


if __name__ == "__main__":
    main()
