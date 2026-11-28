# -*- coding: utf-8 -*-
"""
伤停 + 新闻情绪特征接入模块。

数据源:
  - 伤停:  API-Football (api-sports.io) injuries 端点 —— 需付费 plan 的 key
  - 新闻:  RSS 源 + 情绪词典打分 —— 免费但需爬取

现实说明(重要):
  历史伤停/新闻无法免费回溯, 所以这些特征无法进 ml_model 的滚动回测去验证。
  本模块用于「实盘预测」: 赛前拉最新伤停 + 新闻情绪, 拼进特征向量。
  且注意: 伤停消息庄家通常已打进水位, 边际价值取决于你拿信息是否更快。

用法:
    from injuries_news import build_extra_features
    extra = build_extra_features(home_team="Arsenal", away_team="Man City",
                                 api_key="YOUR_API_SPORTS_KEY",
                                 home_team_id=42, away_team_id=50,
                                 season=2024)
    # extra 是 [伤停特征..., 新闻情绪特征...] 数值列表, 拼到 ml_model 特征向量末尾
"""
import json
import re
import urllib.parse
import urllib.request

# ---------- 1. 伤停: API-Football ----------

def fetch_injuries(api_key, team_id, season):
    """API-Football injuries 端点。team_id 用 API-Football 的球队 id(如英超 Arsenal=42)。
    返回伤停列表, 每项含 player 信息 + type(受伤类型) + 预计复出日期。"""
    url = "https://v3.football.api-sports.io/injuries?" + urllib.parse.urlencode({
        "team": team_id, "season": season})
    req = urllib.request.Request(url, headers={"x-apisports-key": api_key})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode())
    return data.get("response", [])


def injury_features(injuries):
    """伤停列表 → 数值特征。
    返回 [伤停总数, 疑似伤停数, 确认缺阵数, 场均评分加权伤停分]。
    API-Football 的 player 对象含 statistics(出场次数/评分), 用来区分主力和轮换。"""
    total = len(injuries)
    doubtful = 0
    confirmed = 0
    weighted = 0.0
    for inj in injuries:
        player = inj.get("player", {})
        # API-Football 用不同字段标记伤情: Player.Reason / Player.Type
        reason = (player.get("reason") or "").lower()
        ptype = (player.get("type") or "").lower()
        if "doubt" in reason or "doubt" in ptype:
            doubtful += 1
        else:
            confirmed += 1
        # 场均评分加权(核心球员伤停影响更大)
        stats = player.get("statistics") or []
        if stats:
            rating = float(stats[0].get("rating") or 6.5)
            weighted += max(0.0, rating - 6.0)  # 评分越高的球员, 缺阵损失越大
    return [total, doubtful, confirmed, round(weighted, 2)]


# ---------- 2. 新闻情绪: RSS + 词典 ----------

RSS_SOURCES = [
    "https://feeds.bbci.co.uk/sport/football/rss.xml",
    "https://www.skysports.com/rss/12040",
]

POS_WORDS = ["win", "wins", "won", "beat", "thrash", "confident", "fit", "returns",
             "return", "back", "boost", "signed", "signing", "extend", "contract",
             "victory", "unbeaten", "recover", "recovered", "ready", "training",
             "胜", "赢", "击败", "复出", "伤愈", "回归", "状态火热", "续约", "连胜"]
NEG_WORDS = ["injury", "injured", "out", "ruled", "suspended", "doubt", "doubtful",
             "crisis", "sacked", "sack", "lose", "lost", "defeat", "blow", "miss",
             "absence", "surgery", "setback", "fined", "ban", "injuries",
             "伤", "伤停", "缺阵", "停赛", "缺席", "重伤", "手术", "下课", "输", "失利"]


def fetch_news(feed_url, limit=20):
    """RSS 拉标题(简单正则解析, 免依赖)"""
    req = urllib.request.Request(feed_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        xml = r.read().decode("utf-8", errors="replace")
    titles = re.findall(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", xml)
    return [t.strip() for t in titles if t.strip()][:limit]


def sentiment_score(headlines):
    """标题列表 → 情绪分 [-1, 1]。正=利好, 负=利空。"""
    if not headlines:
        return 0.0
    score = 0.0
    for h in headlines:
        low = h.lower()
        for w in POS_WORDS:
            if w in low:
                score += 1.0
        for w in NEG_WORDS:
            if w in low:
                score -= 1.0
    return max(-1.0, min(1.0, score / len(headlines)))


# ---------- 3. 集成 ----------

def build_extra_features(home_team, away_team, api_key=None,
                         home_team_id=None, away_team_id=None, season=2024):
    """赛前构建伤停+情绪特征, 返回可拼接到 ml_model 特征向量末尾的列表。
    无 key 时伤停特征填 0, 情绪特征照常(免费 RSS)。"""
    feats = []
    # 伤停特征(4个/队): 需付费 key
    if api_key and home_team_id and away_team_id:
        try:
            hi = fetch_injuries(api_key, home_team_id, season)
            ai = fetch_injuries(api_key, away_team_id, season)
            feats += injury_features(hi)
            feats += injury_features(ai)
        except Exception:
            feats += [0, 0, 0, 0, 0, 0, 0, 0]
    else:
        feats += [0, 0, 0, 0, 0, 0, 0, 0]

    # 新闻情绪特征(2个): 免费
    try:
        heads = []
        for url in RSS_SOURCES:
            heads += fetch_news(url)
        hs = sentiment_score(heads)
        feats += [hs, 1.0 if hs > 0.2 else (-1.0 if hs < -0.2 else 0.0)]
    except Exception:
        feats += [0.0, 0.0]
    return feats


if __name__ == "__main__":
    # 演示: 无 key 也能跑情绪部分
    print("=== 新闻情绪演示(免费 RSS) ===")
    heads = []
    for url in RSS_SOURCES[:1]:
        try:
            heads += fetch_news(url)
        except Exception as e:
            print(f"  RSS 拉取失败: {e}")
    print(f"  拉取 {len(heads)} 条标题, 情绪分: {sentiment_score(heads):.3f}")
    for h in heads[:5]:
        print("   -", h)
    print("\n=== 伤停特征(需 API-Football 付费 key) ===")
    print("  无 key →", build_extra_features("Arsenal", "Man City"))
    print("  接入方法见文件头 docstring")
