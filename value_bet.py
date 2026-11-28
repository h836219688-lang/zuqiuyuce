# -*- coding: utf-8 -*-
"""
价值注检测 & 七大联赛队名映射(football-data 缩写 -> The Odds API 完整英文名)。
"""
import sys

from football_predictor import PoissonModel
import fetch_data
from odds_api import fetch_parsed, SOCCER_LEAGUES
from betting_advice import TEAM_CN2EN

CN2EN_REVERSE = {v: k for k, v in TEAM_CN2EN.items()}

# football-data 队名 -> The Odds API 队名
NAME_MAP = {
    # 英超 / 英冠
    "Man United": "Manchester United", "Man City": "Manchester City",
    "Nott'm Forest": "Nottingham Forest", "Tottenham": "Tottenham Hotspur",
    "Wolves": "Wolverhampton Wanderers", "Newcastle": "Newcastle United",
    "West Ham": "West Ham United", "Leicester": "Leicester City",
    "Sheffield United": "Sheffield United", "Aston Villa": "Aston Villa",
    "Leeds": "Leeds United", "Coventry": "Coventry City",
    "Ipswich": "Ipswich Town", "Brighton": "Brighton and Hove Albion",
    "Bournemouth": "Bournemouth", "Everton": "Everton",
    "Crystal Palace": "Crystal Palace", "Fulham": "Fulham",
    "Brentford": "Brentford", "Chelsea": "Chelsea",
    "Arsenal": "Arsenal", "Liverpool": "Liverpool",
    "Southampton": "Southampton", "Burnley": "Burnley",
    # 西甲
    "Real Madrid": "Real Madrid", "Barcelona": "Barcelona",
    "Ath Madrid": "Atletico Madrid", "Ath Bilbao": "Athletic Bilbao",
    "Sociedad": "Real Sociedad", "Betis": "Real Betis",
    "Villarreal": "Villarreal", "Sevilla": "Sevilla",
    "Valencia": "Valencia", "Girona": "Girona",
    "Celta": "Celta Vigo", "Osasuna": "Osasuna",
    "Mallorca": "Mallorca", "Getafe": "Getafe",
    "Alaves": "Alaves", "Las Palmas": "Las Palmas",
    "Vallecano": "Rayo Vallecano", "Espanol": "Espanyol",
    "Leganes": "Leganes", "Valladolid": "Valladolid",
    # 德甲
    "Bayern Munich": "Bayern Munich", "Dortmund": "Borussia Dortmund",
    "Leverkusen": "Bayer Leverkusen", "RB Leipzig": "RB Leipzig",
    "Ein Frankfurt": "Eintracht Frankfurt", "Stuttgart": "VfB Stuttgart",
    "Freiburg": "SC Freiburg", "Wolfsburg": "VfL Wolfsburg",
    "M'gladbach": "Borussia Monchengladbach", "Werder Bremen": "Werder Bremen",
    "Hoffenheim": "TSG Hoffenheim", "Mainz": "FSV Mainz 05",
    "Augsburg": "FC Augsburg", "Union Berlin": "1. FC Union Berlin",
    "Bochum": "VfL Bochum", "Heidenheim": "1. FC Heidenheim",
    "St Pauli": "FC St. Pauli", "Holstein Kiel": "Holstein Kiel",
    # 意甲
    "Inter": "Inter Milan", "Milan": "AC Milan",
    "Juventus": "Juventus", "Napoli": "Napoli",
    "Atalanta": "Atalanta", "Roma": "AS Roma",
    "Lazio": "Lazio", "Fiorentina": "Fiorentina",
    "Bologna": "Bologna", "Torino": "Torino",
    "Udinese": "Udinese", "Genoa": "Genoa",
    "Cagliari": "Cagliari", "Empoli": "Empoli",
    "Verona": "Hellas Verona", "Lecce": "Lecce",
    "Parma": "Parma", "Como": "Como",
    "Venezia": "Venezia", "Monza": "Monza",
    # 法甲
    "Paris SG": "Paris Saint Germain", "Monaco": "AS Monaco",
    "Marseille": "Marseille", "Lille": "Lille",
    "Lyon": "Lyon", "Nice": "Nice",
    "Lens": "Lens", "Rennes": "Rennes",
    "Brest": "Brest", "Reims": "Stade de Reims",
    "Toulouse": "Toulouse", "Strasbourg": "Strasbourg",
    "Nantes": "Nantes", "Montpellier": "Montpellier",
    "Auxerre": "Auxerre", "Angers": "Angers",
    "St Etienne": "Saint-Etienne", "Le Havre": "Le Havre",
    # 荷甲
    "Ajax": "Ajax", "PSV Eindhoven": "PSV Eindhoven",
    "Feyenoord": "Feyenoord", "AZ Alkmaar": "AZ Alkmaar",
    "Twente": "FC Twente", "Utrecht": "FC Utrecht",
    "Heerenveen": "SC Heerenveen", "Groningen": "FC Groningen",
    "Nijmegen": "NEC Nijmegen", "Go Ahead Eagles": "Go Ahead Eagles",
    "Sparta Rotterdam": "Sparta Rotterdam",
    # 葡超
    "Benfica": "Benfica", "Porto": "FC Porto",
    "Sp Lisbon": "Sporting Lisbon", "Sp Braga": "SC Braga",
    "Guimaraes": "Vitoria Guimaraes", "Famalicao": "Famalicao",
    "Rio Ave": "Rio Ave", "Boavista": "Boavista",
    "Gil Vicente": "Gil Vicente",
}


def to_odds_name(name):
    """football-data 队名 -> The Odds API 队名"""
    return NAME_MAP.get(name, CN2EN_REVERSE.get(name, name))


def main():
    argv = sys.argv[1:]
    sport = "soccer_epl"
    if "--sport" in argv:
        sport = argv[argv.index("--sport") + 1]
    margin = 0.03
    if "--margin" in argv:
        margin = float(argv[argv.index("--margin") + 1])

    lg_name = SOCCER_LEAGUES.get(sport, sport)
    fd_code = {"soccer_epl": "E0", "soccer_spain_la_liga": "SP1",
               "soccer_germany_bundesliga": "D1", "soccer_italy_serie_a": "I1",
               "soccer_france_ligue_one": "F1", "soccer_netherlands_eredivisie": "N1",
               "soccer_portugal_primeira_liga": "P1"}.get(sport, "E0")
    print(f"训练泊松模型({lg_name}, football-data {fd_code})...")
    matches = []
    for sn in fetch_data.season_codes(4):
        try:
            matches += fetch_data.parse(fetch_data.fetch(sn, fd_code))
        except Exception as e:
            print(f"  {sn} 失败: {e}")
    model = PoissonModel()
    model.train(matches, method="dc")
    print(f"  完成: {len(model.attack)} 支球队, rho={model.rho:.3f}\n")

    odds = fetch_parsed(sport)
    print(f"  {len(odds)} 场有赔率\n")
    bets = []
    for m in odds:
        if not m["h2h"]:
            continue
        home_fd = next((k for k, v in NAME_MAP.items() if v == m["home"]), None)
        away_fd = next((k for k, v in NAME_MAP.items() if v == m["away"]), None)
        if not home_fd or not away_fd:
            continue
        try:
            probs, lh, la = model.score_probs(home_fd, away_fd)
        except KeyError:
            continue
        p_hw = sum(p for (x, y), p in probs.items() if x > y)
        p_dr = sum(p for (x, y), p in probs.items() if x == y)
        p_aw = sum(p for (x, y), p in probs.items() if x < y)
        model_probs = {m["home"]: p_hw, "Draw": p_dr, m["away"]: p_aw}
        evs = [(name, p, m["h2h"][name], p * m["h2h"][name] - 1.0)
               for name, p in model_probs.items() if m["h2h"].get(name)]
        if not evs:
            continue
        name, p, price, ev = max(evs, key=lambda x: x[3])
        if ev > margin:
            bets.append((m, name, p, price, ev))
    print(f"价值注数量: {len(bets)}")


if __name__ == "__main__":
    main()
