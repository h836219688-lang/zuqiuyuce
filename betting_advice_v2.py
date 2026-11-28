# -*- coding: utf-8 -*-
"""
增强投注建议 v2: 盘口异动检测 + 基本面共振 + 波胆 + 纪律规则。

核心逻辑(实战纪律):
  1. 盘口异动(需多次运行积累 odds_history.json):
     - 亚盘反复横跳(来回变盘) → 震荡盘, 纪律性放弃
     - 大小球退盘(2.75→2.5) → 机构降低门槛平衡资金 → 小球信号
     - 大小球升盘 → 机构放行进球 → 大球信号
  2. 基本面共振: 泊松模型期望进球 vs 大小球盘口
     - 模型 λ 低 + 盘口退盘 → 强小球信号(双线交汇)
     - 模型 λ 高 + 盘口升盘 → 强大球信号
  3. 波胆: 泊松比分概率 top3(高赔防身, 娱乐性质)
  4. 避坑纪律: 震荡盘放弃; 模型与盘口方向打架的场次观望

诚实边界:
  - 球探接口只有盘口(让球数/进球数)没有水位, 水位变化无法跟踪
  - 异动检测需要历史积累: 首次运行只有快照, 跑 2 次以上才生效
  - 模型期望进球对大小球校准一般(Brier≈0.25), 共振信号只是辅助

用法: python betting_advice_v2.py
"""
import json
import math
import os
import time

import fetch_data
from football_predictor import PoissonModel
from titan007_data import fetch_bfdata, filter_leagues
from betting_advice import TEAM_CN2EN, LEAGUE_CN, load_model

HISTORY_FILE = "odds_history.json"

TITAN_LEAGUES = ["英超", "西甲", "德甲", "意甲", "法甲", "荷甲", "葡超",
                 "日职联", "日职乙", "韩K联", "韩K2", "澳超", "美职业"]


# ---------- 盘口历史 ----------

def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_history(h):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False)


def update_history(hist, matches):
    """把当前盘口追加到历史(每场最多 30 条)"""
    now = time.strftime("%m-%d %H:%M")
    for m in matches:
        if not m["asian_line"] and not m["ou_line"]:
            continue
        rec = {"t": now, "asian": m["asian_line"], "ou": m["ou_line"]}
        arr = hist.setdefault(m["match_id"], [])
        # 同一时刻去重
        if arr and arr[-1]["t"] == now:
            arr[-1] = rec
        else:
            arr.append(rec)
        hist[m["match_id"]] = arr[-30:]
    return hist


# ---------- 异动检测 ----------

def detect_movement(recs):
    """盘口异动检测。返回 dict: n/ou_move/asian_jump/asian_trend"""
    res = {"n": len(recs), "ou_move": None, "asian_jump": False,
           "asian_move": None}
    asians = []
    ous = []
    for r in recs:
        try:
            if r["asian"]:
                asians.append(float(r["asian"]))
            if r["ou"]:
                ous.append(float(r["ou"]))
        except ValueError:
            pass
    # 亚盘横跳: 至少 3 个不同值且方向反转 >= 2 次
    if len(asians) >= 3:
        uniq = len(set(asians))
        flips = sum(1 for i in range(2, len(asians))
                    if (asians[i] - asians[i - 1]) * (asians[i - 1] - asians[i - 2]) < 0)
        if uniq >= 3 and flips >= 2:
            res["asian_jump"] = True
        elif asians[0] != asians[-1]:
            res["asian_move"] = (asians[0], asians[-1])
    elif len(asians) == 2 and asians[0] != asians[-1]:
        res["asian_move"] = (asians[0], asians[-1])
    # 大小球变化
    if len(ous) >= 2 and ous[0] != ous[-1]:
        res["ou_move"] = (ous[0], ous[-1])
    return res


def ou_signal(lambda_total, ou_now, move):
    """大小球信号: 返回 (方向, 依据列表)。方向: '小'/'大'/None"""
    reasons = []
    score = 0.0
    if move.get("ou_move"):
        init, now = move["ou_move"]
        if now < init:
            reasons.append(f"大小球退盘 {init}→{now}(机构降门槛防进球)")
            score += 1
        elif now > init:
            reasons.append(f"大小球升盘 {init}→{now}(机构放行进球)")
            score -= 1
    if lambda_total and ou_now:
        diff = lambda_total - ou_now
        if diff <= -0.4:
            reasons.append(f"模型期望进球 {lambda_total:.2f} 低于盘口 {ou_now}(基本面偏小)")
            score += 1
        elif diff >= 0.4:
            reasons.append(f"模型期望进球 {lambda_total:.2f} 高于盘口 {ou_now}(基本面偏大)")
            score -= 1
    if score >= 2:
        return "小", reasons
    if score <= -2:
        return "大", reasons
    if reasons:
        return "偏" + ("小" if score > 0 else "大"), reasons
    return None, reasons


def top_scores(probs, n=3):
    return sorted(probs.items(), key=lambda kv: -kv[1])[:n]


# ---------- 主流程 ----------

def main():
    # 1. 抓球探 + 更新盘口历史
    bf = fetch_bfdata()
    future = [m for m in bf if m["status"] == "0"]
    focus = filter_leagues(future, TITAN_LEAGUES)
    hist = update_history(load_history(), future)
    save_history(hist)
    print(f"球探未来赛程: 关注联赛 {len(focus)} 场 | 盘口历史已更新(累计 {len(hist)} 场)\n")

    # 2. 训练模型(仅对能映射队名的联赛算基本面)
    model = None
    try:
        print("训练泊松模型(英超)...")
        model = load_model("E0", "dc")
    except Exception as e:
        print(f"  模型训练失败: {e}(仅盘口异动分析)")

    print("=" * 72)
    print("增强投注建议 (盘口异动 + 基本面共振 | 需多次运行积累异动数据)")
    print("=" * 72)
    picks, avoids = [], []
    for m in focus:
        recs = hist.get(m["match_id"], [])
        move = detect_movement(recs)
        # 纪律: 震荡盘放弃
        if move["asian_jump"]:
            avoids.append((m, f"亚盘反复横跳({len(recs)}次采样), 震荡盘, 放弃"))
            continue
        # 基本面: 队名能映射才算模型
        lam = None
        h = TEAM_CN2EN.get(m["home"])
        a = TEAM_CN2EN.get(m["away"])
        probs = None
        if model and h and a:
            try:
                probs, lh, la = model.score_probs(h, a)
                lam = lh + la
            except KeyError:
                pass
        try:
            ou_now = float(m["ou_line"]) if m["ou_line"] else None
        except ValueError:
            ou_now = None
        direction, reasons = ou_signal(lam, ou_now, move)
        entry = {"m": m, "move": move, "direction": direction,
                 "reasons": reasons, "lam": lam, "probs": probs,
                 "samples": move["n"]}
        if direction in ("小", "大") and len(reasons) >= 2:
            picks.append(entry)
        elif reasons:
            picks.append(entry)  # 单一信号也给参考
    # 输出
    print("\n■ 重点信号(双线共振):")
    strong = [e for e in picks if e["direction"] in ("小", "大") and len(e["reasons"]) >= 2]
    if not strong:
        print("  (暂无强共振场次 —— 盘口历史需积累, 或当前无显著异动)")
    for e in strong:
        m = e["m"]
        print(f"  ★ {m['league']} {m['home']} vs {m['away']} | 当前盘口 亚盘{m['asian_line']} 大小{m['ou_line']}")
        for r in e["reasons"]:
            print(f"     - {r}")
        if e["probs"]:
            p_hw = sum(p for (x, y), p in e["probs"].items() if x > y)
            p_aw = sum(p for (x, y), p in e["probs"].items() if x < y)
            top = top_scores(e["probs"])
            b胆 = " / ".join(f"{h}:{a}" for (h, a), p in top)
            print(f"     - 模型胜平负 主{p_hw*100:.0f}%/客{p_aw*100:.0f}% | 波胆参考: {b胆}(高赔防身,娱乐)")

    print("\n■ 单一信号参考:")
    weak = [e for e in picks if e not in strong]
    if not weak:
        print("  (无)")
    for e in weak[:10]:
        m = e["m"]
        mv = e["move"]
        mv_str = ""
        if mv.get("ou_move"):
            mv_str = f" 大小球{mv['ou_move'][0]}→{mv['ou_move'][1]}"
        if mv.get("asian_move"):
            mv_str += f" 亚盘{mv['asian_move'][0]}→{mv['asian_move'][1]}"
        print(f"  · {m['league']} {m['home']} vs {m['away']} | 大小{m['ou_line']} 亚盘{m['asian_line']}"
              f"{mv_str} | {'; '.join(e['reasons'])}")

    print("\n■ 避坑(纪律性放弃):")
    if not avoids:
        print("  (无震荡盘)")
    for m, why in avoids:
        print(f"  ✗ {m['league']} {m['home']} vs {m['away']} — {why}")

    print("\n说明: 盘口异动靠多次运行积累(odds_history.json), 采样次数越多判断越可靠;")
    print("      球探接口无水位数据, 水位变化不在监测范围。")


if __name__ == "__main__":
    main()
