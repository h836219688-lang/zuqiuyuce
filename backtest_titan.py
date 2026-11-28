# -*- coding: utf-8 -*-
"""
球探历史盘口回测: 用 panlu 历史盘路训练泊松模型, 检验让球盘(亚盘)预测校准度。

数据: panlu_ut.js (近期历史盘路, 含比分+盘口+球队id) + alias3.txt (队名映射)
用法: python backtest_titan.py
"""
import math
from collections import defaultdict

from titan007_data import fetch_panlu, fetch_alias
from football_predictor import PoissonModel, settle, win_rate


def parse_date(s):
    """'26-11-22' -> (2026, 11, 22)"""
    try:
        yy, mm, dd = s.split("-")
        return (2000 + int(yy), int(mm), int(dd))
    except Exception:
        return (0, 0, 0)


def main():
    alias = fetch_alias()
    records = fetch_panlu()
    for r in records:
        r["home_name"] = alias.get(r["home_id"], "")
        r["away_name"] = alias.get(r["away_id"], "")
    # 有效记录: 有队名 + 有比分 + 有盘口
    valid = [r for r in records
             if r["home_name"] and r["away_name"]
             and r["home_score"] != "" and r["away_score"] != ""
             and r["line"]]
    print(f"有效盘路记录: {len(valid)} / {len(records)}")

    # 按日期排序
    valid.sort(key=lambda r: parse_date(r["date"]))

    # 训练/测试划分(前80%训练, 后20%测试)
    n = len(valid)
    split = int(n * 0.8)
    train = valid[:split]
    test = valid[split:]
    print(f"训练 {len(train)} 场, 测试 {len(test)} 场")

    model = PoissonModel()
    model.train([(r["home_name"], r["away_name"],
                  int(r["home_score"]), int(r["away_score"])) for r in train],
                method="dc")
    print(f"泊松模型训练完成: 主场优势 {model.home_adv:.2f}, rho={model.rho:.3f}")

    # 对测试集: 用每场的真实让球盘 line, 模型预测让球方赢盘率, 检验校准
    buckets = defaultdict(lambda: [0.0, 0])  # 预测赢盘率桶 -> [等效命中, 样本数]
    for r in test:
        try:
            line = float(r["line"])
        except ValueError:
            continue
        try:
            probs, _, _ = model.score_probs(r["home_name"], r["away_name"])
        except KeyError:
            continue
        # 让球方: line>0 主让, line<0 主受(客让)。押让球方 = 押"主队赢盘(line)"
        res = settle(probs, lambda s: s[0] - s[1], line)
        p = win_rate(res)  # 模型预测的让球方赢盘率
        # 实际结算: 主队让 line 球是否赢盘
        diff = int(r["home_score"]) - int(r["away_score"])
        # 用 settle 的结算逻辑算实际 outcome
        o = 0.0
        from football_predictor import split_line
        for sub, w in split_line(line):
            m = diff - sub
            o += w * (1.0 if m > 0 else (-1.0 if m < 0 else 0.0))
        actual_win = max(o, 0.0)  # 1全赢 0.5半赢 0其他
        lo = math.floor(p * 10) / 10
        buckets[lo][0] += actual_win
        buckets[lo][1] += 1

    print("\n=== 让球盘(亚盘)预测校准 ===")
    print(f"  {'模型赢盘率':<12} {'样本':<6} {'实际命中':<10} {'偏差':<8}")
    for lo in sorted(buckets):
        hit, tot = buckets[lo]
        if tot == 0:
            continue
        actual = hit / tot
        print(f"  {lo:.2f}-{lo+0.1:.2f}   {tot:<6} {actual*100:5.1f}%    {actual-(lo+0.05):+6.1%}")


if __name__ == "__main__":
    main()
