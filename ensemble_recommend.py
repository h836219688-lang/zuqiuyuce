# -*- coding: utf-8 -*-
"""
集成打分推荐: 多信号加权融合 + 可解释打分 + 分级推荐。

信号源与权重(按可靠性, 基于之前回测结论):
  1. 庄家盘口异动(退盘/升盘/水位)  权重 0.50 —— 最硬(庄家真金白银定价)
  2. 模型胜平负                   权重 0.30 —— 唯一有微弱优势的维度(Brier 0.21)
  3. 模型期望进球 λ vs 盘口        权重 0.20 —— 校准差(Brier≈0.25), 低权重
  4. 矛盾/横跳信号                负分(避坑)

打分 0-100, 分级: >=60 强推 / 40-60 关注 / 20-40 观望 / <20 避坑

可选 AI 打分: 配置 LLM_API_KEY + LLM_BASE_URL 环境变量后,
  对入选场次调用 LLM 综合信号给自然语言建议(解读层, 不改变分数)。

用法: python ensemble_recommend.py
"""
import json
import os
import urllib.request

from titan007_data import fetch_bfdata, fetch_score_odds, filter_leagues
from betting_advice import TEAM_CN2EN, load_model
from betting_advice_v2 import (analyze_odds, detect_jump, update_history,
                               load_history, save_history, fnum)

TITAN_LEAGUES = ["英超", "西甲", "德甲", "意甲", "法甲", "荷甲", "葡超",
                 "日职联", "日职乙", "韩K联", "韩K2", "澳超", "美职业"]


def load_env(path=".env"):
    """从 .env 读环境变量(不覆盖已存在的), 免依赖"""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            os.environ.setdefault(k, v)


def score_match(e):
    """综合打分。e 含 m(比赛), signals(盘口/水位), probs, lam, conflict/jump"""
    score = 0.0
    reasons = []
    # 1. 盘口异动信号(权重 0.5, 每个异动 12.5 分, 上限 50)
    for d, desc in e["signals"]:
        if d in ("小球", "大球", "主队", "客队"):
            score += 12.5
            reasons.append(("盘口", desc))
    # 2. 模型胜平负(权重 0.3, 上限 30 分)
    if e.get("probs"):
        p_hw = sum(p for (x, y), p in e["probs"].items() if x > y)
        p_dr = sum(p for (x, y), p in e["probs"].items() if x == y)
        p_aw = sum(p for (x, y), p in e["probs"].items() if x < y)
        max_p = max(p_hw, p_dr, p_aw)
        conf = (max_p - 0.33) / 0.67  # 归一化 0-1
        score += max(0.0, conf) * 30
        if max_p >= 0.48:
            side = "主胜" if p_hw == max_p else ("客胜" if p_aw == max_p else "平局")
            reasons.append(("模型", f"胜平负倾向{side} {max_p*100:.0f}%"))
    # 3. 模型 λ vs 盘口(权重 0.2, 上限 20 分)
    if e.get("lam") and e["m"].get("ou_line"):
        ou = fnum(e["m"]["ou_line"])
        lam = fnum(e["lam"])
        if ou and lam and abs(lam - ou) >= 0.4:
            score += 20
            reasons.append(("基本面", f"模型λ {lam:.2f} vs 盘口 {ou}(偏离 {lam-ou:+.2f})"))
    # 4. 矛盾/横跳(负分避坑)
    if e.get("conflict"):
        score -= 60
        reasons.append(("避坑", "盘口与水位方向矛盾"))
    if e.get("jump"):
        score -= 60
        reasons.append(("避坑", "亚盘反复横跳(震荡盘)"))
    return score, reasons


def grade(score):
    if score >= 60:
        return "强推"
    if score >= 40:
        return "关注"
    if score >= 20:
        return "观望"
    return "避坑"


def ai_comment(e, score, grade_):
    """可选 AI 解读: 配置 LLM_API_KEY 后, 让 LLM 综合信号给自然语言建议。
    默认走 DeepSeek(兼容 OpenAI 格式), 可用 LLM_BASE_URL/LLM_MODEL 覆盖。"""
    key = os.environ.get("LLM_API_KEY")
    if not key:
        return None
    base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
    model_name = os.environ.get("LLM_MODEL", "deepseek-chat")
    m = e["m"]
    signals = "; ".join(d for d, _ in e["signals"])
    prompt = (f"你是足球盘口分析助手。比赛:{m['home']} vs {m['away']}({m['league']}), "
              f"盘口异动信号:{signals or '无'}, 综合得分{score:.0f}({grade_})。"
              f"用2句话给出谨慎的下注建议(不保证赢, 大小球/亚盘以庄家盘口为准)。")
    try:
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps({"model": model_name, "messages": [
                {"role": "user", "content": prompt}],
                "max_tokens": 150}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode())
        return d["choices"][0]["message"]["content"].strip()
    except Exception as ex:
        return f"(AI 打分失败: {ex})"


def main():
    load_env()  # 读 .env 里的 LLM_API_KEY 等
    # 1. 水位 + 比分快照
    odds = fetch_score_odds()
    odds_by_mid = {o["mid"]: o for o in odds}
    bf = fetch_bfdata()
    future = [m for m in bf if m["status"] == "0"]
    hist = update_history(load_history(), future)
    save_history(hist)
    print(f"水位数据 {len(odds)} 场 | 未来赛程 {len(future)} 场\n")

    # 2. 模型(仅能映射队名的场次)
    model = None
    try:
        print("训练泊松模型(英超)...")
        model = load_model("E0", "dc")
    except Exception as e:
        print(f"  模型训练失败: {e}")

    # 3. 逐场打分
    entries = []
    for m in future:
        so = odds_by_mid.get(m["match_id"])
        recs = hist.get(m["match_id"], [])
        jump = detect_jump(recs)
        if not so and not jump:
            continue
        signals = analyze_odds(so) if so else []
        dirs = [d for d, _ in signals]
        conflict = ("小球" in dirs and "大球" in dirs) or ("主队" in dirs and "客队" in dirs)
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
        e = {"m": m, "signals": signals, "probs": probs, "lam": lam,
             "conflict": conflict, "jump": jump}
        score, reasons = score_match(e)
        if score > 0 or conflict or jump:  # 有信号/有避坑才收录
            entries.append((score, reasons, e))

    # 4. 排序 + 分级输出
    entries.sort(key=lambda x: -x[0])
    print("=" * 74)
    print("集成打分推荐 (盘口0.5 + 模型胜平负0.3 + 基本面0.2 | 矛盾/横跳避坑)")
    print("=" * 74)
    ai_key = os.environ.get("LLM_API_KEY")
    shown = 0
    for score, reasons, e in entries:
        g = grade(score)
        m = e["m"]
        flag = {"强推": "★", "关注": "●", "观望": "○", "避坑": "✗"}[g]
        print(f"\n{flag} [{g}] [{m['league']}] {m['home']} vs {m['away']} — 得分 {score:.0f}/100")
        for src, desc in reasons:
            print(f"   [{src}] {desc}")
        if ai_key and g in ("强推", "关注"):
            c = ai_comment(e, score, g)
            if c:
                print(f"   [AI] {c}")
        shown += 1
        if shown >= 15:
            break
    print(f"\n共 {len(entries)} 场有信号/避坑, 展示前 15 场")

    if not ai_key:
        print("\n提示: 配置环境变量 LLM_API_KEY(和可选 LLM_BASE_URL/LLM_MODEL) 后,")
        print("      对'强推/关注'场次会自动附加 AI 自然语言解读。")


if __name__ == "__main__":
    main()
