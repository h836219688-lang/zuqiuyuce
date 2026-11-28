# -*- coding: utf-8 -*-
"""
投注建议: 模型胜平负概率 vs 球探真实盘口, 给"价值注倾向"。
诚实边界: 只基于模型唯一有微弱优势的胜平负维度(Brier 0.21),
大小球/亚盘以庄家盘口为准, 模型不预测这两个。

逻辑:
  1. 泊松模型(football-data 历史训练)算胜平负概率
  2. 球探未来赛程的亚盘盘口 = 庄家对强弱的方向判断
  3. 模型概率与盘口方向一致 且 概率足够高 → 倾向该方向; 否则观望

用法: python betting_advice.py [--league 英超] [--dc]
"""
import sys

import fetch_data
from football_predictor import PoissonModel
from titan007_data import fetch_bfdata, filter_leagues

# 英格兰球队: 球探中文名 -> football-data 英文名
TEAM_CN2EN = {
    "曼彻斯特联": "Man United", "曼彻斯特城": "Man City", "利物浦": "Liverpool",
    "阿森纳": "Arsenal", "切尔西": "Chelsea", "托特纳姆热刺": "Tottenham",
    "纽卡斯尔联": "Newcastle", "阿斯顿维拉": "Aston Villa", "西汉姆联": "West Ham",
    "布莱顿": "Brighton", "布伦特福德": "Brentford", "伯恩茅斯": "Bournemouth",
    "富勒姆": "Fulham", "水晶宫": "Crystal Palace", "埃弗顿": "Everton",
    "狼队": "Wolves", "诺丁汉森林": "Nott'm Forest", "伊普斯维奇": "Ipswich",
    "利兹联": "Leeds", "考文垂": "Coventry", "莱斯特城": "Leicester",
    "南安普敦": "Southampton", "谢菲尔德联": "Sheffield United",
    "斯托克城": "Stoke", "诺维奇": "Norwich", "沃特福德": "Watford",
    "桑德兰": "Sunderland", "伯恩利": "Burnley", "米德尔斯堡": "Middlesbrough",
    "布莱克本": "Blackburn", "女王公园巡游者": "QPR", "普雷斯顿": "Preston",
    "谢菲尔德星期三": "Sheffield Weds", "德比郡": "Derby",
}

LEAGUE_CN = {"英超": "E0", "英冠": "E1"}


def load_model(code="E0", method="dc"):
    """用 football-data 近 4 赛季训练泊松模型"""
    matches = []
    for sn in fetch_data.season_codes(4):
        try:
            text = fetch_data.fetch(sn, code)
            matches += fetch_data.parse(text)
        except Exception as e:
            print(f"  训练数据 {sn} 抓取失败: {e}")
    model = PoissonModel()
    model.train(matches, method=method)
    return model


def verdict(p_hw, line):
    """模型主胜概率 + 亚盘盘口(主让为正) -> 投注倾向"""
    # 庄家方向: line>=0.5 看好主队, line<=-0.5 看好客队, 之间算中性
    book_home = line >= 0.25
    book_away = line <= -0.25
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
    fixtures = [m for m in fixtures if m["status"] == "0"]  # 未开赛
    print(f"  {lg} 未来赛程 {len(fixtures)} 场\n")

    print("=" * 70)
    print(f"投注建议 ({lg} 未来赛程 | 仅胜平负参考, 不保证赢)")
    print("=" * 70)
    cnt = 0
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
        cnt += 1
    if cnt == 0:
        print("  无可用对阵(队名映射不足), 或该联赛近期无赛程")


if __name__ == "__main__":
    main()
