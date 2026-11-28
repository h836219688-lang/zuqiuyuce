# -*- coding: utf-8 -*-
"""
Sportmonks 免费档接入: 首发名单 + 裁判。

免费档限制: 每天 ~100 请求, 覆盖 6 个联赛(英超/德甲/丹超/苏超等)。

关键端点(已实测):
  /football/fixtures?include=referees.referee;lineups;venue
  返回:
    referees[]: {referee_id, type_id(6主裁/7-8边裁/9第四官员), referee.name}
    lineups[]:  {player_name, jersey_number, team_id, type_id(11首发/12替补)}

用法:
    from sportmonks_data import fetch_premier_team_news
    data = fetch_premier_team_news()   # {队名: {首发, 替补}}
"""
import urllib.request
import json
import os

TOKEN = os.environ.get("SPORTMONKS_TOKEN",
                       "YQxtjyFTtlZnsArdyLaDinet5JYCkwYJR46x4G4QBLtxQ8MdLMb0AUQS8WJs")
BASE = "https://api.sportmonks.com/v3"

# 免费档可用的联赛 id
LEAGUE_IDS = {8: "英超", 82: "德甲", 271: "丹超", 501: "苏超"}

REFEREE_TYPE = {6: "主裁判", 7: "助理裁判", 8: "助理裁判", 9: "第四官员"}


def _get(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


def fetch_fixtures(league_id=8, per_page=20):
    """拉联赛近期比赛(含首发+裁判+场地+主客), 最新在前"""
    path = (f"/football/fixtures?api_token={TOKEN}"
            f"&filters=leagueIDs:{league_id}"
            f"&include=referees.referee;lineups;venue;participants"
            f"&per_page={per_page}")
    d = _get(path)
    data = d.get("data", [])
    data.sort(key=lambda x: x.get("starting_at") or "", reverse=True)
    return data


def parse_fixture(fx):
    """解析单场比赛: 首发/替补/裁判/场地/主客队名"""
    out = {
        "name": fx.get("name"),
        "starting_at": fx.get("starting_at"),
        "state": fx.get("state_id"),
        "referees": [],
        "lineups": {"home": [], "away": []},
        "home": None,
        "away": None,
    }
    # 裁判
    for r in fx.get("referees", []):
        ref = r.get("referee") or {}
        out["referees"].append({
            "name": ref.get("name") or ref.get("display_name") or "?",
            "type": REFEREE_TYPE.get(r.get("type_id"), str(r.get("type_id"))),
        })
    # 主客队(participants 的 meta.location 区分)
    home_id = away_id = None
    for p in fx.get("participants", []):
        loc = (p.get("meta") or {}).get("location")
        if loc == "home":
            home_id = p.get("id")
            out["home"] = p.get("name")
        elif loc == "away":
            away_id = p.get("id")
            out["away"] = p.get("name")
    # 首发/替补
    for lu in fx.get("lineups", []):
        entry = {"name": lu.get("player_name"), "no": lu.get("jersey_number"),
                 "starter": lu.get("type_id") == 11}
        if lu.get("team_id") == home_id:
            out["lineups"]["home"].append(entry)
        elif lu.get("team_id") == away_id:
            out["lineups"]["away"].append(entry)
    # 场地
    venue = fx.get("venue") or {}
    out["venue"] = venue.get("name")
    return out


def starters_str(team_lineups):
    """首发名单 -> 字符串(球员名#球衣号)"""
    starters = sorted([lu for lu in team_lineups if lu["starter"]], key=lambda x: x["no"] or 0)
    return ", ".join(f"{s['name']}({s['no']})" for s in starters)


if __name__ == "__main__":
    print("=== Sportmonks 英超近期比赛(首发+裁判) ===")
    for fx in fetch_fixtures(8, 3):
        info = parse_fixture(fx)
        print(f"\n■ {info.get('home')} vs {info.get('away')} | {info['starting_at']} | 场地:{info.get('venue')}")
        for r in info["referees"]:
            print(f"   裁判: {r['name']} ({r['type']})")
        print(f"   主队首发: {starters_str(info['lineups']['home'])}")
        print(f"   客队首发: {starters_str(info['lineups']['away'])}")
