# -*- coding: utf-8 -*-
"""
开赛前增强分析 (Tool Calling + 量化风控重构版):
  1. 支持 DeepSeek Tool Calling: 让模型按需调用本地函数查询盘口异动、泊松/EV、Pinnacle赔率与天气
  2. 按联赛懒加载七大联赛 Dixon-Coles 泊松模型, 计算亚盘/大小球理论胜率与期望值(EV)
  3. 拦截矛盾信号与历史震荡横跳盘(detect_jump)
  4. 强制输出固定标签格式 ("结论：... / 理由：..."), 消除关键词否定误判
  5. 增加按 match_id 的已推送去重 (pushed_matches.json) + 推送记录留档 (push_history.csv)
  6. 修复 daemon 模式下日志文件句柄重复包裹的问题
"""
import csv
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta

from titan007_data import fetch_bfdata, fetch_score_odds, FINISHED_STATUS, fetch_over_results
from betting_advice_v2 import analyze_odds, detect_jump, load_history, save_history, update_history, fnum
from ensemble_recommend import load_env
from betting_advice import TEAM_CN2EN, LEAGUE_CN, load_model
from football_predictor import settle, win_rate, ev_of
from odds_api import fetch_parsed, fetch_scores
from value_bet import NAME_MAP

PUSHED_FILE = "pushed_matches.json"
LOG_CSV = "push_history.csv"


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


def init_logging():
    """进程级日志初始化, 避免 daemon 每次循环重复套壳。
    pythonw(无控制台)下 sys.stdout 为 None, 只写日志文件"""
    if getattr(sys.stdout, "_is_tee", False):
        return
    logf = open("scheduler.log", "a", encoding="utf-8", buffering=1)  # 行缓冲, pythonw 下立即落盘
    if sys.stdout is None:
        tee = _Tee(logf)  # pythonw 无控制台, 只落盘
    else:
        tee = _Tee(sys.stdout, logf)  # python.exe 同时写控制台和日志
    tee._is_tee = True
    sys.stdout = tee


LEAGUE_TO_SPORT = {
    # 英格兰
    "英超": "soccer_epl", "英冠": "soccer_efl_champ",
    "英甲": "soccer_england_league1", "英乙": "soccer_england_league2",
    "英联杯": "soccer_england_efl_cup", "足总杯": "soccer_fa_cup",
    # 欧洲五大 + 次级
    "西甲": "soccer_spain_la_liga", "西乙": "soccer_spain_segunda_division",
    "德甲": "soccer_germany_bundesliga", "德乙": "soccer_germany_bundesliga2",
    "德丙": "soccer_germany_liga3", "德国杯": "soccer_germany_dfb_pokal",
    "意甲": "soccer_italy_serie_a", "意乙": "soccer_italy_serie_b",
    "意杯": "soccer_italy_coppa_italia",
    "法甲": "soccer_france_ligue_one", "法乙": "soccer_france_ligue_two",
    "法国杯": "soccer_france_coupe_de_france",
    # 欧洲其他
    "荷甲": "soccer_netherlands_eredivisie", "葡超": "soccer_portugal_primeira_liga",
    "比甲": "soccer_belgium_first_div", "苏超": "soccer_spl",
    "土超": "soccer_turkey_super_league", "俄超": "soccer_russia_premier_league",
    "丹超": "soccer_denmark_superliga", "瑞典超": "soccer_sweden_allsvenskan",
    "挪超": "soccer_norway_eliteserien", "波兰超": "soccer_poland_ekstraklasa",
    "瑞士超": "soccer_switzerland_superleague", "奥甲": "soccer_austria_bundesliga",
    "希超": "soccer_greece_super_league",
    # 亚洲/美洲
    "日职联": "soccer_japan_j_league", "韩K联": "soccer_korea_kleague1",
    "澳超": "soccer_australia_aleague", "美职业": "soccer_usa_mls",
    "墨超": "soccer_mexico_ligamx", "巴甲": "soccer_brazil_campeonato",
    "阿甲": "soccer_argentina_primera_division", "智利甲": "soccer_chile_campeonato",
    "沙特联": "soccer_saudi_arabia_pro_league",
    # 欧战
    "欧冠": "soccer_uefa_champs_league", "欧联": "soccer_uefa_europa_league",
    "欧会杯": "soccer_uefa_europa_conference_league", "欧国联": "soccer_uefa_nations_league",
}

LEAGUE_COORDS = {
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
    "日职联": (35.68, 139.69), "日职乙": (35.68, 139.69), "日丙": (35.68, 139.69),
    "韩K联": (37.57, 126.98), "韩K2": (37.57, 126.98), "中超": (31.23, 121.47),
    "中甲": (31.23, 121.47), "沙特联": (24.71, 46.68), "阿联酋超": (25.20, 55.27),
    "卡塔尔联": (25.29, 51.53), "伊朗超": (35.72, 51.42), "乌兹超": (41.31, 69.24),
    "泰超": (13.76, 100.50), "印尼超": (-6.21, 106.85), "马来超": (3.14, 101.69),
    "越南联": (21.03, 105.85), "印超": (28.61, 77.21), "澳超": (-33.87, 151.21),
    "约旦超": (31.96, 35.93), "科威特联": (29.37, 47.98),
    "美职业": (40.71, -74.01), "美冠": (40.71, -74.01), "墨超": (19.43, -99.13),
    "墨乙": (19.43, -99.13), "巴甲": (-23.55, -46.63), "巴乙": (-23.55, -46.63),
    "阿甲": (-34.60, -58.38), "阿乙": (-34.60, -58.38),
    "智利甲": (-33.45, -70.67), "哥伦比亚甲": (4.71, -74.07),
    "秘鲁甲": (-12.05, -77.04), "乌拉圭甲": (-34.90, -56.16),
    "巴拉圭甲": (-25.26, -57.58), "厄瓜多尔甲": (-0.18, -78.47),
    "玻利甲": (-16.50, -68.15), "委内超": (10.48, -66.90),
    "哥斯达甲": (9.93, -84.08), "危地甲春": (14.63, -90.51),
    "埃及超": (30.04, 31.24), "摩洛哥超": (34.02, -6.84), "突尼甲": (36.81, 10.17),
    "阿尔甲": (36.75, 3.06), "尼日超": (9.06, 7.49), "南非超": (-26.20, 28.05),
    "肯尼亚超": (-1.29, 36.82),
}

WEATHER_CODES = {0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾",
                 51: "毛毛雨", 61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪",
                 80: "阵雨", 95: "雷阵雨"}


def load_pushed():
    """加载已推送比赛记录, 自动清理超过 36 小时的过期记录"""
    if not os.path.exists(PUSHED_FILE):
        return {}
    try:
        with open(PUSHED_FILE, encoding="utf-8") as f:
            data = json.load(f)
        now = time.time()
        return {k: v for k, v in data.items() if now - v < 36 * 3600}
    except Exception:
        return {}


def save_pushed(pushed):
    with open(PUSHED_FILE, "w", encoding="utf-8") as f:
        json.dump(pushed, f, ensure_ascii=False)


def append_push_csv(rows):
    """追加记录已推送的比赛, 供次日核对赛果与盘口盈亏"""
    if not rows:
        return
    exists = os.path.exists(LOG_CSV)
    with open(LOG_CSV, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if not exists:
            w.writerow(["推送时间", "比赛ID", "联赛", "主队", "客队", "AI结论",
                        "亚盘初→即", "大小初→即", "模型详情", "信号摘要", "AI理由"])
        for r in rows:
            w.writerow([
                datetime.now().strftime("%Y-%m-%d %H:%M"),
                r.get("match_id", ""), r.get("league", ""),
                r.get("home", ""), r.get("away", ""),
                r.get("verdict", ""),
                r.get("ah_move", ""), r.get("ou_move", ""),
                r.get("model", ""), " | ".join(r.get("signals", [])),
                r.get("ai", ""),
            ])


def fetch_weather(lat, lon, tries=3, delay=3):
    """open-meteo 免费天气(无需 key, DNS 抖动自动重试)"""
    url = ("https://api.open-meteo.com/v1/forecast?"
           f"latitude={lat}&longitude={lon}"
           "&current=temperature_2m,precipitation,weather_code,wind_speed_10m")
    for i in range(tries):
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
            if i == tries - 1:
                return {"error": str(e)}
            time.sleep(delay)
    return {"error": "重试耗尽"}


# 球探中文名 -> The Odds API 英文名(直接映射, 逐联赛扩充; 用于赔率/赛果匹配)
ODDS_TEAM_CN2EN = {
    # 英冠
    "布莱克本": "Blackburn Rovers", "查尔顿": "Charlton Athletic",
    "林肯城": "Lincoln City", "卢顿": "Luton Town", "米尔沃尔": "Millwall",
    # 德乙
    "柏林赫塔": "Hertha Berlin", "卡尔斯鲁厄": "Karlsruher SC",
    "荷尔斯泰因": "Holstein Kiel", "凯泽斯劳滕": "1. FC Kaiserslautern",
    "达姆施塔特": "SV Darmstadt 98", "波鸿": "VfL Bochum",
}


def to_odds_team(cn_name):
    """球探中文名 -> The Odds API 英文名(优先直接映射, 否则经 football-data 中转)"""
    if cn_name in ODDS_TEAM_CN2EN:
        return ODDS_TEAM_CN2EN[cn_name]
    fd = TEAM_CN2EN.get(cn_name)
    if not fd:
        return None
    return NAME_MAP.get(fd, fd)


_odds_cache = {}
_ODDS_TTL = 7200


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
        data = cached[1] if cached else []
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


def find_odds_score(league, home_cn, away_cn):
    """用 The Odds API scores 查历史赛果(七大联赛, 队名能映射才有)"""
    sport = LEAGUE_TO_SPORT.get(league)
    if not sport:
        return None
    home_en = to_odds_team(home_cn)
    away_en = to_odds_team(away_cn)
    if not home_en or not away_en:
        return None
    try:
        for sc in fetch_scores(sport, days_from=3):
            if sc["home"] == home_en and sc["away"] == away_en:
                return sc
    except Exception:
        pass
    return None


_models_by_code = {}


def get_model_for_league(league):
    """按联赛懒加载对应七大联赛泊松模型"""
    code = LEAGUE_CN.get(league)
    if not code:
        return None
    if code not in _models_by_code:
        try:
            m = load_model(code, "dc")
            _models_by_code[code] = m
            print(f"泊松模型({league}/{code})训练完成: {len(m.attack)} 支球队")
        except Exception as e:
            print(f"泊松模型({league}/{code})训练失败: {e}")
            _models_by_code[code] = False
    return _models_by_code[code] if _models_by_code[code] else None


def compute_model_metrics(m, so):
    """计算泊松模型胜平负 + 期望进球 + 当前亚盘/大小球理论胜率与期望值(EV)"""
    model = get_model_for_league(m["league"])
    if not model:
        return None
    h = TEAM_CN2EN.get(m["home"])
    a = TEAM_CN2EN.get(m["away"])
    if not h or not a:
        return None
    try:
        probs, lh, la = model.score_probs(h, a)
    except KeyError:
        return None

    p_hw = sum(p for (x, y), p in probs.items() if x > y)
    p_dr = sum(p for (x, y), p in probs.items() if x == y)
    p_aw = sum(p for (x, y), p in probs.items() if x < y)

    info = {
        "p_hw": p_hw, "p_dr": p_dr, "p_aw": p_aw,
        "lh": lh, "la": la, "lam": lh + la,
        "ah_rate": None, "ah_ev": None,
        "ou_over_rate": None, "ou_over_ev": None, "ou_under_ev": None,
    }

    if so:
        ah_line = fnum(so["ah_live"][1])
        ah_home_w = fnum(so["ah_live"][0])
        if ah_line is not None:
            # 球探盘口 正数=主让, settle 期望"主让为正", 直接传 ah_line
            res_ah = settle(probs, lambda s: s[0] - s[1], ah_line)
            info["ah_rate"] = win_rate(res_ah)
            if ah_home_w and ah_home_w > 0:
                info["ah_ev"] = ev_of(res_ah, ah_home_w)

        ou_line = fnum(so["ou_live"][1])
        ou_over_w = fnum(so["ou_live"][0])
        ou_under_w = fnum(so["ou_live"][2])
        if ou_line is not None:
            res_ou = settle(probs, lambda s: s[0] + s[1], ou_line)
            info["ou_over_rate"] = win_rate(res_ou)
            if ou_over_w and ou_over_w > 0:
                info["ou_over_ev"] = ev_of(res_ou, ou_over_w)
            if ou_under_w and ou_under_w > 0:
                res_under = settle(probs, lambda s: -(s[0] + s[1]), -ou_line)
                info["ou_under_ev"] = ev_of(res_under, ou_under_w)

    return info


def pre_match_soon(margin=10, window=5, bf=None):
    """找距开赛 margin ± window 分钟的未开赛比赛"""
    if bf is None:
        bf = fetch_bfdata()
    now = datetime.now()
    out = []
    for m in bf:
        if m["status"] != "0":
            continue
        try:
            hh, mm = m["kickoff"].split(":")
            kt = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if kt < now - timedelta(hours=6):
                kt += timedelta(days=1)
            delta = (kt - now).total_seconds() / 60.0
            if margin - window <= delta <= margin + window:
                m["mins_to"] = int(delta)
                out.append(m)
        except (ValueError, AttributeError):
            continue
    return out


VALID_VERDICTS = ("大球", "小球", "主队亚盘", "客队亚盘", "主胜", "客胜")


def parse_ai_verdict(ans):
    """解析固定格式输出中的 '结论：xxx', 防止否定句误判"""
    if not ans:
        return None
    m = re.search(r"结论[:：]\s*([^\n\r。；;]+)", ans)
    if m:
        raw = m.group(1).strip().strip("[]【】")
        if any(bad in raw for bad in ("观望", "放弃", "不建议", "不碰", "无")):
            return None
        for v in VALID_VERDICTS:
            if v in raw:
                return v
        return None
    for bad in ("观望", "不建议", "放弃", "不下注", "不碰", "不参与", "没有价值", "性价比一般", "谨慎"):
        if bad in ans:
            return None
    for v in VALID_VERDICTS:
        if v in ans:
            return v
    return None


def is_direction_aligned(verdict, signals):
    """确保 AI 结论与盘口异动方向一致, 不逆盘硬推"""
    if not verdict or not signals:
        return False
    dirs = {d for d, _ in signals}
    if verdict == "大球":
        return "大球" in dirs
    if verdict == "小球":
        return "小球" in dirs
    if verdict in ("主队亚盘", "主胜"):
        return "主队" in dirs
    if verdict in ("客队亚盘", "客胜"):
        return "客队" in dirs
    return False


def build_prompt(m, so, signals, weather, odds=None, model_info=None, referee=None, lineup=None):
    lines = [f"比赛: {m['league']} {m['home']} vs {m['away']}, {m['mins_to']} 分钟后开赛"]
    lines.append(f"排名: 主{m['home_rank'] or '-'} 客{m['away_rank'] or '-'}")
    if model_info:
        lines.append(
            f"模型预测: 主胜{model_info['p_hw']*100:.0f}% 平{model_info['p_dr']*100:.0f}% "
            f"客胜{model_info['p_aw']*100:.0f}% | 期望进球 主{model_info['lh']:.2f} : 客{model_info['la']:.2f} (总{model_info['lam']:.2f})"
        )
        if model_info["ah_rate"] is not None:
            ev_s = f", 主上盘EV={model_info['ah_ev']:+.3f}" if model_info["ah_ev"] is not None else ""
            lines.append(f"  模型亚盘上盘等效胜率: {model_info['ah_rate']*100:.1f}%{ev_s}")
        if model_info["ou_over_rate"] is not None:
            ev_o = f", 大球EV={model_info['ou_over_ev']:+.3f}" if model_info["ou_over_ev"] is not None else ""
            ev_u = f", 小球EV={model_info['ou_under_ev']:+.3f}" if model_info["ou_under_ev"] is not None else ""
            lines.append(f"  模型大球等效胜率: {model_info['ou_over_rate']*100:.1f}%{ev_o}{ev_u}")
    else:
        lines.append("模型预测: 非七大联赛无泊松基准(请重点依据盘口走势与市场赔率判断)")

    if so:
        lines.append(
            f"球探盘口(初→即, 正=主让/负=主受): "
            f"亚盘 {so['ah_open'][1]}@{so['ah_open'][0]}/{so['ah_open'][2]} → "
            f"{so['ah_live'][1]}@{so['ah_live'][0]}/{so['ah_live'][2]} | "
            f"大小 {so['ou_open'][1]}@{so['ou_open'][0]}/{so['ou_open'][2]} → "
            f"{so['ou_live'][1]}@{so['ou_live'][0]}/{so['ou_live'][2]}"
        )
    if odds and odds.get("h2h"):
        lines.append(f"Pinnacle赔率(独赢): {odds['h2h']}")
        if odds.get("spreads"):
            lines.append(f"  Pinnacle让分: {odds['spreads']}")
        if odds.get("totals"):
            lines.append(f"  Pinnacle大小: {odds['totals']}")
    if signals:
        lines.append("盘口异动检测:")
        for _, desc in signals:
            lines.append(f"  - {desc}")
    if weather and "error" not in weather:
        lines.append(f"天气: {weather['desc']} {weather['temp']}°C "
                     f"降水{weather['rain']}mm 风{weather['wind']}m/s")
    if referee:
        lines.append(f"裁判: {referee}")
    if lineup:
        lines.append(f"首发: {lineup}")

    lines.append(
        "请综合盘口异动、模型胜率/EV和天气，严禁逆盘口异动方向推荐。严格按以下两行格式输出，不要有多余废话：\n"
        "结论：[大球 / 小球 / 主队亚盘 / 客队亚盘 / 观望]\n"
        "理由：[1-2句话说明盘口与基本面逻辑，不保证赢]"
    )
    return "\n".join(lines)


def ai_score(prompt, tries=3, delay=3):
    key = os.environ.get("LLM_API_KEY")
    if not key:
        return None
    base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
    model = os.environ.get("LLM_MODEL", "deepseek-chat")
    for i in range(tries):
        try:
            req = urllib.request.Request(
                base + "/chat/completions",
                data=json.dumps({
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "你是足球亚盘与大小球量化风控助手，谨慎、客观、严格遵守输出格式。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 220,
                }).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {key}"})
            with urllib.request.urlopen(req, timeout=40) as r:
                d = json.loads(r.read().decode())
            return d["choices"][0]["message"]["content"].strip()
        except Exception as ex:
            if i == tries - 1:
                return f"(AI 调用失败: {ex})"
            time.sleep(delay)
    return None


# ---------- DeepSeek Tool Calling (自主查询工具) ----------

def tool_get_odds_and_signals(match_id, odds_by_mid, hist):
    so = odds_by_mid.get(match_id)
    recs = hist.get(match_id, [])
    jump = detect_jump(recs)
    signals, conflict = analyze_odds(so, return_conflict=True) if so else ([], False)
    return json.dumps({
        "match_id": match_id,
        "has_score_odds": bool(so),
        "ah_open_to_live": (
            f"{so['ah_open'][1]}@{so['ah_open'][0]}/{so['ah_open'][2]} -> "
            f"{so['ah_live'][1]}@{so['ah_live'][0]}/{so['ah_live'][2]}"
        ) if so else None,
        "ou_open_to_live": (
            f"{so['ou_open'][1]}@{so['ou_open'][0]}/{so['ou_open'][2]} -> "
            f"{so['ou_live'][1]}@{so['ou_live'][0]}/{so['ou_live'][2]}"
        ) if so else None,
        "jump_oscillation": jump,
        "conflict": conflict,
        "signals": [{"dir": d, "desc": desc} for d, desc in signals],
    }, ensure_ascii=False)


def tool_get_model_and_pinnacle(match_obj, so):
    model_info = compute_model_metrics(match_obj, so)
    pinnacle = find_match_odds(match_obj["league"], match_obj["home"], match_obj["away"])
    return json.dumps({
        "model": model_info,
        "pinnacle": {
            "bookmaker": pinnacle.get("bookmaker"),
            "h2h": pinnacle.get("h2h"),
            "spreads": pinnacle.get("spreads"),
            "totals": pinnacle.get("totals"),
        } if pinnacle else None,
    }, ensure_ascii=False)


def tool_get_weather(league):
    coords = LEAGUE_COORDS.get(league)
    if not coords:
        return json.dumps({"weather": None, "reason": "该联赛未配置坐标"}, ensure_ascii=False)
    return json.dumps({"weather": fetch_weather(*coords)}, ensure_ascii=False)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_odds_and_signals",
            "description": "查询比赛初盘到即时盘的亚盘/大小球走势、水位变化、异动信号以及是否震荡/矛盾",
            "parameters": {
                "type": "object",
                "properties": {
                    "match_id": {"type": "string", "description": "比赛 ID"}
                },
                "required": ["match_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_model_and_pinnacle",
            "description": "查询七大联赛泊松模型预测（胜平负、期望进球、亚盘与大小球理论胜率及 EV）和 Pinnacle 赔率",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "查询比赛所在联赛代表城市的实时天气（温度、降水、风速）",
            "parameters": {
                "type": "object",
                "properties": {
                    "league": {"type": "string", "description": "联赛中文名"}
                },
                "required": ["league"],
            },
        },
    },
]


def _chat_completion(messages, tools=None, tries=3, delay=3):
    key = os.environ.get("LLM_API_KEY")
    base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model = os.environ.get("LLM_MODEL", "deepseek-chat")
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 350,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    last_err = None
    for i in range(tries):
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last_err = e
            if i < tries - 1:
                time.sleep(delay)
    raise last_err


def ai_score_with_tools(m, odds_by_mid, hist, fallback_prompt=None, max_rounds=4):
    """让 DeepSeek 自主调用工具收集数据并输出综合结论；若工具调用失败则回退到单次打分"""
    if not os.environ.get("LLM_API_KEY"):
        return None

    so = odds_by_mid.get(m["match_id"])
    dispatch = {
        "get_odds_and_signals": lambda args: tool_get_odds_and_signals(
            args.get("match_id") or m["match_id"], odds_by_mid, hist
        ),
        "get_model_and_pinnacle": lambda args: tool_get_model_and_pinnacle(m, so),
        "get_weather": lambda args: tool_get_weather(args.get("league") or m["league"]),
    }

    messages = [
        {
            "role": "system",
            "content": (
                "你是足球亚盘与大小球量化风控助手。你可以调用工具按需收集盘口异动、模型/EV、"
                "Pinnacle赔率和天气数据。收集足够信息后，严禁逆盘口异动方向推荐，严格按两行输出：\n"
                "结论：[大球 / 小球 / 主队亚盘 / 客队亚盘 / 观望]\n"
                "理由：[1-2句话说明盘口与基本面逻辑，不保证赢]"
            ),
        },
        {
            "role": "user",
            "content": (
                f"请评估比赛：{m['league']} {m['home']} vs {m['away']}，"
                f"距开赛 {m.get('mins_to', '?')} 分钟，排名 主{m.get('home_rank') or '-'} 客{m.get('away_rank') or '-'}。"
                f"比赛 ID 为 {m['match_id']}。请先调用相关函数获取数据再做判断。"
            ),
        },
    ]

    try:
        for _ in range(max_rounds):
            data = _chat_completion(messages, tools=TOOLS)
            msg = data["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                content = (msg.get("content") or "").strip()
                if content:
                    return content
                break

            messages.append(msg)
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments") or "{}"
                try:
                    args = json.loads(raw_args)
                except json.JSONDecodeError:
                    args = {}

                handler = dispatch.get(fn_name)
                try:
                    result_str = handler(args) if handler else json.dumps({"error": f"未知工具 {fn_name}"}, ensure_ascii=False)
                except Exception as ex:
                    result_str = json.dumps({"error": str(ex)}, ensure_ascii=False)

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result_str,
                })

        final_data = _chat_completion(messages, tools=None)
        final_content = (final_data["choices"][0]["message"].get("content") or "").strip()
        if final_content:
            return final_content
    except Exception as ex:
        print(f"   [ToolCalling异常, 尝试单次打分回退]: {ex}")

    if fallback_prompt:
        return ai_score(fallback_prompt)
    return None


def verdict_detail(verdict, ou_move, ah_move):
    """把方向转成明确盘口描述: 大球→'大 2.5', 主队亚盘→'主队让0.5/受让0.25'"""
    def live(move):
        try:
            return float(str(move).split("->")[-1])
        except (ValueError, IndexError, AttributeError):
            return None
    if verdict in ("大球", "小球"):
        ou = live(ou_move)
        if ou is None:
            return verdict
        return f"{verdict[0]} {ou:g}"
    if verdict in ("主队亚盘", "客队亚盘"):
        ah = live(ah_move)
        if ah is None:
            return verdict
        # 球探盘口: 正数=主让, 负数=主受 -> 转标准符号(负=让球, 正=受让)
        if ah == 0:
            return "平手"
        if verdict == "主队亚盘":
            sign = "-" if ah >= 0 else "+"   # 主让 -> 主队-X, 主受 -> 主队+X
            return f"主队{sign}{abs(ah):g}"
        sign = "+" if ah >= 0 else "-"       # 主让=客受 -> 客队+X, 主受=客让 -> 客队-X
        return f"客队{sign}{abs(ah):g}"
    return verdict


def push_to_wecom(results, title="赛前分析"):
    """把分析结果分批推送到企业微信群(每条 <= 4096 字节)"""
    webhook = os.environ.get("WECOM_WEBHOOK", "")
    if not webhook or not results:
        return None
    from wecom_push import send_markdown
    batch = 8
    resps = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    for i in range(0, len(results), batch):
        chunk = results[i:i + batch]
        lines = [f"### ⚽ {title} {now_str}（{i + 1}-{min(i + batch, len(results))}/{len(results)} 场）\n"]
        for r in chunk:
            kt = f"，{r['kickoff']} 开赛" if r.get("kickoff") else ""
            v = r.get("verdict", "")
            # 方向醒目 + 明确盘口: 大球/主队橙红, 小球/客队绿色
            v_detail = verdict_detail(v, r.get("ou_move", ""), r.get("ah_move", ""))
            color = {"大球": "warning", "主队亚盘": "warning", "主胜": "warning",
                     "小球": "info", "客队亚盘": "info", "客胜": "info"}.get(v, "comment")
            verdict_show = f'<font color="{color}">**【{v_detail}】**</font>' if v else ""
            lines.append(f"**{r['home']} vs {r['away']}**（{r['league']}{kt}，{r['mins_to']}）→ {verdict_show}")
            if r.get("model"):
                lines.append(f"> 模型: {r['model']}")
            if r.get("odds"):
                lines.append(f"> 赔率: {r['odds']}")
            for s in r.get("signals", [])[:2]:
                lines.append(f"> 盘口: {s}")
            if r.get("weather"):
                w = r["weather"]
                lines.append(f"> 天气: {w['desc']} {w['temp']}°C 降水{w['rain']}mm")
            if r.get("ai"):
                ai = r["ai"].replace("\n", " | ")
                if len(ai) > 130:
                    ai = ai[:130] + "..."
                lines.append(f"> AI: {ai}")
            lines.append("")
        content = "\n".join(lines)
        resps.append(send_markdown(webhook, content))
    return resps


def parse_live_line(move_str):
    """提取盘口值: '初->即' 取即时, 单个值(完场页终盘)直接取"""
    try:
        return float(str(move_str).split("->")[-1])
    except (ValueError, IndexError, AttributeError):
        return None


def judge_verdict(verdict, hg, ag, ou_move, ah_move):
    """复盘判断推送方向红黑。返回 '红'/'黑'/'走'"""
    total = hg + ag
    diff = hg - ag  # 主队视角
    if verdict == "大球":
        ou = parse_live_line(ou_move)
        return "待定" if ou is None else ("红" if total > ou else ("黑" if total < ou else "走"))
    if verdict == "小球":
        ou = parse_live_line(ou_move)
        return "待定" if ou is None else ("红" if total < ou else ("黑" if total > ou else "走"))
    if verdict == "主队亚盘":
        ah = parse_live_line(ah_move)
        # 球探盘口: 正数=主让, 负数=主受; 主队赢盘 = 净胜 > 让球数
        return "待定" if ah is None else ("红" if diff > ah else ("黑" if diff < ah else "走"))
    if verdict == "客队亚盘":
        ah = parse_live_line(ah_move)
        # 客队赢盘 = 主队净胜 < 让球数
        return "待定" if ah is None else ("红" if diff < ah else ("黑" if diff > ah else "走"))
    if verdict == "主胜":
        return "红" if hg > ag else ("走" if hg == ag else "黑")
    if verdict == "客胜":
        return "红" if hg < ag else ("走" if hg == ag else "黑")
    return "待定"


def ai_verify_review(items):
    """让 AI 核实完赛比分是否正确(合理性 + 主客队方向), 返回可疑场次集合。
    比分来自完场页解析, 可能有主客搞反/解析错/异常数据, 由 AI 交叉核实。"""
    if not items or not os.environ.get("LLM_API_KEY"):
        return set()
    lines = [
        "你是足球赛果审核员。以下完赛比分来自比分网站解析, 请核实每场比分是否可信, 重点看:",
        "1) 比分是否明显异常(如悬殊比分、异常进球数、与盘口严重背离)",
        "2) 主客队方向是否可能搞反(结合让球盘口: 让球正=主让、负=主受; 若主队让球却大比分输, 可能主客反了)",
        "",
    ]
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. {it['home']} vs {it['away']} | 比分 {it['score']} | "
                     f"让球{it.get('ah_move') or '-'} 大小{it.get('ou_move') or '-'}")
    lines.append("")
    lines.append("只回复可疑场次, 格式: '第N场 可疑: 原因'; 若全部正常只回复'全部正常'。")
    prompt = "\n".join(lines)
    ans = ai_score(prompt)
    if not ans or "全部正常" in ans:
        return set()
    suspicious = set()
    for m in re.finditer(r"第?\s*(\d+)\s*场", ans):
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(items):
            it = items[idx]
            print(f"  [AI比分存疑] {it['home']} vs {it['away']} {it['score']}")
            suspicious.add((it["home"], it["away"], it["score"]))
    return suspicious


_over_cache = {}  # date_str -> {match_id: 赛果}


def fetch_over_cached(date_str):
    """完场页缓存(单日 1.4MB, 避免重复拉取)"""
    if date_str not in _over_cache:
        _over_cache[date_str] = fetch_over_results(date_str)
    return _over_cache[date_str]


def query_score(match_id, home, away, league):
    """工具: 综合查询比赛最终比分(完场页多日期 + The Odds API), 供 AI 补全待定场次"""
    # 1. 完场页(最近 4 天, match_id 直接匹配)
    for i in range(4):
        ds = (datetime.now() - timedelta(days=i)).strftime("%Y%m%d")
        try:
            over = fetch_over_cached(ds)
            if match_id and match_id in over:
                v = dict(over[match_id])
                v["source"] = f"完场页{ds}"
                return v
        except Exception:
            continue
    # 2. 完场页按队名匹配(兜底)
    for i in range(4):
        ds = (datetime.now() - timedelta(days=i)).strftime("%Y%m%d")
        try:
            for v in fetch_over_cached(ds).values():
                if v["home"] == home and v["away"] == away:
                    r = dict(v)
                    r["source"] = f"完场页{ds}(队名匹配)"
                    return r
        except Exception:
            continue
    # 3. The Odds API scores
    sc = find_odds_score(league, home, away)
    if sc:
        sc["source"] = "TheOddsAPI"
        return sc
    return None


def ai_query_scores(pending_items):
    """对待定场次, 让 AI 用工具查询比分补全。返回 {index: score_dict}"""
    if not pending_items or not os.environ.get("LLM_API_KEY"):
        return {}
    query_tool = {
        "type": "function",
        "function": {
            "name": "query_score",
            "description": "查询一场比赛的最终比分(完场比分)",
            "parameters": {
                "type": "object",
                "properties": {
                    "match_id": {"type": "string", "description": "比赛ID"},
                    "home": {"type": "string", "description": "主队名"},
                    "away": {"type": "string", "description": "客队名"},
                    "league": {"type": "string", "description": "联赛名"},
                },
                "required": ["match_id", "home", "away", "league"],
            },
        },
    }
    items_desc = []
    for i, it in enumerate(pending_items, 1):
        items_desc.append(f"{i}. match_id={it['mid']} {it['home']} vs {it['away']} ({it['league']})")
    messages = [
        {"role": "system", "content": "你是足球赛果查询助手。对每场比赛调用 query_score 工具查最终比分, "
                                     "然后按 '第N场 比分X:Y' 汇总你查到的比分; 查不到的说'第N场 未找到'。"},
        {"role": "user", "content": "请查询以下比赛的最终比分:\n" + "\n".join(items_desc)},
    ]
    found = {}
    try:
        for _ in range(4):
            data = _chat_completion(messages, tools=[query_tool])
            msg = data["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                break
            messages.append(msg)
            for tc in tool_calls:
                fn = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                if fn == "query_score":
                    r = query_score(args.get("match_id", ""), args.get("home", ""),
                                    args.get("away", ""), args.get("league", ""))
                    result_str = json.dumps(r, ensure_ascii=False) if r else json.dumps({"error": "未找到"}, ensure_ascii=False)
                else:
                    result_str = json.dumps({"error": f"未知工具 {fn}"}, ensure_ascii=False)
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result_str})
        # 解析 AI 汇总的比分
        final = _chat_completion(messages, tools=None)
        content = (final["choices"][0]["message"].get("content") or "").strip()
        for m in re.finditer(r"第?\s*(\d+)\s*场\s*[比分为:：]*\s*(\d+)\s*[-:]\s*(\d+)", content):
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(pending_items):
                found[idx] = {"hs": int(m.group(2)), "as": int(m.group(3)),
                              "score": f"{m.group(2)}:{m.group(3)}"}
    except Exception as e:
        print(f"  [AI查询比分异常] {e}")
    return found


def _split_by_bytes(text, limit):
    """按 UTF-8 字节数分片(在换行处断, 不切断单行)。
    企业微信 markdown 单条上限 4096 字节, 中文 1 字 3 字节, 不能用字符数判断。"""
    chunks = []
    cur = ""
    for line in text.split("\n"):
        cand = (cur + "\n" + line) if cur else line
        if len(cand.encode("utf-8")) > limit and cur:
            chunks.append(cur)
            cur = line
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return chunks


def _push_ok(r):
    """判断企业微信推送结果是否全部成功(errcode==0)"""
    if isinstance(r, list):
        return bool(r) and all(isinstance(x, dict) and x.get("errcode") == 0 for x in r)
    return bool(r) and isinstance(r, dict) and r.get("errcode") == 0


def _build_summary(day_start, day_end, detail_rows):
    """生成复盘总结(总战绩 + 分方向战绩 + 一句话点评), 在日报明细后追加推送"""
    from collections import defaultdict
    stat = defaultdict(lambda: {"red": 0, "black": 0, "push": 0, "pending": 0})
    for d in detail_rows:
        v = d.get("verdict") or "其他"
        r = d.get("res")
        if r == "红":
            stat[v]["red"] += 1
        elif r == "黑":
            stat[v]["black"] += 1
        elif r == "走":
            stat[v]["push"] += 1
        else:
            stat[v]["pending"] += 1

    tot_red = sum(s["red"] for s in stat.values())
    tot_black = sum(s["black"] for s in stat.values())
    tot_push = sum(s["push"] for s in stat.values())
    tot_pending = sum(s["pending"] for s in stat.values())
    tot_settled = tot_red + tot_black + tot_push
    rate = f"{tot_red/tot_settled*100:.0f}%" if tot_settled else "-"

    lines = ["### 📈 复盘总结\n"]
    lines.append(f"**{day_start.strftime('%m-%d')} 12:00 ~ {day_end.strftime('%m-%d')} 12:00**")
    lines.append(f"推送 {len(detail_rows)} 场 | 红 {tot_red} 黑 {tot_black} 走 {tot_push} 待定 {tot_pending} | 胜率 {rate}")
    lines.append("")
    lines.append("**分方向表现**")
    dirs = sorted(stat.items(), key=lambda kv: -(kv[1]["red"] + kv[1]["black"] + kv[1]["push"]))
    for v, s in dirs:
        st = s["red"] + s["black"] + s["push"]
        if st == 0:
            continue
        r = f"{s['red']/st*100:.0f}%" if st else "-"
        lines.append(f"- **{v}**: 红 {s['red']} 黑 {s['black']} 走 {s['push']} | 胜率 {r}")

    # 一句话点评: 样本 >=3 的方向里, 胜率最高/最低
    scored = [(v, s["red"]/(s["red"]+s["black"]), s["red"]+s["black"])
              for v, s in stat.items() if s["red"] + s["black"] >= 3]
    if scored:
        best = max(scored, key=lambda x: x[1])
        worst = min(scored, key=lambda x: x[1])
        lines.append("")
        lines.append(f"> 今日最稳: **{best[0]}**({best[1]*100:.0f}%)，偏弱: **{worst[0]}**({worst[1]*100:.0f}%)")
    return "\n".join(lines)


def daily_report():
    """复盘上一个业务日(12:00→次日12:00)的推送记录, 推送日报"""
    if not os.path.exists(LOG_CSV):
        return None
    rows = []
    with open(LOG_CSV, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            rows.append(row)

    now = datetime.now()
    day_end = now.replace(hour=12, minute=0, second=0, microsecond=0)
    day_start = day_end - timedelta(days=1)
    day_rows = []
    for r in rows:
        try:
            t = datetime.strptime(r.get("推送时间", ""), "%Y-%m-%d %H:%M")
            if day_start <= t < day_end:
                day_rows.append(r)
        except (ValueError, TypeError):
            continue
    if not day_rows:
        return None

    bf = fetch_bfdata()
    by_id = {m["match_id"]: m for m in bf}
    # 球探完场页(按日期, match_id 直接匹配, 覆盖全球所有联赛) —— 复盘最高优先级赛果源
    # 注意: 完场页按"比赛当地日期"归档, 北京时间凌晨推送的欧洲/美洲比赛会归到前一天,
    #       所以多查一天(day_start-1), 否则凌晨场次全变"待定"。
    over_db = {}
    for ds in ((day_start - timedelta(days=1)).strftime("%Y%m%d"),
               day_start.strftime("%Y%m%d"), day_end.strftime("%Y%m%d")):
        try:
            over_db.update(fetch_over_cached(ds))
        except Exception as e:
            print(f"  完场页 {ds} 拉取失败: {e}")
    # 本地赛果库(daemon 每轮累积的完场赛果, 球探只保留当天所以靠它)
    res_db = {}
    if os.path.exists(MATCH_RESULTS):
        try:
            res_db = json.load(open(MATCH_RESULTS, encoding="utf-8"))
            if not isinstance(res_db, dict):
                res_db = {}
        except Exception:
            res_db = {}
    items = []  # 已结算场次(供 AI 核实比分)
    detail_rows = []  # 每场 {mid, home, away, verdict, score, res}
    pending_items = []  # 待定场次(供 AI 补查比分)
    cases = []
    for r in day_rows:
        mid = r.get("比赛ID", "")
        verdict = r.get("AI结论", "")
        home = r.get("主队", "")
        away = r.get("客队", "")
        db = res_db.get(mid)
        over = over_db.get(mid)
        m = by_id.get(mid)
        res = None
        hg = ag = None
        score = "-"
        ou_move = r.get("大小初→即", "")
        ah_move = r.get("亚盘初→即", "")
        # 0. 球探完场页(match_id 直接匹配, 覆盖所有联赛; 终盘=实时盘口, 优先用于结算)
        if over:
            hg, ag = over["hs"], over["as"]
            score = over["score"]
            if over.get("ou_line"):
                ou_move = over["ou_line"]  # 大小球终盘(实时更新)
            if over.get("ah_line"):
                ah_move = over["ah_line"]  # 亚盘终盘(实时更新)
        # 1. 本地库完场
        elif db and db.get("state") == "完场":
            try:
                hg, ag = int(db["hs"]), int(db["as"])
                score = db.get("score", f"{hg}:{ag}")
            except (ValueError, TypeError):
                hg, ag = None, None
        # 2. 本地库取消
        elif db and db.get("state") == "取消":
            res, score = "取消", "-"
        # 3. bfdata 实时完场
        elif m and m.get("status") in FINISHED_STATUS:
            try:
                hg, ag = int(m["home_score"]), int(m["away_score"])
                score = f"{hg}:{ag}"
            except (ValueError, TypeError):
                hg, ag = None, None
        # 4. bfdata 取消/推迟
        elif m and m.get("status") in ("-11", "-14"):
            res, score = "取消", "-"
        else:
            # 5. The Odds API scores 补充(七大联赛历史赛果, 球探 bfdata 查不到时)
            sc = find_odds_score(r.get("联赛", ""), home, away)
            if sc:
                try:
                    hg, ag = int(sc["hs"]), int(sc["as"])
                    score = sc["score"]
                except (ValueError, TypeError):
                    hg, ag = None, None
            if hg is None:
                res, score = "待定", "-"

        if hg is not None and ag is not None and res is None:
            res = judge_verdict(verdict, hg, ag, ou_move, ah_move)
            # 完场的案例落盘(供'案例喂回 AI'匹配使用)
            cases.append({
                "date": r.get("推送时间", ""),
                "match_id": mid,
                "league": r.get("联赛", ""),
                "home": home,
                "away": away,
                "verdict": verdict,
                "ou_move": r.get("大小初→即", ""),
                "ah_move": r.get("亚盘初→即", ""),
                "signals": r.get("信号摘要", ""),
                "score": score,
                "result": res,
            })
            items.append({
                "home": home, "away": away, "verdict": verdict,
                "ou_move": r.get("大小初→即", ""), "ah_move": r.get("亚盘初→即", ""),
                "score": score, "res": res,
            })
        detail_rows.append({"mid": mid, "home": home, "away": away, "verdict": verdict,
                            "score": score, "res": res})
        if res == "待定":
            pending_items.append({"mid": mid, "home": home, "away": away,
                                  "league": r.get("联赛", ""), "verdict": verdict,
                                  "ou_move": r.get("大小初→即", ""), "ah_move": r.get("亚盘初→即", "")})

    append_cases(cases)  # 案例入库(去重)

    # AI 补查待定场次的比分(让 AI 用工具获取数据)
    if pending_items:
        found = ai_query_scores(pending_items)
        for idx, sc in found.items():
            it = pending_items[idx]
            new_res = judge_verdict(it["verdict"], sc["hs"], sc["as"], it["ou_move"], it["ah_move"])
            for d in detail_rows:
                if d["mid"] == it["mid"]:
                    d["score"] = sc["score"]
                    d["res"] = new_res
                    d["ai_filled"] = True  # AI 补查的场次, 日报标黄
                    items.append({"home": it["home"], "away": it["away"], "verdict": it["verdict"],
                                  "ou_move": it["ou_move"], "ah_move": it["ah_move"],
                                  "score": sc["score"], "res": new_res})
                    print(f"  [AI补全比分] {it['home']} vs {it['away']} {sc['score']} → {new_res}")
                    break

    # AI 核实完赛比分(可疑的标注 ⚠️ 供人工复查)
    disputed = ai_verify_review(items) if items else set()
    for d in detail_rows:
        if (d["home"], d["away"], d["score"]) in disputed:
            d["disputed"] = True

    # 统计 + 明细
    red = black = push = pending = cancelled = 0
    detail = []
    for d in detail_rows:
        res = d["res"]
        if res == "红":
            red += 1
        elif res == "黑":
            black += 1
        elif res == "走":
            push += 1
        elif res == "取消":
            cancelled += 1
        else:
            pending += 1
        flag = {"红": "🔴", "黑": "⚫", "走": "⚪", "取消": "🚫", "待定": "⏳"}.get(res, "⏳")
        prefix = "🟡" if d.get("ai_filled") else ""
        suffix = " ⚠️比分存疑" if d.get("disputed") else ""
        detail.append(f"{prefix}{flag} {d['home']} vs {d['away']} [{d['verdict']}] {d['score']}{suffix}")

    settled = red + black + push
    rate = f"{red/settled*100:.0f}%" if settled else "-"
    lines = [f"### 📊 每日复盘日报 {day_start.strftime('%m-%d')} 12:00 ~ {day_end.strftime('%m-%d')} 12:00\n"]
    lines.append(f"**推送 {len(day_rows)} 场 | 红 {red} 黑 {black} 走 {push} 取消 {cancelled} 待定 {pending} | 胜率 {rate}**")
    lines.append("")
    lines.append("> 🟡=AI补查比分 ⚠️=比分存疑（请人工核对）")
    for d in detail:
        lines.append(f"- {d}")

    webhook = os.environ.get("WECOM_WEBHOOK", "")
    if webhook:
        from wecom_push import send_markdown
        content = "\n".join(lines)
        # 企业微信 markdown 单条上限 4096 字节(UTF-8), 按字节分片(留余量)逐条发送
        chunks = _split_by_bytes(content, 3900)
        results = []
        for i, ch in enumerate(chunks, 1):
            if len(chunks) > 1:
                ch = f"（{i}/{len(chunks)}）\n" + ch
            results.append(send_markdown(webhook, ch))
        # 日报明细之后, 追加一条复盘总结(总战绩 + 分方向 + 一句话点评)
        summary = _build_summary(day_start, day_end, detail_rows)
        if summary:
            results.append(send_markdown(webhook, summary))
        return results
    return None


REPORT_STATE = "report_state.json"
CASE_LIBRARY = "case_library.json"
MATCH_RESULTS = "match_results.json"


def collect_results(bf):
    """把完场/取消比赛的赛果累积到本地(球探 bfdata 只保留当天, 复盘需本地存档)"""
    res = {}
    if os.path.exists(MATCH_RESULTS):
        try:
            res = json.load(open(MATCH_RESULTS, encoding="utf-8"))
            if not isinstance(res, dict):
                res = {}
        except Exception:
            res = {}
    changed = False
    for m in bf:
        mid = m.get("match_id", "")
        if not mid:
            continue
        st = m.get("status", "")
        if st in FINISHED_STATUS:  # 完场(-1/-12/4)
            entry = {
                "home": m["home"], "away": m["away"], "league": m["league"],
                "hs": m["home_score"], "as": m["away_score"],
                "score": f"{m['home_score']}:{m['away_score']}",
                "state": "完场",
            }
        elif st in ("-11", "-14"):  # 推迟/腰斩
            entry = {
                "home": m["home"], "away": m["away"], "league": m["league"],
                "hs": m["home_score"], "as": m["away_score"],
                "score": "-",
                "state": "取消",
            }
        else:
            continue
        if mid not in res:
            res[mid] = entry
            changed = True
    if changed:
        json.dump(res, open(MATCH_RESULTS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return res


def append_cases(cases):
    """把复盘完的案例追加进案例库(按 match_id 去重), 供'案例喂回 AI'使用"""
    if not cases:
        return
    lib = []
    if os.path.exists(CASE_LIBRARY):
        try:
            lib = json.load(open(CASE_LIBRARY, encoding="utf-8"))
            if not isinstance(lib, list):
                lib = []
        except Exception:
            lib = []
    seen = {c.get("match_id") for c in lib}
    for c in cases:
        if c.get("match_id") and c["match_id"] not in seen:
            lib.append(c)
            seen.add(c["match_id"])
    json.dump(lib, open(CASE_LIBRARY, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def maybe_daily_report():
    """每天 12:00 触发一次日报(持久化防重复)"""
    now = datetime.now()
    if now.hour != 12 or now.minute >= 5:
        return
    key = now.strftime("%Y-%m-%d")
    last = ""
    if os.path.exists(REPORT_STATE):
        try:
            last = json.load(open(REPORT_STATE, encoding="utf-8")).get("last_report", "")
        except Exception:
            pass
    if last == key:
        return
    try:
        r = daily_report()
        if r is None:
            # 上个业务日无推送记录, 标记防重复
            json.dump({"last_report": key}, open(REPORT_STATE, "w", encoding="utf-8"))
            print("[日报] 上个业务日无推送记录, 跳过")
        elif _push_ok(r):
            json.dump({"last_report": key}, open(REPORT_STATE, "w", encoding="utf-8"))
            print(f"[日报] 推送成功: {r}")
        else:
            # 推送失败(如超长/网络), 不标记状态, 12:00~12:05 窗口内下一轮重试
            print(f"[日报] 推送失败(不标记, 待重试): {r}")
    except Exception as e:
        print(f"[日报] 失败: {e}")


def main():
    load_env()
    init_logging()
    use_tools = "--no-tools" not in sys.argv

    bf = fetch_bfdata()
    collect_results(bf)  # 采集完场赛果到本地(球探只保留当天, 复盘靠它)
    upcoming = pre_match_soon(margin=10, window=5, bf=bf)
    odds_list = fetch_score_odds()
    odds = {o["mid"]: o for o in odds_list}
    pushed = load_pushed()

    hist = update_history(load_history(), upcoming)
    save_history(hist)

    mode_label = "ToolCalling" if use_tools else "直接Prompt"
    print(f"[{datetime.now().strftime('%H:%M:%S')}] 距开赛 5~15 分钟比赛: {len(upcoming)} 场 (模式: {mode_label})")
    print("=" * 74)

    results = []
    for m in upcoming:
        mid = m["match_id"]
        if mid in pushed:
            print(f"· [{m['league']}] {m['home']} vs {m['away']} — 已推送过, 跳过防重")
            continue

        if detect_jump(hist.get(mid, [])):
            print(f"✗ [{m['league']}] {m['home']} vs {m['away']} — 亚盘反复横跳震荡, 过滤")
            continue

        so = odds.get(mid)
        signals, conflict = analyze_odds(so, return_conflict=True)
        if conflict:
            print(f"✗ [{m['league']}] {m['home']} vs {m['away']} — 盘口与水位矛盾冲突, 过滤")
            continue
        if not signals:
            continue

        coords = LEAGUE_COORDS.get(m["league"])
        weather = fetch_weather(*coords) if coords else None
        pinnacle = find_match_odds(m["league"], m["home"], m["away"])
        has_odds = bool(pinnacle and pinnacle.get("h2h"))
        model_info = compute_model_metrics(m, so)

        print(f"\n■ [{m['league']}] {m['home']} vs {m['away']} — {m['mins_to']} 分钟后开赛")
        if model_info:
            print(f"   模型: 主胜{model_info['p_hw']*100:.0f}% 平{model_info['p_dr']*100:.0f}% "
                  f"客胜{model_info['p_aw']*100:.0f}% | 期望 {model_info['lh']:.2f}:{model_info['la']:.2f}")
        for _, desc in signals:
            print(f"   盘口: {desc}")

        ans = None
        if os.environ.get("LLM_API_KEY"):
            fallback_prompt = build_prompt(m, so, signals, weather, pinnacle, model_info)
            if use_tools:
                ans = ai_score_with_tools(m, odds, hist, fallback_prompt=fallback_prompt)
            else:
                ans = ai_score(fallback_prompt)

        if ans:
            print(f"   [AI] {ans.replace(chr(10), ' | ')}")

        verdict = parse_ai_verdict(ans)
        if verdict and is_direction_aligned(verdict, signals):
            # 深盘大小球过滤: 深盘(让0.75+)时大小球信号失真(实证 深盘大球47.7%/小球50.7% vs 浅盘57.1%/62.3%), 只推亚盘
            if verdict in ("大球", "小球") and so:
                ah_live = fnum(so["ah_live"][1]) if len(so.get("ah_live", [])) > 1 else None
                if ah_live is not None and abs(ah_live) >= 0.75:
                    print(f"   [过滤] 深盘({ah_live:g})大小球信号不可靠(历史48~51%), 只推亚盘")
                    continue
            ah_move = f"{so['ah_open'][1]}->{so['ah_live'][1]}" if so else ""
            ou_move = f"{so['ou_open'][1]}->{so['ou_live'][1]}" if so else ""
            model_str = None
            if model_info:
                model_str = (f"主{model_info['p_hw']*100:.0f}%/平{model_info['p_dr']*100:.0f}%/客{model_info['p_aw']*100:.0f}% "
                             f"λ{model_info['lam']:.2f}")
                if model_info["ou_over_rate"] is not None:
                    model_str += f" 大球率{model_info['ou_over_rate']*100:.0f}%"
            results.append({
                "match_id": mid,
                "home": m["home"], "away": m["away"], "league": m["league"],
                "kickoff": m.get("kickoff", ""),
                "mins_to": f"开赛前 {m['mins_to']} 分钟",
                "verdict": verdict,
                "ah_move": ah_move, "ou_move": ou_move,
                "model": model_str,
                "odds": (f"独赢 {pinnacle['h2h']} | 大小 {pinnacle['totals']}" if has_odds else None),
                "signals": [desc for _, desc in signals],
                "weather": weather if weather and "error" not in weather else None,
                "ai": ans,
            })
            pushed[mid] = time.time()
        else:
            print("   [过滤] AI结论为观望或与盘口异动方向不一致, 不推送")

    if results:
        r = push_to_wecom(results, "开赛前10分钟推荐")
        save_pushed(pushed)
        append_push_csv(results)
        print(f"\n推送结果: {r} | 合格并记录 {len(results)} 场")
    else:
        print("\n本轮无合格推荐场次")


def daemon_loop(interval=300):
    """常驻模式: 每 interval 秒跑一次开赛前10分钟推荐"""
    init_logging()  # 先初始化日志(否则 pythonw 下第一个 print 会丢)
    print(f"[daemon] 常驻模式启动, 每 {interval} 秒运行一次", flush=True)
    while True:
        try:
            main()
            maybe_daily_report()  # 每天12:00触发日报复盘
        except Exception as e:
            print(f"[daemon] 运行异常(不退出): {e}", flush=True)
        time.sleep(interval)


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        daemon_loop()
    else:
        main()
