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
import time
import urllib.request
import urllib.parse
from datetime import datetime, timedelta

from titan007_data import fetch_bfdata, fetch_score_odds
from betting_advice_v2 import analyze_odds
from ensemble_recommend import load_env
from betting_advice import TEAM_CN2EN, load_model
from odds_api import fetch_parsed
from value_bet import NAME_MAP


class _Tee:
    """把 print 同时写到控制台和日志文件(供定时任务排查)"""

    def __init__(self, *files):
        self.files = files

    def write(self, s):
        for f in self.files:
            try:
                f.write(s)
            except Exception:
                pass

    def flush(self):
        for f in self.files:
            try:
                f.flush()
            except Exception:
                pass

# 球探联赛中文名 -> The Odds API sport key
LEAGUE_TO_SPORT = {
    "英超": "soccer_epl", "英冠": "soccer_england_championship",
    "西甲": "soccer_spain_la_liga", "德甲": "soccer_germany_bundesliga",
    "意甲": "soccer_italy_serie_a", "法甲": "soccer_france_ligue_one",
    "荷甲": "soccer_netherlands_eredivisie", "葡超": "soccer_portugal_primeira_liga",
    "日职联": "soccer_japan_j_league", "韩K联": "soccer_korea_kleague1",
    "澳超": "soccer_australia_aleague", "美职业": "soccer_usa_mls",
    "中超": "soccer_china_superleague", "巴甲": "soccer_brazil_campeonato",
    "阿甲": "soccer_argentina_primera_division", "欧冠": "soccer_uefa_champs_league",
    "土超": "soccer_turkey_super_league", "俄超": "soccer_russia_premier_league",
}

# 联赛 -> 城市坐标(近似, 天气用; 球探无城市字段, 按联赛所在国家主要城市)
LEAGUE_COORDS = {
    # 欧洲
    "英超": (53.48, -2.24), "英冠": (51.51, -0.13), "英甲": (51.51, -0.13),
    "英乙": (51.51, -0.13), "英议联": (51.51, -0.13), "苏超": (55.86, -4.25),
    "西甲": (40.42, -3.70), "西乙": (40.42, -3.70), "西协甲": (40.42, -3.70),
    "西协乙": (40.42, -3.70), "西丁": (40.42, -3.70),
    "德甲": (48.14, 11.58), "德乙": (48.14, 11.58), "德丙": (48.14, 11.58),
    "德地区": (48.14, 11.58), "意甲": (45.46, 9.19), "意乙": (45.46, 9.19),
    "意丙": (45.46, 9.19), "法甲": (48.86, 2.35), "法乙": (48.86, 2.35),
    "法国杯": (48.86, 2.35), "荷甲": (52.37, 4.89), "荷乙": (52.37, 4.89),
    "葡超": (38.72, -9.14), "葡甲": (38.72, -9.14), "比甲": (50.85, 4.35),
    "比乙": (50.85, 4.35), "瑞士超": (46.95, 7.45), "奥甲": (48.21, 16.37),
    "奥乙": (48.21, 16.37), "土超": (41.01, 28.98), "希超": (37.98, 23.73),
    "俄超": (55.76, 37.62), "丹超": (55.68, 12.57), "瑞典超": (59.33, 18.07),
    "挪超": (59.91, 10.75), "芬兰超": (60.17, 24.94), "冰岛超": (64.15, -21.94),
    "波兰超": (52.23, 21.01), "捷克超": (50.08, 14.44), "斯伐超": (48.15, 17.11),
    "罗甲": (44.43, 26.10), "罗乙": (44.43, 26.10), "乌克超": (50.45, 30.52),
    "乌克甲": (50.45, 30.52), "匈甲": (47.50, 19.04), "匈U19": (47.50, 19.04),
    "塞超": (44.82, 20.46), "克甲": (45.81, 15.98), "斯洛甲": (46.06, 14.51),
    "保超": (42.70, 23.32), "白俄超": (53.90, 27.57),
    # 亚洲
    "日职联": (35.68, 139.69), "日职乙": (35.68, 139.69), "日丙": (35.68, 139.69),
    "韩K联": (37.57, 126.98), "韩K2": (37.57, 126.98), "中超": (31.23, 121.47),
    "中甲": (31.23, 121.47), "沙特联": (24.71, 46.68), "阿联酋超": (25.20, 55.27),
    "卡塔尔联": (25.29, 51.53), "伊朗超": (35.72, 51.42), "乌兹超": (41.31, 69.24),
    "泰超": (13.76, 100.50), "印尼超": (-6.21, 106.85), "马来超": (3.14, 101.69),
    "越南联": (21.03, 105.85), "印超": (28.61, 77.21), "澳超": (-33.87, 151.21),
    "约旦超": (31.96, 35.93), "科威特联": (29.37, 47.98),
    # 美洲
    "美职业": (40.71, -74.01), "美冠": (40.71, -74.01), "墨超": (19.43, -99.13),
    "墨乙": (19.43, -99.13), "巴甲": (-23.55, -46.63), "巴乙": (-23.55, -46.63),
    "阿甲": (-34.60, -58.38), "阿乙": (-34.60, -58.38),
    "智利甲": (-33.45, -70.67), "哥伦比亚甲": (4.71, -74.07),
    "秘鲁甲": (-12.05, -77.04), "乌拉圭甲": (-34.90, -56.16),
    "巴拉圭甲": (-25.26, -57.58), "厄瓜多尔甲": (-0.18, -78.47),
    "玻利甲": (-16.50, -68.15), "委内超": (10.48, -66.90),
    "哥斯达甲": (9.93, -84.08), "危地甲春": (14.63, -90.51),
    # 非洲
    "埃及超": (30.04, 31.24), "摩洛哥超": (34.02, -6.84), "突尼甲": (36.81, 10.17),
    "阿尔甲": (36.75, 3.06), "尼日超": (9.06, 7.49), "南非超": (-26.20, 28.05),
    "肯尼亚超": (-1.29, 36.82),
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


def to_odds_team(cn_name):
    """球探中文名 -> The Odds API 英文名(经 football-data 缩写中转)"""
    fd = TEAM_CN2EN.get(cn_name)
    if not fd:
        return None
    return NAME_MAP.get(fd, fd)


_odds_cache = {}  # sport -> (timestamp, data)
_ODDS_TTL = 7200  # 2小时过期, 18联赛x12次/天≈216次/月, 在500次免费额度内


def get_league_odds(league):
    """按联赛拉 The Odds API 赔率(TTL 缓存, 省月配额)"""
    sport = LEAGUE_TO_SPORT.get(league)
    if not sport:
        return []
    now = time.time()
    cached = _odds_cache.get(sport)
    if cached and now - cached[0] < _ODDS_TTL:
        return cached[1]
    try:
        data = fetch_parsed(sport)
    except Exception:
        data = cached[1] if cached else []  # 拉取失败沿用旧缓存
    _odds_cache[sport] = (now, data)
    return data


def find_match_odds(league, home_cn, away_cn):
    """按队名匹配 The Odds API 的赔率"""
    home_en = to_odds_team(home_cn)
    away_en = to_odds_team(away_cn)
    if not home_en or not away_en:
        return None
    for m in get_league_odds(league):
        if m["home"] == home_en and m["away"] == away_en:
            return m
    return None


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


def pre_match_soon(margin=10, window=5):
    """找还有 margin 分钟左右开赛的比赛(开赛前 ±window 分钟)。
    margin=10, window=5 → 距开赛 5~15 分钟, 赛前黄金时刻(首发已公布/盘口走完/赔率稳定)"""
    bf = fetch_bfdata()
    now = datetime.now()
    out = []
    for m in bf:
        if m["status"] != "0":  # 只找未开赛
            continue
        try:
            hh, mm = m["kickoff"].split(":")
            kt = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if kt < now:
                kt += timedelta(days=1)
            delta = (kt - now).total_seconds() / 60.0  # 距开赛分钟
            if margin - window <= delta <= margin + window:
                m["mins_to"] = int(delta)
                out.append(m)
        except (ValueError, AttributeError):
            continue
    return out


def is_qualified(ans, signals):
    """打分是否合格: AI 给明确方向(不含观望/放弃), 且至少有盘口异动"""
    if not ans or not signals:
        return False
    # 观望/放弃/不碰 → 不合格
    for w in ("观望", "不建议", "放弃", "不下注", "不碰", "不参与", "没有价值", "性价比一般"):
        if w in ans:
            return False
    # 明确方向关键词 → 合格
    for w in ("倾向", "大球", "小球", "主胜", "客胜", "不败", "小注", "可参与",
              "有价值", "值得", "轻注", "值得下注"):
        if w in ans:
            return True
    return False


def build_prompt(m, signals, weather, odds=None, model_info=None, referee=None, lineup=None):
    lines = [f"比赛: {m['league']} {m['home']} vs {m['away']}, {m['mins_to']} 分钟后开赛"]
    lines.append(f"排名: 主{m['home_rank']} 客{m['away_rank']}")
    if model_info:
        p_hw, p_dr, p_aw, lam = model_info
        lines.append(f"模型预测: 主胜{p_hw*100:.0f}% 平{p_dr*100:.0f}% 客胜{p_aw*100:.0f}% "
                     f"| 期望进球 {lam:.2f}")
    if odds and odds.get("h2h"):
        lines.append(f"Pinnacle赔率(独赢): {odds['h2h']}")
        if odds.get("spreads"):
            lines.append(f"  让分盘: {odds['spreads']}")
        if odds.get("totals"):
            lines.append(f"  大小球: {odds['totals']}")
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
    lines.append("比赛即将开赛, 请结合盘口走势、赔率和天气, 判断是否有值得下注的方向(大小球/胜负), "
                 "给出明确倾向或直接说观望, 2-3句话, 不保证赢。")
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


def push_to_wecom(results, title="赛前分析"):
    """把分析结果分批推送到企业微信群(每条 <= 4096 字节)"""
    webhook = os.environ.get("WECOM_WEBHOOK", "")
    if not webhook or not results:
        return None
    from wecom_push import send_markdown
    batch = 8  # 每批最多 8 场, 防止超 4096 限制
    resps = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    for i in range(0, len(results), batch):
        chunk = results[i:i + batch]
        lines = [f"### ⚽ {title} {now_str}（{i + 1}-{min(i + batch, len(results))}/{len(results)} 场）\n"]
        for r in chunk:
            lines.append(f"**{r['home']} vs {r['away']}**（{r['league']}，{r['mins_to']}）")
            if r.get("model"):
                lines.append(f"> 模型: {r['model']}")
            if r.get("odds"):
                lines.append(f"> 赔率: {r['odds']}")
            for s in r.get("signals", [])[:2]:  # 最多 2 条盘口信号
                lines.append(f"> 盘口: {s}")
            if r.get("weather"):
                w = r["weather"]
                lines.append(f"> 天气: {w['desc']} {w['temp']}°C 降水{w['rain']}mm")
            if r.get("ai"):
                ai = r["ai"]
                if len(ai) > 110:
                    ai = ai[:110] + "..."
                lines.append(f"> AI: {ai}")
            lines.append("")
        content = "\n".join(lines)
        resps.append(send_markdown(webhook, content))
    return resps


def main():
    load_env()
    # 日志: print 同时写 scheduler.log(定时任务排查用)
    logf = open("scheduler.log", "a", encoding="utf-8")
    sys.stdout = _Tee(sys.stdout, logf)

    upcoming = pre_match_soon(margin=10, window=5)  # 距开赛 5~15 分钟的比赛
    odds = {o["mid"]: o for o in fetch_score_odds()}
    model = get_model()  # 泊松模型(参与打分)
    print(f"距开赛 10 分钟左右(5~15分钟)的比赛: {len(upcoming)} 场")
    print("=" * 74)

    results = []  # 收集分析结果用于推送
    for m in upcoming:
        so = odds.get(m["match_id"])
        signals = analyze_odds(so) if so else []
        coords = LEAGUE_COORDS.get(m["league"])
        weather = fetch_weather(*coords) if coords else None
        pinnacle = find_match_odds(m["league"], m["home"], m["away"])
        has_odds = bool(pinnacle and pinnacle.get("h2h"))
        # 模型预测(能映射队名的七大联赛才有)
        model_info = None
        if model:
            h = TEAM_CN2EN.get(m["home"])
            a = TEAM_CN2EN.get(m["away"])
            if h and a:
                try:
                    probs, lh, la = model.score_probs(h, a)
                    p_hw = sum(p for (x, y), p in probs.items() if x > y)
                    p_dr = sum(p for (x, y), p in probs.items() if x == y)
                    p_aw = sum(p for (x, y), p in probs.items() if x < y)
                    model_info = (p_hw, p_dr, p_aw, lh + la)
                except KeyError:
                    pass
        print(f"\n■ [{m['league']}] {m['home']} vs {m['away']} — {m['mins_to']} 分钟后开赛")
        if model_info:
            print(f"   模型: 主胜{model_info[0]*100:.0f}% 平{model_info[1]*100:.0f}% "
                  f"客胜{model_info[2]*100:.0f}% 期望进球{model_info[3]:.2f}")
        if has_odds:
            print(f"   赔率: 独赢 {pinnacle['h2h']} | 大小 {pinnacle['totals']}")
        for d, desc in signals:
            print(f"   盘口: {desc}")
        if weather and "error" not in weather:
            print(f"   天气: {weather['desc']} {weather['temp']}°C 降水{weather['rain']}mm 风{weather['wind']}m/s")
        prompt = build_prompt(m, signals, weather, pinnacle, model_info)
        ans = ai_score(prompt) if os.environ.get("LLM_API_KEY") else None
        if ans:
            print(f"   [AI] {ans}")
        # 打分合格才收
        if is_qualified(ans, signals):
            results.append({
                "home": m["home"], "away": m["away"], "league": m["league"],
                "mins_to": f"开赛前 {m['mins_to']} 分钟",
                "model": (f"主胜{model_info[0]*100:.0f}%/平{model_info[1]*100:.0f}%/客胜{model_info[2]*100:.0f}% λ{model_info[3]:.2f}"
                          if model_info else None),
                "odds": (f"独赢 {pinnacle['h2h']} | 大小 {pinnacle['totals']}" if has_odds else None),
                "signals": [desc for _, desc in signals],
                "weather": weather if weather and "error" not in weather else None,
                "ai": ans,
            })
        else:
            print("   [过滤] 打分未合格(观望/信号弱), 不推送")

    # 推送到企业微信
    r = push_to_wecom(results, "开赛前10分钟推荐")
    print(f"\n推送结果: {r} | 合格 {len(results)} 场")

    if not os.environ.get("LLM_API_KEY"):
        print("\n提示: 配 LLM_API_KEY(.env) 后自动启用 AI 综合打分。")


_model = None


def get_model():
    """懒加载泊松模型(训练一次缓存, 供每场比赛算胜平负概率+期望进球)"""
    global _model
    if _model is None:
        try:
            _model = load_model("E0", "dc")
            print(f"泊松模型训练完成: {len(_model.attack)} 支球队")
        except Exception as e:
            print(f"模型训练失败(继续用盘口+赔率打分): {e}")
            _model = False
    return _model if _model else None


def daemon_loop(interval=300):
    """常驻模式: 每 interval 秒跑一次开赛前10分钟推荐(供云平台部署, 24小时不间断)"""
    import time
    print(f"[daemon] 常驻模式启动, 每 {interval} 秒运行一次", flush=True)
    while True:
        try:
            main()
        except Exception as e:
            print(f"[daemon] 运行异常(不退出): {e}", flush=True)
        time.sleep(interval)


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        daemon_loop()
    else:
        main()
