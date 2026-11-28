# -*- coding: utf-8 -*-
"""
总调度入口 main.py
====================
启动时立即执行一次完整流程, 之后每隔 6 小时循环:
  1. 抓最新赛果与赔率 (fetch_data)
  2. 更新伤停 + 新闻情绪 (injuries_news)
  3. 训练泊松模型, 预测未来赛程的亚盘 + 大小球 (football_predictor)
  4. 训练 XGBoost 模型 (ml_model)

同时后台线程启动 HTTP 保活服务, 监听环境变量 PORT(默认 8080),
保证部署在 Altare 上持续在线、不因空闲被回收重启。

单模块报错只记录日志, 不导致整个程序退出。

环境变量:
  PORT           HTTP 监听端口(默认 8080)
  CYCLE_HOURS    调度周期小时数(默认 6)
  API_SPORTS_KEY 可选, API-Football 付费 key, 用于拉真实伤停数据
  LEAGUE         预测联赛(默认 英超)

调试:  python main.py --once   只跑一轮后退出
"""
import csv
import io
import json
import logging
import os
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fetch_data
import football_predictor as fp
import injuries_news
import titan007_data

CYCLE_HOURS = int(os.environ.get("CYCLE_HOURS", "6"))
REF_ODDS = 0.90  # 参考水位, 用于盘口横向比较
FUTURE_DAYS = int(os.environ.get("FUTURE_DAYS", "7"))  # 未来赛程拉取天数
REQUEST_DELAY = 0.8  # 未来赛程请求间隔(秒), TheSportsDB 免费层限流严

# TheSportsDB 联赛 id(拉未来赛程兜底用)
LEAGUE_TDB_IDS = {
    "英超": "4328", "西甲": "4335", "德甲": "4331", "意甲": "4332",
    "法甲": "4334", "荷甲": "4337", "葡超": "4344",
}

# API-Football 联赛 id(有 API_SPORTS_KEY 时按日期精确拉未来赛程)
API_FOOTBALL_LEAGUE_IDS = {
    "英超": 39, "西甲": 140, "德甲": 78, "意甲": 135,
    "法甲": 61, "荷甲": 88, "葡超": 94,
}

# 数据源队名 → football-data.co.uk 队名(两源命名不一致, 覆盖七大联赛常见差异)
TEAM_NAME_MAP = {
    # 英超
    "Manchester City": "Man City", "Manchester United": "Man United",
    "Nottingham Forest": "Nott'm Forest", "Tottenham Hotspur": "Tottenham",
    "Wolverhampton Wanderers": "Wolves", "Wolves": "Wolves",
    "Newcastle United": "Newcastle", "West Ham United": "West Ham",
    "Leicester City": "Leicester", "Leeds United": "Leeds",
    # 西甲
    "Atletico Madrid": "Ath Madrid", "Athletic Bilbao": "Ath Bilbao",
    "Real Betis": "Betis", "Celta Vigo": "Celta",
    "Real Sociedad": "Sociedad", "Deportivo Alaves": "Alaves",
    "Espanyol": "Espanol", "RCD Espanyol": "Espanol",
    "Rayo Vallecano": "Vallecano",
    # 德甲
    "Borussia Dortmund": "Dortmund", "Bayer Leverkusen": "Leverkusen",
    "Eintracht Frankfurt": "Frankfurt", "Borussia Monchengladbach": "M'gladbach",
    "Borussia Mönchengladbach": "M'gladbach", "Mainz 05": "Mainz",
    "1. FSV Mainz 05": "Mainz", "FSV Mainz 05": "Mainz",
    "VfB Stuttgart": "Stuttgart", "VfL Wolfsburg": "Wolfsburg",
    "TSG Hoffenheim": "Hoffenheim", "SC Freiburg": "Freiburg",
    "FC Augsburg": "Augsburg", "1. FC Heidenheim": "Heidenheim",
    "Holstein Kiel": "Holstein Kiel", "FC St. Pauli": "St Pauli",
    "VfL Bochum": "Bochum",
    # 意甲
    "Inter Milan": "Inter", "AS Roma": "Roma", "Hellas Verona": "Verona",
    # 法甲
    "Paris Saint-Germain": "Paris SG", "Paris Saint Germain": "Paris SG",
    "AS Monaco": "Monaco", "Olympique Marseille": "Marseille",
    "Olympique Lyonnais": "Lyon", "Lille OSC": "Lille", "RC Lens": "Lens",
    "Stade Rennais": "Rennes", "OGC Nice": "Nice",
    "Stade de Reims": "Reims", "Le Havre AC": "Le Havre",
    "AS Saint-Etienne": "St Etienne", "Saint-Etienne": "St Etienne",
    "RC Strasbourg": "Strasbourg", "Strasbourg Alsace": "Strasbourg",
    # 荷甲
    "FC Twente": "Twente", "FC Utrecht": "Utrecht",
    "PEC Zwolle": "Zwolle", "NEC Nijmegen": "NEC Nijmegen",
    # 葡超
    "FC Porto": "Porto", "Sporting CP": "Sp Lisbon", "Sporting Lisbon": "Sp Lisbon",
    "SC Braga": "Braga", "Vitoria Guimaraes": "Guimaraes",
    "Vitoria de Guimaraes": "Guimaraes", "Vitoria SC": "Guimaraes",
}

# 球探网未来赛程关注联赛(中文联赛名, 球探 bfdata 的 league 字段)
TITAN_LEAGUES = ["英超", "西甲", "德甲", "意甲", "法甲", "荷甲", "葡超",
                 "日职联", "日职乙", "韩K联", "韩K2", "澳超", "美职业"]

LOG = logging.getLogger("zuqiuyuce")


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )


def log(msg):
    LOG.info(msg)


# ---------- HTTP 保活服务 ----------

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = f"zuqiuyuce alive @ {datetime.now().isoformat()}\n".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # 静默 HTTP 访问日志


def start_http(port):
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True, name="http-keepalive")
        t.start()
        log(f"HTTP 保活服务已启动: http://0.0.0.0:{port} (PORT={port})")
        return srv
    except Exception as e:
        log(f"HTTP 服务启动失败: {e} (不影响调度主流程)")
        return None


# ---------- 赛季码 ----------

def season_codes(n=4):
    """返回最近 n 个赛季码(如 2627, 2526, 2425, 2324)"""
    now = datetime.now()
    y = now.year
    if now.month < 8:  # 8 月前仍属上一赛季
        y -= 1
    out = []
    for i in range(n):
        yy = y - i
        out.append(f"{str(yy)[-2:]}{str(yy + 1)[-2:]}")
    return out


# ---------- 步骤 1: 抓数据 ----------

def fetch_and_split(leagues=None):
    """抓多联赛近 n 赛季赛果(训练用) + 未来赛程(预测用)。返回 (已赛列表, 未来赛程列表)"""
    if leagues is None:
        leagues = fetch_data.DEFAULT_LEAGUES
    elif isinstance(leagues, str):
        leagues = [leagues]
    seasons = season_codes(4)
    played = []
    for lg in leagues:
        code = fetch_data.LEAGUES.get(lg)
        if not code:
            log(f"  跳过未知联赛: {lg}")
            continue
        for sn in seasons:
            try:
                text = fetch_data.fetch(sn, code)
            except Exception as e:
                log(f"  抓取 {lg} {sn} 失败: {e}")
                continue
            n_played = 0
            for row in csv.DictReader(io.StringIO(text)):
                h = (row.get("HomeTeam") or "").strip()
                a = (row.get("AwayTeam") or "").strip()
                if not h or not a:
                    continue
                fthg = (row.get("FTHG") or "").strip()
                ftag = (row.get("FTAG") or "").strip()
                if fthg != "" and ftag != "":
                    try:
                        played.append((h, a, int(fthg), int(ftag)))
                        n_played += 1
                    except ValueError:
                        pass
            log(f"  {lg} {sn}: {n_played} 场已赛")
            time.sleep(fetch_data.REQUEST_DELAY)

    # 未来赛程: 多联赛 + 未来 N 天(有 API key 走 API-Football, 否则 TheSportsDB 兜底)
    future = fetch_future_fixtures(leagues)
    return played, future


def fetch_future_fixtures(leagues, days=FUTURE_DAYS):
    """拉多联赛未来赛程。
    有 API_SPORTS_KEY: 用 API-Football 按日期拉未来 days 天(精确、场次多);
    无 key: 用 TheSportsDB eventsnextleague(免费层通常每联赛最近 1 场)兜底。
    返回带 league 字段的未来场次列表, 并打印各联赛统计。"""
    api_key = os.environ.get("API_SPORTS_KEY")
    future = []
    stats = {}
    for lg in leagues:
        try:
            if api_key:
                f = fetch_future_api_football(api_key, lg, days)
            else:
                f = fetch_future_thesportsdb(lg)
            future.extend(f)
            stats[lg] = len(f)
        except Exception as e:
            stats[lg] = f"失败({e})"
        time.sleep(REQUEST_DELAY)
    log("未来赛程统计(各联赛): " + "  ".join(f"{k}={v}" for k, v in stats.items()))
    log(f"未来赛程合计: {len(future)} 场 (数据源: {'API-Football' if api_key else 'TheSportsDB'})")
    return future


def fetch_future_thesportsdb(league):
    """TheSportsDB eventsnextleague: 该联赛最近未开赛赛程(免费层限流, 需间隔)"""
    tdb_id = LEAGUE_TDB_IDS.get(league)
    if not tdb_id:
        return []
    url = f"https://www.thesportsdb.com/api/v1/json/123/eventsnextleague.php?id={tdb_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode())
    future = []
    for e in data.get("events") or []:
        if (e.get("intHomeScore") or "").strip():
            continue  # 已赛跳过
        future.append({
            "h": (e.get("strHomeTeam") or "").strip(),
            "a": (e.get("strAwayTeam") or "").strip(),
            "date": (e.get("dateEvent") or "").strip(),
            "league": league,
        })
    return future


def fetch_future_api_football(api_key, league, days):
    """API-Football fixtures 端点, 按日期拉未来 days 天赛程(免费 tier 每天约 100 请求)"""
    lid = API_FOOTBALL_LEAGUE_IDS.get(league)
    if not lid:
        return []
    season = datetime.now().year  # API-Football 赛季=开赛年
    out = []
    for i in range(1, days + 1):
        d = (datetime.now() + timedelta(days=i)).strftime("%Y-%m-%d")
        url = "https://v3.football.api-sports.io/fixtures?" + urllib.parse.urlencode({
            "date": d, "league": lid, "season": season})
        req = urllib.request.Request(url, headers={"x-apisports-key": api_key})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        for fx in data.get("response") or []:
            teams = fx.get("teams") or {}
            h = ((teams.get("home") or {}).get("name") or "").strip()
            a = ((teams.get("away") or {}).get("name") or "").strip()
            if h and a:
                out.append({"h": h, "a": a, "date": d, "league": league})
    return out


def _clean(s):
    return s.lower().replace(" ", "").replace("-", "").replace("'", "").replace(".", "")


def normalize_team(name, trained_teams):
    """把数据源队名映射回训练数据(football-data.co.uk)队名; 失败返回 None"""
    if not name:
        return None
    if name in trained_teams:
        return name
    if name in TEAM_NAME_MAP and TEAM_NAME_MAP[name] in trained_teams:
        return TEAM_NAME_MAP[name]
    key = _clean(name)
    for t in trained_teams:
        if _clean(t) == key:
            return t
    return None


# ---------- 步骤 2: 伤停新闻 ----------

def update_injuries_news():
    api_key = os.environ.get("API_SPORTS_KEY")
    heads = []
    for url in injuries_news.RSS_SOURCES:
        try:
            heads += injuries_news.fetch_news(url)
        except Exception:
            pass
    score = injuries_news.sentiment_score(heads)
    log(f"新闻情绪: 拉取 {len(heads)} 条标题, 情绪分 {score:+.3f} "
        f"({'偏利好' if score > 0.2 else '偏利空' if score < -0.2 else '中性'})")
    if api_key:
        log("伤停数据: 已配置 API_SPORTS_KEY, 可在 injuries_news.build_extra_features 拉真实伤停")
    else:
        log("伤停数据: 未配置 API_SPORTS_KEY, 跳过(免费源无结构化伤停)")
    return score


# ---------- 步骤 2.5: 球探未来赛程 + 真实盘口 ----------

def fetch_titan_fixtures(leagues=None):
    """球探网未来赛程(含真实亚盘/大小球盘口), 按联赛过滤, 打印盘口参考。
    同时把盘口写入历史文件(odds_history.json), 供异动检测积累时序数据。"""
    bf = titan007_data.fetch_bfdata()
    future = [m for m in bf if m["status"] == "0"]  # 未开赛
    if leagues:
        future = titan007_data.filter_leagues(future, leagues)
    with_line = [m for m in future if m["asian_line"]]
    log(f"球探未来赛程: {len(future)} 场(关注联赛), 其中含亚盘盘口 {len(with_line)} 场")
    # 盘口历史积累(每次调度自动存档, 供 betting_advice_v2 异动检测)
    try:
        from betting_advice_v2 import load_history, save_history, update_history
        hist = update_history(load_history(), future)
        save_history(hist)
        log(f"盘口历史已存档: 累计 {len(hist)} 场(异动检测随采样次数增强)")
    except Exception as e:
        log(f"盘口历史存档失败(不退出): {e}")
    for m in future[:20]:
        log(f"  [{m['league']}] {m['home']} vs {m['away']} | "
            f"亚盘 {m['asian_line'] or '-'} 大小 {m['ou_line'] or '-'} | "
            f"排名 {m['home_rank']}/{m['away_rank']} | {m['kickoff']}")
    return future


# ---------- 步骤 3: 泊松预测 ----------

def predict_pipeline(played, future, method="dc"):
    if not played:
        log("无已赛数据, 跳过训练预测")
        return
    model = fp.PoissonModel()
    model.train(played, method=method)
    mname = "Dixon-Coles" if method == "dc" else "双泊松"
    rho = f", rho={model.rho:.3f}" if method == "dc" else ""
    log(f"泊松模型训练完成: {len(played)} 场, 主场优势 {model.home_adv:.2f}{rho}")

    if not future:
        log("无未来赛程(可能休赛期或当前赛季数据未开), 跳过预测")
        return

    log(f"开始预测 {len(future)} 场未来赛程 (最多打印前 15 场):")
    trained = set(model.attack.keys())
    shown = 0
    for fx in future:
        h = normalize_team(fx["h"], trained)
        a = normalize_team(fx["a"], trained)
        if not h or not a:
            continue
        try:
            probs, lh, la = model.score_probs(h, a)
        except KeyError:
            continue
        # 胜平负
        hw = sum(p for (x, y), p in probs.items() if x > y)
        dr = sum(p for (x, y), p in probs.items() if x == y)
        aw = sum(p for (x, y), p in probs.items() if x < y)
        # 大小球 2.5
        ou_res = fp.settle(probs, lambda s: s[0] + s[1], 2.5)
        ou_p = fp.win_rate(ou_res)
        ou_ev = fp.ev_of(ou_res, REF_ODDS)
        # 亚盘: 遍历让球盘找 EV 最高的上盘
        best = None
        for line in [-1.5, -1.25, -1.0, -0.75, -0.5, -0.25, 0.0,
                     0.25, 0.5, 0.75, 1.0, 1.25, 1.5]:
            res = fp.settle(probs, lambda s: s[0] - s[1], line)
            ev = fp.ev_of(res, REF_ODDS)
            if best is None or ev > best[1]:
                best = (line, ev, fp.win_rate(res))
        if best is None:
            continue
        line, ev, wr = best
        log(f"  {fx['date']} {h} vs {a}: 期望 {lh:.2f}:{la:.2f} | "
            f"胜平负 {hw*100:.1f}%/{dr*100:.1f}%/{aw*100:.1f}% | "
            f"大球2.5 {ou_p*100:.1f}% (EV {ou_ev:+.3f}) | "
            f"亚盘最优 {fp.ah_name(line)} 上盘 {wr*100:.1f}% (EV {ev:+.3f})")
        shown += 1
        if shown >= 15:
            break


# ---------- 步骤 4: ML 训练 ----------

def train_ml():
    """训练 XGBoost 大小球/亚盘模型(各联赛单独训练), 失败不影响主流程"""
    import numpy as np
    import xgboost as xgb
    import ml_model

    leagues = [x.strip() for x in os.environ.get("LEAGUES", "").split(",") if x.strip()]
    if not leagues:
        lg = os.environ.get("LEAGUE", "").strip()
        leagues = [lg] if lg else fetch_data.DEFAULT_LEAGUES
    sn = season_codes(2)[0]

    for lg in leagues:
        code = fetch_data.LEAGUES.get(lg)
        if not code:
            continue
        try:
            rows = ml_model.parse_season(ml_model.fetch(sn, code), sn)
        except Exception as e:
            log(f"ML {lg}: 抓取失败 {e}")
            continue
        if len(rows) < 50:
            log(f"ML {lg}: 最新赛季 {sn} 仅 {len(rows)} 场, 数据不足跳过")
            continue
        X, meta = ml_model.build_features(rows)
        for kind, name in [("ou", "大小球2.5"), ("ah", "亚盘")]:
            y, keep = ml_model.make_labels(meta, kind)
            if len(keep) < 30:
                continue
            keep_ids = {id(r) for r in keep}
            Xk = np.array([x for x, r in zip(X, meta) if id(r) in keep_ids])
            model = xgb.XGBClassifier(
                n_estimators=200, max_depth=4, learning_rate=0.05,
                subsample=0.8, colsample_bytree=0.8, eval_metric="logloss",
                tree_method="hist", n_jobs=4, random_state=42)
            model.fit(Xk, y)
            log(f"ML {lg} {name} 模型训练完成: {len(keep)} 样本, {Xk.shape[1]} 特征")
        time.sleep(fetch_data.REQUEST_DELAY)


# ---------- 单轮完整流程 ----------

def run_once():
    log("=" * 60)
    log(f"开始执行完整流程 @ {datetime.now().isoformat(timespec='seconds')}")
    leagues = [x.strip() for x in os.environ.get("LEAGUES", "").split(",") if x.strip()]
    if not leagues:
        lg = os.environ.get("LEAGUE", "").strip()
        leagues = [lg] if lg else fetch_data.DEFAULT_LEAGUES
    log(f"目标联赛: {', '.join(leagues)}")

    # 1. 抓数据
    played, future = [], []
    try:
        played, future = fetch_and_split(leagues)
        log(f"数据抓取完成: 已赛 {len(played)} 场, 未来赛程 {len(future)} 场")
    except Exception as e:
        log(f"数据抓取失败(不退出): {e}\n{traceback.format_exc()}")

    # 2. 伤停新闻
    try:
        update_injuries_news()
    except Exception as e:
        log(f"伤停新闻更新失败(不退出): {e}")

    # 2.5 球探未来赛程 + 真实盘口
    try:
        fetch_titan_fixtures(TITAN_LEAGUES)
    except Exception as e:
        log(f"球探未来赛程抓取失败(不退出): {e}")

    # 3. 泊松预测
    try:
        predict_pipeline(played, future)
    except Exception as e:
        log(f"泊松预测失败(不退出): {e}\n{traceback.format_exc()}")

    # 4. ML 训练
    try:
        train_ml()
    except Exception as e:
        log(f"ML 训练失败(不退出): {e}")

    log(f"本轮完成 @ {datetime.now().isoformat(timespec='seconds')}")


# ---------- 主循环 ----------

def main():
    setup_logging()
    port = int(os.environ.get("PORT", "8080"))
    start_http(port)
    once = "--once" in sys.argv

    while True:
        try:
            run_once()
        except Exception as e:
            log(f"主循环异常(不退出): {e}\n{traceback.format_exc()}")
        if once:
            log("--once 模式: 单轮结束, 退出")
            break
        log(f"休眠 {CYCLE_HOURS} 小时后运行下一轮...")
        time.sleep(CYCLE_HOURS * 3600)


if __name__ == "__main__":
    main()
