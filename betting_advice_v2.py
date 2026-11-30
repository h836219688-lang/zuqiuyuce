# -*- coding: utf-8 -*-
"""
增强投注建议 v2: 盘口异动 + 水位变化 + 基本面共振 + 波胆 + 纪律规则。
已修复:
  1. 支持斜杠盘口解析 (如 "0.5/1" -> 0.75, "-2/2.5" -> -2.25)
  2. 补全亚盘主/客双边水位变化与大小球双边水位变化
  3. 矛盾信号(大球+小球 或 主队+客队同时出现)直接拦截清空返回 []
"""
import json
import os
import time

from titan007_data import fetch_bfdata, fetch_score_odds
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
        if not m.get("asian_line") and not m.get("ou_line"):
            continue
        rec = {"t": now, "asian": m.get("asian_line", ""), "ou": m.get("ou_line", "")}
        arr = hist.setdefault(m["match_id"], [])
        if arr and arr[-1]["t"] == now:
            arr[-1] = rec
        else:
            arr.append(rec)
        hist[m["match_id"]] = arr[-30:]
    return hist


def fnum(s):
    """安全解析数字或斜杠盘口:
    - '0.92' -> 0.92
    - '0.5/1' -> 0.75
    - '-0.5/1' -> -0.75
    - '2.5/3' -> 2.75
    """
    if s is None:
        return None
    txt = str(s).strip()
    if not txt:
        return None
    try:
        return float(txt)
    except ValueError:
        pass
    if "/" in txt:
        parts = [p.strip() for p in txt.split("/") if p.strip()]
        if len(parts) == 2:
            try:
                a = float(parts[0])
                b = float(parts[1])
                if a < 0 and b > 0:
                    b = -b
                return (a + b) / 2.0
            except ValueError:
                return None
    return None


def analyze_odds(so, water_threshold=0.08, overheat_threshold=0.15, return_conflict=False):
    """分析初盘 vs 即时盘的盘口异动 + 水位变化。
    约定: 球探 scoreOdds_bf 亚盘盘口 正数=主让, 负数=主受让 (主让越深数值越大)。
    若同时存在方向矛盾信号(大球+小球 或 主队+客队), 默认直接拦截返回 []。
    过热过滤: 水位降幅超过 overheat_threshold(默认0.15) 视为庄家诱多, 不生成该转热信号
              (实证: 水位降0.08~0.15甜区赢盘率67.6%, 降>0.15过热仅52.5%)。
    """
    if not so:
        return ([], False) if return_conflict else []

    signals = []
    # 1. 大小球盘口与水位
    ou_o_line = fnum(so["ou_open"][1])
    ou_l_line = fnum(so["ou_live"][1])
    ou_o_over = fnum(so["ou_open"][0])
    ou_l_over = fnum(so["ou_live"][0])
    ou_o_under = fnum(so["ou_open"][2])
    ou_l_under = fnum(so["ou_live"][2])

    if ou_o_line is not None and ou_l_line is not None:
        if ou_l_line < ou_o_line - 1e-6:
            signals.append(("小球", f"大小球退盘 {so['ou_open'][1]}→{so['ou_live'][1]}(机构降门槛防大球)"))
        elif ou_l_line > ou_o_line + 1e-6:
            signals.append(("大球", f"大小球升盘 {so['ou_open'][1]}→{so['ou_live'][1]}(机构放行进球)"))

    if ou_o_over is not None and ou_l_over is not None:
        if ou_l_over > ou_o_over + water_threshold:
            signals.append(("小球", f"大球水位升 {ou_o_over:.2f}→{ou_l_over:.2f}(大球赔付抬高, 转冷)"))
        elif ou_l_over < ou_o_over - water_threshold:
            drop = ou_o_over - ou_l_over
            if drop <= overheat_threshold:  # 过热(降幅>0.15)不生成, 庄家诱多
                signals.append(("大球", f"大球水位降 {ou_o_over:.2f}→{ou_l_over:.2f}(大球赔付压低, 转热)"))

    if ou_o_under is not None and ou_l_under is not None:
        if ou_l_under < ou_o_under - water_threshold:
            drop = ou_o_under - ou_l_under
            if drop <= overheat_threshold:
                signals.append(("小球", f"小球水位降 {ou_o_under:.2f}→{ou_l_under:.2f}(小球资金流入)"))

    # 2. 亚盘盘口与水位 (球探约定: 正数=主让, 负数=主受; 数值变大=主让加深=更看好主队)
    ah_o_line = fnum(so["ah_open"][1])
    ah_l_line = fnum(so["ah_live"][1])
    ah_o_home = fnum(so["ah_open"][0])
    ah_l_home = fnum(so["ah_live"][0])
    ah_o_away = fnum(so["ah_open"][2])
    ah_l_away = fnum(so["ah_live"][2])

    if ah_o_line is not None and ah_l_line is not None:
        if ah_l_line > ah_o_line + 1e-6:
            signals.append(("主队", f"亚盘升盘 {so['ah_open'][1]}→{so['ah_live'][1]}(机构更看好主队)"))
        elif ah_l_line < ah_o_line - 1e-6:
            signals.append(("客队", f"亚盘降盘 {so['ah_open'][1]}→{so['ah_live'][1]}(机构看衰主队)"))

    if ah_o_home is not None and ah_l_home is not None:
        if ah_l_home > ah_o_home + water_threshold:
            signals.append(("客队", f"主队水位升 {ah_o_home:.2f}→{ah_l_home:.2f}(主队赔付抬高, 转冷)"))
        elif ah_l_home < ah_o_home - water_threshold:
            drop = ah_o_home - ah_l_home
            if drop <= overheat_threshold:  # 过热(降幅>0.15)不生成, 庄家诱多
                signals.append(("主队", f"主队水位降 {ah_o_home:.2f}→{ah_l_home:.2f}(主队赔付压低, 转热)"))

    if ah_o_away is not None and ah_l_away is not None:
        if ah_l_away < ah_o_away - water_threshold:
            drop = ah_o_away - ah_l_away
            if drop <= overheat_threshold:
                signals.append(("客队", f"客队水位降 {ah_o_away:.2f}→{ah_l_away:.2f}(客队赔付压低, 受热)"))

    # 去重相同描述
    dedup = []
    seen = set()
    for item in signals:
        if item not in seen:
            seen.add(item)
            dedup.append(item)

    dirs = {d for d, _ in dedup}
    conflict = ("小球" in dirs and "大球" in dirs) or ("主队" in dirs and "客队" in dirs)
    if conflict:
        return ([], True) if return_conflict else []
    return (dedup, False) if return_conflict else dedup


def detect_jump(recs):
    """odds_history 多时间点亚盘横跳检测"""
    asians = []
    for r in recs:
        v = fnum(r.get("asian"))
        if v is not None:
            asians.append(v)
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
    if lam is not None and ou_line is not None:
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
    odds = fetch_score_odds()
    odds_by_mid = {o["mid"]: o for o in odds}
    print(f"水位数据(scoreOdds_bf.txt): {len(odds)} 场(全球, 含初盘/即时盘)\n")

    bf = fetch_bfdata()
    future = [m for m in bf if m["status"] == "0"]
    hist = update_history(load_history(), future)
    save_history(hist)
    print(f"全球未来赛程: {len(future)} 场(含水位对比 {len([m for m in future if m['match_id'] in odds_by_mid])} 场)\n")

    model = None
    try:
        print("训练泊松模型(英超, 供能映射队名的场次算基本面)...")
        model = load_model("E0", "dc")
    except Exception as e:
        print(f"  模型训练失败: {e}")

    strong, weak, avoids = [], [], []
    for m in future:
        so = odds_by_mid.get(m["match_id"])
        recs = hist.get(m["match_id"], [])
        if detect_jump(recs):
            avoids.append((m, f"亚盘反复横跳({len(recs)}次采样), 震荡盘, 放弃"))
            continue
        if not so:
            continue
        signals, conflict = analyze_odds(so, return_conflict=True)
        if conflict:
            avoids.append((m, "盘口与水位方向矛盾(退盘却转热/升盘却转冷), 观望"))
            continue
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

    print(f"强信号: {len(strong)} 场 | 单一异动: {len(weak)} 场 | 避坑拦截: {len(avoids)} 场")


if __name__ == "__main__":
    main()
