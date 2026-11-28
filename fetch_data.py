# -*- coding: utf-8 -*-
"""
下载各联赛历史赛果 → 输出 predictor 用的 CSV。
数据源: football-data.co.uk 公开赛果 CSV, 免费、无需 API key。

用法:
    python fetch_data.py                            # 默认: 七大联赛 x 最新4个赛季
    python fetch_data.py --leagues 英超 西甲          # 只下指定联赛
    python fetch_data.py --seasons 2627 2526 2425    # 指定赛季(两位赛季码)
    python fetch_data.py --leagues 英超 --seasons 2627 2526 2425 2324

输出: all_matches.csv, 四列: 主队,客队,主队进球,客队进球
"""
import csv
import io
import sys
import time
import urllib.request
from datetime import datetime

LEAGUES = {
    "英超": "E0", "英冠": "E1", "英甲": "E2", "英乙": "E3",
    "西甲": "SP1", "西乙": "SP2",
    "德甲": "D1", "德乙": "D2",
    "意甲": "I1", "意乙": "I2",
    "法甲": "F1", "法乙": "F2",
    "荷甲": "N1", "葡超": "P1", "苏超": "SC0", "比甲": "B1",
    "土超": "T1", "希超": "G1", "俄超": "R1", "丹超": "DK1",
}

# 默认抓取: 七大联赛
DEFAULT_LEAGUES = ["英超", "西甲", "德甲", "意甲", "法甲", "荷甲", "葡超"]

BASE = "https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"

REQUEST_DELAY = 0.6   # 请求间隔(秒), 避免触发限流
MAX_RETRIES = 3       # 单请求最大重试次数


def season_codes(n=4):
    """动态生成最近 n 个赛季码(如 2627, 2526, 2425, 2324)"""
    now = datetime.now()
    y = now.year
    if now.month < 8:  # 8 月前仍属上一赛季
        y -= 1
    return [f"{str(y - i)[-2:]}{str(y - i + 1)[-2:]}" for i in range(n)]


def fetch(season, code, retries=MAX_RETRIES):
    """下载单个联赛单个赛季, 带重试与退避"""
    url = BASE.format(season=season, code=code)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    last_err = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
            for enc in ("utf-8-sig", "latin-1"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode("latin-1", errors="replace")
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))  # 指数退避
    raise last_err


def parse(text):
    matches = []
    for row in csv.DictReader(io.StringIO(text)):
        home = (row.get("HomeTeam") or "").strip()
        away = (row.get("AwayTeam") or "").strip()
        fthg = row.get("FTHG") or ""
        ftag = row.get("FTAG") or ""
        if not home or not away:
            continue
        try:
            hg, ag = int(fthg), int(ftag)
        except (ValueError, TypeError):
            continue
        matches.append((home, away, hg, ag))
    return matches


def main():
    args = sys.argv[1:]
    leagues = DEFAULT_LEAGUES
    seasons = season_codes(4)

    if "--leagues" in args:
        i = args.index("--leagues")
        picked = []
        for a in args[i + 1:]:
            if a.startswith("--"):
                break
            picked.append(a)
        leagues = picked or leagues
    if "--seasons" in args:
        i = args.index("--seasons")
        picked = []
        for a in args[i + 1:]:
            if a.startswith("--"):
                break
            picked.append(a)
        seasons = picked or seasons

    out = []
    for lg in leagues:
        code = LEAGUES.get(lg)
        if not code:
            print(f"跳过未知联赛: {lg}")
            continue
        for sn in seasons:
            try:
                text = fetch(sn, code)
                ms = parse(text)
                out.extend(ms)
                print(f"  {lg} {sn}: {len(ms)} 场")
            except Exception as e:
                print(f"  {lg} {sn}: 失败 {e}")
            time.sleep(REQUEST_DELAY)  # 请求间隔

    path = "all_matches.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["主队", "客队", "主队进球", "客队进球"])
        for m in out:
            w.writerow(m)
    print(f"\n共 {len(out)} 场, 已写入 {path}")


if __name__ == "__main__":
    main()
