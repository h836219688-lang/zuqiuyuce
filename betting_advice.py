# -*- coding: utf-8 -*-
"""
投注建议与队名映射模块：支持七大联赛泊松模型按联赛按需加载与缓存。
"""
import sys
import fetch_data
from football_predictor import PoissonModel
from titan007_data import fetch_bfdata, filter_leagues

# 七大联赛常见球队: 球探中文名 -> football-data 队名
TEAM_CN2EN = {
    # 英超 / 英冠
    "曼彻斯特联": "Man United", "曼联": "Man United",
    "曼彻斯特城": "Man City", "曼城": "Man City",
    "利物浦": "Liverpool", "阿森纳": "Arsenal", "切尔西": "Chelsea",
    "托特纳姆热刺": "Tottenham", "热刺": "Tottenham",
    "纽卡斯尔联": "Newcastle", "纽卡斯尔": "Newcastle",
    "阿斯顿维拉": "Aston Villa", "西汉姆联": "West Ham",
    "布莱顿": "Brighton", "布伦特福德": "Brentford", "伯恩茅斯": "Bournemouth",
    "富勒姆": "Fulham", "水晶宫": "Crystal Palace", "埃弗顿": "Everton",
    "狼队": "Wolves", "诺丁汉森林": "Nott'm Forest", "伊普斯维奇": "Ipswich",
    "利兹联": "Leeds", "考文垂": "Coventry", "莱斯特城": "Leicester",
    "南安普敦": "Southampton", "谢菲尔德联": "Sheffield United",
    "斯托克城": "Stoke", "诺维奇": "Norwich", "沃特福德": "Watford",
    "桑德兰": "Sunderland", "伯恩利": "Burnley", "米德尔斯堡": "Middlesbrough",
    "布莱克本": "Blackburn", "女王公园巡游者": "QPR", "普雷斯顿": "Preston",
    "谢菲尔德星期三": "Sheffield Weds", "德比郡": "Derby",
    # 西甲
    "皇家马德里": "Real Madrid", "巴塞罗那": "Barcelona", "马德里竞技": "Ath Madrid",
    "毕尔巴鄂竞技": "Ath Bilbao", "皇家社会": "Sociedad", "皇家贝蒂斯": "Betis",
    "比利亚雷亚尔": "Villarreal", "塞维利亚": "Sevilla", "瓦伦西亚": "Valencia",
    "赫罗纳": "Girona", "塞尔塔": "Celta", "奥萨苏纳": "Osasuna",
    "马洛卡": "Mallorca", "赫塔费": "Getafe", "阿拉维斯": "Alaves",
    "拉斯帕尔马斯": "Las Palmas", "巴列卡诺": "Vallecano", "西班牙人": "Espanol",
    "莱加内斯": "Leganes", "巴拉多利德": "Valladolid",
    # 德甲
    "拜仁慕尼黑": "Bayern Munich", "多特蒙德": "Dortmund", "勒沃库森": "Leverkusen",
    "RB莱比锡": "RB Leipzig", "莱比锡红牛": "RB Leipzig", "法兰克福": "Ein Frankfurt",
    "斯图加特": "Stuttgart", "弗赖堡": "Freiburg", "沃尔夫斯堡": "Wolfsburg",
    "门兴格拉德巴赫": "M'gladbach", "云达不莱梅": "Werder Bremen",
    "霍芬海姆": "Hoffenheim", "美因茨": "Mainz", "奥格斯堡": "Augsburg",
    "柏林联合": "Union Berlin", "波鸿": "Bochum", "海登海姆": "Heidenheim",
    "圣保利": "St Pauli", "荷尔斯泰因基尔": "Holstein Kiel",
    # 意甲
    "国际米兰": "Inter", "AC米兰": "Milan", "尤文图斯": "Juventus",
    "那不勒斯": "Napoli", "亚特兰大": "Atalanta", "罗马": "Roma",
    "拉齐奥": "Lazio", "佛罗伦萨": "Fiorentina", "博洛尼亚": "Bologna",
    "都灵": "Torino", "乌迪内斯": "Udinese", "热那亚": "Genoa",
    "卡利亚里": "Cagliari", "恩波利": "Empoli", "维罗纳": "Verona",
    "莱切": "Lecce", "帕尔马": "Parma", "科莫": "Como", "威尼斯": "Venezia",
    "蒙扎": "Monza",
    # 法甲
    "巴黎圣日耳曼": "Paris SG", "摩纳哥": "Monaco", "马赛": "Marseille",
    "里尔": "Lille", "里昂": "Lyon", "尼斯": "Nice", "朗斯": "Lens",
    "雷恩": "Rennes", "布雷斯特": "Brest", "兰斯": "Reims",
    "图卢兹": "Toulouse", "斯特拉斯堡": "Strasbourg", "南特": "Nantes",
    "蒙彼利埃": "Montpellier", "欧塞尔": "Auxerre", "昂热": "Angers",
    "圣埃蒂安": "St Etienne", "勒阿弗尔": "Le Havre",
    # 荷甲
    "阿贾克斯": "Ajax", "埃因霍温": "PSV Eindhoven", "费耶诺德": "Feyenoord",
    "阿尔克马尔": "AZ Alkmaar", "特温特": "Twente", "乌德勒支": "Utrecht",
    "海伦芬": "Heerenveen", "格罗宁根": "Groningen", "奈梅亨": "Nijmegen",
    "前进之鹰": "Go Ahead Eagles", "鹿特丹斯巴达": "Sparta Rotterdam",
    # 葡超
    "本菲卡": "Benfica", "波尔图": "Porto", "葡萄牙体育": "Sp Lisbon",
    "布拉加": "Sp Braga", "吉马良斯": "Guimaraes", "法马利康": "Famalicao",
    "里奥阿维": "Rio Ave", "博阿维斯塔": "Boavista", "吉尔维森特": "Gil Vicente",
}

LEAGUE_CN = {
    "英超": "E0", "英冠": "E1",
    "西甲": "SP1", "德甲": "D1", "意甲": "I1", "法甲": "F1",
    "荷甲": "N1", "葡超": "P1",
}


def load_model(code="E0", method="dc"):
    """用 football-data 近 4 赛季训练泊松模型"""
    matches = []
    for sn in fetch_data.season_codes(4):
        try:
            text = fetch_data.fetch(sn, code)
            matches += fetch_data.parse(text)
        except Exception as e:
            print(f"  训练数据 {code} {sn} 抓取失败: {e}")
    if not matches:
        raise RuntimeError(f"联赛 {code} 无可用历史训练数据")
    model = PoissonModel()
    model.train(matches, method=method)
    return model


def verdict(p_hw, line):
    """模型主胜概率 + 亚盘盘口(负=主让, 正=主受) -> 投注倾向"""
    book_home = line <= -0.25  # 主让(盘口为负)
    book_away = line >= 0.25   # 主受/客让(盘口为正)
    if p_hw >= 0.55 and book_home:
        return "倾向主胜", p_hw
    if p_hw <= 0.40 and book_away:
        return "倾向客胜", 1 - p_hw
    if p_hw >= 0.60:
        return "模型看好主胜(但盘口不配合, 谨慎)", p_hw
    if p_hw <= 0.35:
        return "模型看衰主队(但盘口不配合, 谨慎)", 1 - p_hw
    return "观望", None


def main():
    argv = sys.argv[1:]
    lg = "英超"
    if "--league" in argv:
        lg = argv[argv.index("--league") + 1]
    code = LEAGUE_CN.get(lg, "E0")
    use_dc = "--dc" in argv

    print(f"训练泊松模型({lg})...")
    model = load_model(code, "dc" if use_dc else "poisson")
    print(f"  完成: {len(model.attack)} 支球队")

    print(f"\n抓球探未来赛程, 过滤[{lg}]...")
    bf = fetch_bfdata()
    fixtures = filter_leagues(bf, [lg])
    fixtures = [m for m in fixtures if m["status"] == "0"]
    print(f"  {lg} 未来赛程 {len(fixtures)} 场\n")

    for m in fixtures:
        h = TEAM_CN2EN.get(m["home"])
        a = TEAM_CN2EN.get(m["away"])
        if not h or not a:
            continue
        try:
            probs, lh, la = model.score_probs(h, a)
        except KeyError:
            continue
        p_hw = sum(p for (x, y), p in probs.items() if x > y)
        p_dr = sum(p for (x, y), p in probs.items() if x == y)
        p_aw = sum(p for (x, y), p in probs.items() if x < y)
        try:
            line = float(m["asian_line"]) if m["asian_line"] else 0.0
        except ValueError:
            line = 0.0
        v, conf = verdict(p_hw, line)
        flag = "★" if v.startswith("倾向") else "·"
        print(f"{flag} {m['home']} vs {m['away']} | 亚盘 {m['asian_line'] or '平手'} 大小 {m['ou_line'] or '-'}")
        print(f"   模型胜平负: 主{p_hw*100:.0f}% 平{p_dr*100:.0f}% 客{p_aw*100:.0f}% "
              f"(期望进球 {lh:.2f}:{la:.2f})")
        print(f"   建议: {v}" + (f" (模型置信 {conf*100:.0f}%)" if conf else ""))


if __name__ == "__main__":
    main()
