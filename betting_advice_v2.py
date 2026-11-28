# -*- coding: utf-8 -*-
"""
增强投注建议 v2: 盘口异动 + 水位变化 + 基本面共振 + 波胆 + 纪律规则。

数据源:
  1. scoreOdds_bf.txt  水位数据(亚盘/大小球的 初盘 vs 即时盘, 含水位) —— 核心, 即时可得
  2. bfdata_ut.js       当前比分快照(队名/盘口/未来赛程)
  3. odds_history.json  更长周期盘口采样(横跳检测, 靠 main.py 调度积累)
  4. 泊松模型           期望进球(基本面)

核心纪律:
  - 大小球退盘(盘口降) → 机构降门槛防大球 → 小球信号
  - 大小球升盘 → 大球信号
  - 亚盘升盘(主让增加) → 机构更看好主队; 降盘 → 看衰
  - 亚盘反复横跳 → 震荡盘, 纪律性放弃
  - 盘口异动 + 基本面(模型期望进球)共振 → 强信号

用法: python betting_advice_v2.py
"""
import json
import os
import time

from titan007_data import fetch_bfdata, fetch_score_odds, filter_leagues
from betting_advice import TEAM_CN2EN, load_model

HISTORY_FILE = "odds_history.json"
TITAN_LEAGUES = ["英超", "西甲", "德甲", "意甲", "法甲", "荷甲", "葡超",
                 "日职联", "日职乙", "韩K联", "韩K2", "澳超", "美职业"]


def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_history(h):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False)


def update_history(hist, matches):
    now = time.strftime("%m-%d %H:%M")
    for m in matches:
        if not m["asian_line"] and not m["ou_line"]:
            continue
        rec = {"t": now, "asian": m["asian_line"], "ou": m["ou_line"]}
        arr = hist.setdefault(m["match_id"], [])
        if arr and arr[-1]["t"] == now:
            arr[-1] = rec
        else:
            arr.append(rec)
        hist[m["match_id"]] = arr[-30:]
    return hist


def fnum(s):
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def analyze_odds(so):
    """分析初盘 vs 即时盘的盘口异动 + 水位变化。返回 [(方向, 描述)]"""
    signals = []
    # 大小球
    ou_o_line = fnum(so["ou_open"][1])
    ou_l_line = fnum(so["ou_live"][1])
    ou_o_water = fnum(so["ou_open"][0])
    ou_l_water = fnum(so["ou_live"][0])
    if ou_o_line and ou_l_line:
        if ou_l_line < ou_o_line:
            signals.append(("小球", f"大小球退盘 {ou_o_line}→{ou_l_line}(机构降门槛防大球)"))
        elif ou_l_line > ou_o_line:
            signals.append(("大球", f"大小球升盘 {ou_o_line}→{ou_l_line}(机构放行进球)"))
    if ou_o_water and ou_l_water:
        if ou_l_water > ou_o_water + 0.08:
            signals.append(("小球", f"大球水位升 {ou_o_water}→{ou_l_water}(大球赔付抬高, 转冷)"))
        elif ou_l_water < ou_o_water - 0.08:
            signals.append(("大球", f"大球水位降 {ou_o_water}→{ou_l_water}(大球赔付压低, 转热)"))
    # 亚盘
    ah_o_line = fnum(so["ah_open"][1])
    ah_l_line = fnum(so["ah_live"][1])
    ah_o_home = fnum(so["ah_open"][0])
    ah_l_home = fnum(so["ah_live"][0])
    if ah_o_line is not None and ah_l_line is not None:
        if ah_l_line > ah_o_line:
            signals.append(("主队", f"亚盘升盘 {ah_o_line}→{ah_l_line}(机构更看好主队)"))
        elif ah_l_line < ah_o_line:
            signals.append(("客队", f"亚盘降盘 {ah_o_line}→{ah_l_line}(机构看衰主队)"))
    if ah_o_home and ah_l_home:
        if ah_l_home > ah_o_home + 0.08:
            signals.append(("客队", f"主队水位升 {ah_o_home}→{ah_l_home}(主队赔付抬高, 转冷)"))
        elif ah_l_home < ah_o_home - 0.08:
            signals.append(("主队", f"主队水位降 {ah_o_home}→{ah_l_home}(主队赔付压低, 转热)"))
    return signals


def detect_jump(recs):
    """odds_history 多时间点亚盘横跳检测"""
    asians = []
    for r in recs:
        try:
            if r["asian"]:
                asians.append(float(r["asian"]))
        except ValueError:
            pass
    if len(asians) >= 3:
        uniq = len(set(asians))
        flips = sum(1 for i in range(2, len(asians))
                    if (asians[i] - asians[i - 1]) * (asians[i - 1] - asians[i - 2]) < 0)
        return uniq >= 3 and flips >= 2
    return False


def ou_resonance(signals, lam, ou_line):
    """盘口信号 + 基本面共振 -> 方向"""
    score = 0
    for direction, _ in signals:
        if direction == "小球":
            score += 1
        elif direction == "大球":
            score -= 1
    lam = fnum(lam)
    ou_line = fnum(ou_line)
    if lam is not None and ou_line:
        diff = lam - ou_line
        if diff <= -0.4:
            score += 1
        elif diff >= 0.4:
            score -= 1
    if score >= 2:
        return "小球"
    if score <= -2:
        return "大球"
    if score == 1:
        return "偏小"
    if score == -1:
        return "偏大"
    return None


def top_scores(probs, n=3):
    return sorted(probs.items(), key=lambda kv: -kv[1])[:n]


def main():
    # 1. 水位数据(核心: 初盘 vs 即时盘, 全球)
    odds = fetch_score_odds()
    odds_by_mid = {o["mid"]: o for o in odds}
    print(f"水位数据(scoreOdds_bf.txt): {len(odds)} 场(全球, 含初盘/即时盘)\n")

    # 2. 比分快照(全球)
    bf = fetch_bfdata()
    future = [m for m in bf if m["status"] == "0"]  # 全球未来赛程
    hist = update_history(load_history(), future)
    save_history(hist)
    print(f"全球未来赛程: {len(future)} 场(含水位对比 {len([m for m in future if m['match_id'] in odds_by_mid])} 场)\n")

    # 3. 模型(仅七大联赛, 队名映射到英文才有)
    model = None
    try:
        print("训练泊松模型(英超, 供能映射队名的场次算基本面)...")
        model = load_model("E0", "dc")
    except Exception as e:
        print(f"  模型训练失败: {e}")

    print("=" * 74)
    print("全球投注建议 (初盘vs即时盘异动 + 水位 + 基本面共振)")
    print("=" * 74)

    strong, weak, avoids = [], [], []
    for m in future:
        so = odds_by_mid.get(m["match_id"])
        # 横跳检测(长周期)
        recs = hist.get(m["match_id"], [])
        if detect_jump(recs):
            avoids.append((m, f"亚盘反复横跳({len(recs)}次采样), 震荡盘, 放弃"))
            continue
        if not so:
            continue
        signals = analyze_odds(so)
        dirs = [d for d, _ in signals]
        # 矛盾信号: 盘口与水位方向打架 -> 避坑(观望)
        if ("小球" in dirs and "大球" in dirs) or ("主队" in dirs and "客队" in dirs):
            avoids.append((m, "盘口与水位方向矛盾(退盘却转热/升盘却转冷), 观望"))
            continue
        # 基本面: 队名能映射才算模型, 否则用排名差
        lam = None
        probs = None
        h = TEAM_CN2EN.get(m["home"])
        a = TEAM_CN2EN.get(m["away"])
        if model and h and a:
            try:
                probs, lh, la = model.score_probs(h, a)
                lam = lh + la
            except KeyError:
                pass
        direction = ou_resonance(signals, lam, m["ou_line"])
        entry = {"m": m, "so": so, "signals": signals, "direction": direction,
                 "lam": lam, "probs": probs}
        if signals:
            (strong if direction in ("小球", "大球") else weak).append(entry)

    # 输出(按联赛分组)
    def _by_league(entries, limit_per_league=3):
        from collections import defaultdict, OrderedDict
        grouped = defaultdict(list)
        for e in entries:
            grouped[e["m"]["league"]].append(e)
        out = []
        for lg in sorted(grouped, key=lambda x: -len(grouped[x])):
            for e in grouped[lg][:limit_per_league]:
                out.append((lg, e))
        return out

    print("\n■ 强信号(盘口异动+基本面双线共振):")
    if not strong:
        print("  (暂无 —— 初盘与即时盘方向一致, 或无明显异动)")
    for lg, e in _by_league(strong):
        m, so = e["m"], e["so"]
        print(f"  ★ [{lg}] {m['home']} vs {m['away']}")
        print(f"    盘口: 大小球 {so['ou_open'][1]}→{so['ou_live'][1]} | 亚盘 {so['ah_open'][1]}→{so['ah_live'][1]}")
        for d, desc in e["signals"]:
            print(f"     - {desc}")
        if e["lam"]:
            print(f"     - 模型期望进球 {e['lam']:.2f} vs 盘口 {m['ou_line']}")
        if e["probs"]:
            top = top_scores(e["probs"])
            bd = " / ".join(f"{h}:{a}" for (h, a), p in top)
            print(f"     - 波胆参考: {bd}(高赔防身,娱乐)")
        print(f"    => 方向: {e['direction']}")

    print("\n■ 单一异动参考:")
    if not weak:
        print("  (无)")
    for lg, e in _by_league(weak, limit_per_league=2):
        m = e["m"]
        print(f"  · [{lg}] {m['home']} vs {m['away']} | " + " | ".join(d for d, _ in e["signals"]))

    print(f"\n■ 避坑(纪律性放弃, 共 {len(avoids)} 场):")
    if not avoids:
        print("  (无)")
    for m, why in avoids[:20]:
        print(f"  ✗ [{m['league']}] {m['home']} vs {m['away']} — {why}")
    if len(avoids) > 20:
        print(f"  ... 另有 {len(avoids)-20} 场矛盾/震荡, 详见完整运行")

    print("\n说明: 水位数据来自球探公开接口 scoreOdds_bf.txt, 全球比赛, 初盘vs即时盘即时可得;")
    print("      横跳检测依赖 main.py 调度积累的 odds_history.json;")
    print("      基本面(模型λ/波胆)仅七大联赛能映射队名的场次, 其余只看盘口异动+水位。")


if __name__ == "__main__":
    main()
