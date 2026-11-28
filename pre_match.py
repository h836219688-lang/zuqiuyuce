# -*- coding: utf-8 -*-
"""
开赛前增强分析: 找接下来 1 小时开赛的比赛, 收集盘口走势 + 天气, AI 综合打分。

数据源现状(诚实):
  ✅ 盘口走势: 球探 scoreOdds(初盘vs即时盘) + odds_history(长期积累)
  ✅ 天气: open-meteo 免费(联赛坐标近似, 球探无城市字段)
  ⬜ 裁判: 免费源拿不到(TheSportsDB 免费层无), 留接入点
  ⬜ 首发名单: 免费源拿不到(球探 detail_ut 是换人事件), 留接入点

AI 打分: DeepSeek(LLM_API_KEY), 基于能拿到的信息综合给建议, prompt 明确
  首发/裁判缺失时只基于盘口+天气, 不保证赢。

用法:
  python pre_match.py          # 分析接下来 1 小时开赛的比赛
  python pre_match.py --hours 3
"""
import json
import os
import sys
import urllib.request
import urllib.parse
from datetime import datetime, timedelta

from titan007_data import fetch_bfdata, fetch_score_odds
from betting_advice_v2 import analyze_odds
from ensemble_recommend import load_env

# 联赛 -> 城市坐标(近似, 天气用; 球探无城市字段)
LEAGUE_COORDS = {
    "英超": (53.48, -2.24), "英冠": (53.48, -2.24), "西甲": (40.42, -3.70),
    "德甲": (48.14, 11.58), "意甲": (41.90, 12.49), "法甲": (48.86, 2.35),
    "荷甲": (52.37, 4.89), "葡超": (38.72, -9.14), "日职联": (35.68, 139.69),
    "韩K联": (37.57, 126.98), "澳超": (-33.87, 151.21), "美职业": (40.71, -74.01),
}

WEATHER_CODES = {0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾",
                 51: "毛毛雨", 61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪",
                 80: "阵雨", 95: "雷阵雨"}


def fetch_weather(lat, lon):
    """open-meteo 免费天气(无需 key)"""
    url = ("https://api.open-meteo.com/v1/forecast?"
           f"latitude={lat}&longitude={lon}"
           "&current=temperature_2m,precipitation,weather_code,wind_speed_10m")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode())
        cur = d.get("current", {})
        code = cur.get("weather_code", 0)
        return {
            "temp": cur.get("temperature_2m", "?"),
            "rain": cur.get("precipitation", 0),
            "wind": cur.get("wind_speed_10m", "?"),
            "desc": WEATHER_CODES.get(code, f"码{code}"),
        }
    except Exception as e:
        return {"error": str(e)}


def upcoming_matches(hours=1):
    """找未来 hours 小时内开赛的未开赛比赛"""
    bf = fetch_bfdata()
    now = datetime.now()
    out = []
    for m in bf:
        if m["status"] != "0":
            continue
        try:
            hh, mm = m["kickoff"].split(":")
            kt = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if kt < now:
                kt += timedelta(days=1)
            delta = (kt - now).total_seconds()
            if 0 <= delta <= hours * 3600:
                m["kickoff_dt"] = kt
                m["mins_to"] = int(delta // 60)
                out.append(m)
        except (ValueError, AttributeError):
            continue
    return out


def build_prompt(m, signals, weather, referee=None, lineup=None):
    lines = [f"比赛: {m['league']} {m['home']} vs {m['away']}, "
             f"{m['mins_to']} 分钟后开赛"]
    lines.append(f"排名: 主{m['home_rank']} 客{m['away_rank']}")
    if signals:
        lines.append("盘口走势(初盘→即时):")
        for d, desc in signals:
            lines.append(f"  - {desc}")
    else:
        lines.append("盘口走势: 无明显异动")
    if weather and "error" not in weather:
        lines.append(f"天气: {weather['desc']} {weather['temp']}°C "
                     f"降水{weather['rain']}mm 风{weather['wind']}m/s")
    if referee:
        lines.append(f"裁判: {referee}")
    if lineup:
        lines.append(f"首发: {lineup}")
    lines.append("请综合以上信息, 给出谨慎的下注倾向(大小球/胜负方向), 2-3句话, "
                 "不保证赢, 首发/裁判缺失时基于盘口和天气判断。")
    return "\n".join(lines)


def ai_score(prompt):
    key = os.environ.get("LLM_API_KEY")
    if not key:
        return None
    base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
    model = os.environ.get("LLM_MODEL", "deepseek-chat")
    try:
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps({"model": model, "messages": [
                {"role": "system", "content": "你是足球盘口分析助手, 谨慎、客观、不夸大。"},
                {"role": "user", "content": prompt}], "max_tokens": 300}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=40) as r:
            d = json.loads(r.read().decode())
        return d["choices"][0]["message"]["content"].strip()
    except Exception as ex:
        return f"(AI 调用失败: {ex})"


def main():
    load_env()
    hours = 1
    if "--hours" in sys.argv:
        hours = float(sys.argv[sys.argv.index("--hours") + 1])

    upcoming = upcoming_matches(hours)
    odds = {o["mid"]: o for o in fetch_score_odds()}
    print(f"接下来 {hours} 小时开赛的比赛: {len(upcoming)} 场")
    print("=" * 74)

    for m in upcoming:
        so = odds.get(m["match_id"])
        signals = analyze_odds(so) if so else []
        coords = LEAGUE_COORDS.get(m["league"])
        weather = fetch_weather(*coords) if coords else None
        # 裁判/首发: 免费源暂无, 留接入点
        print(f"\n■ [{m['league']}] {m['home']} vs {m['away']} — {m['mins_to']} 分钟后开赛")
        for d, desc in signals:
            print(f"   盘口: {desc}")
        if weather and "error" not in weather:
            print(f"   天气: {weather['desc']} {weather['temp']}°C 降水{weather['rain']}mm 风{weather['wind']}m/s")
        prompt = build_prompt(m, signals, weather)
        if os.environ.get("LLM_API_KEY"):
            ans = ai_score(prompt)
            if ans:
                print(f"   [AI] {ans}")
        else:
            print("   (未配 LLM_API_KEY, 跳过 AI 打分)")

    if not os.environ.get("LLM_API_KEY"):
        print("\n提示: 配 LLM_API_KEY(.env) 后自动启用 AI 综合打分。")


if __name__ == "__main__":
    main()
