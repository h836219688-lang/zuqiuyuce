# -*- coding: utf-8 -*-
"""
足球盘口预测 —— 泊松模型 + 亚盘/大小球结算引擎

用历史比分估计攻击力/防守力/主场优势，生成完整比分分布，
再精确结算任意亚盘盘口(含平半/半一等半盘)和大小球盘口(含2.25/2.75等)。

用法：
    python football_predictor.py                        # 内置数据跑一场演示
    python football_predictor.py 主队 客队               # 预测指定比赛, 输出常用盘口表
    python football_predictor.py 主队 客队 --ah 0.75 --ah-odds 0.90
        # 亚盘: 主队让 0.75(半一), 上盘水位 0.90, 输出详细结算 + EV
    python football_predictor.py 主队 客队 --ou 2.75 --ou-odds 0.95
        # 大小球: 盘口 2.75(2.5/3), 大球水位 0.95
    python football_predictor.py --csv 数据.csv 主队 客队 --ah 0.5

水位 = 净赔率: 赢盘赚"水位", 输盘亏 1 本金, 走盘退本金。示例 0.90 即赢赚0.90。

CSV 格式(四列): 主队,客队,主队进球,客队进球
"""
import csv
import math
import sys
from collections import defaultdict

SAMPLE_MATCHES = [
    ("曼城", "阿森纳", 2, 1), ("曼城", "利物浦", 1, 1), ("曼城", "切尔西", 3, 0),
    ("曼城", "热刺", 2, 0), ("曼城", "曼联", 3, 1), ("曼城", "纽卡斯尔", 2, 0),
    ("阿森纳", "曼城", 1, 2), ("阿森纳", "利物浦", 2, 2), ("阿森纳", "切尔西", 2, 0),
    ("阿森纳", "热刺", 3, 1), ("阿森纳", "曼联", 2, 1), ("阿森纳", "纽卡斯尔", 1, 0),
    ("利物浦", "曼城", 2, 2), ("利物浦", "阿森纳", 1, 1), ("利物浦", "切尔西", 2, 0),
    ("利物浦", "热刺", 3, 0), ("利物浦", "曼联", 2, 0), ("利物浦", "纽卡斯尔", 2, 1),
    ("切尔西", "曼城", 0, 2), ("切尔西", "阿森纳", 1, 2), ("切尔西", "利物浦", 1, 3),
    ("切尔西", "热刺", 2, 1), ("切尔西", "曼联", 1, 1), ("切尔西", "纽卡斯尔", 2, 0),
    ("热刺", "曼城", 0, 3), ("热刺", "阿森纳", 1, 2), ("热刺", "利物浦", 0, 2),
    ("热刺", "切尔西", 1, 1), ("热刺", "曼联", 2, 2), ("热刺", "纽卡斯尔", 1, 0),
    ("曼联", "曼城", 0, 2), ("曼联", "阿森纳", 1, 1), ("曼联", "利物浦", 0, 2),
    ("曼联", "切尔西", 1, 1), ("曼联", "热刺", 2, 1), ("曼联", "纽卡斯尔", 2, 0),
    ("纽卡斯尔", "曼城", 0, 2), ("纽卡斯尔", "阿森纳", 0, 1), ("纽卡斯尔", "利物浦", 0, 1),
    ("纽卡斯尔", "切尔西", 1, 1), ("纽卡斯尔", "热刺", 1, 1), ("纽卡斯尔", "曼联", 0, 1),
]


class PoissonModel:
    def __init__(self):
        self.attack = {}
        self.defence = {}
        self.home_adv = 1.25
        self.method = "poisson"
        self.rho = 0.0

    def train(self, matches, method="poisson", iterations=200, smoothing=0.3):
        """method: 'poisson' 双泊松 | 'dc' Dixon-Coles(低分平局修正)"""
        self.method = method
        if method == "dc":
            self._train_dc(matches, iterations, smoothing)
        else:
            self._train_poisson(matches, iterations, smoothing)

    def _train_poisson(self, matches, iterations=200, smoothing=0.3):
        teams = set()
        for h, a, hg, ag in matches:
            teams.add(h)
            teams.add(a)
        for t in teams:
            self.attack[t] = 1.0
            self.defence[t] = 1.0

        total_h = sum(hg for _, _, hg, _ in matches)
        total_a = sum(ag for _, _, _, ag in matches)
        if total_h > 0 and total_a > 0:
            self.home_adv = (total_h / len(matches)) / (total_a / len(matches))
            self.home_adv = max(0.8, min(2.0, self.home_adv))

        for _ in range(iterations):
            # 攻击力: 用全部进球(主+客)。主场进球 = att[t]*def[opp]*home_adv, 客场进球 = att[t]*def[opp]
            att_goals = defaultdict(float)
            att_exp = defaultdict(float)
            for h, a, hg, ag in matches:
                att_goals[h] += hg
                att_exp[h] += self.defence[a] * self.home_adv
                att_goals[a] += ag
                att_exp[a] += self.defence[h]
            for t in teams:
                if att_exp[t] > 0:
                    self.attack[t] = (att_goals[t] + smoothing) / att_exp[t]

            # 归一化攻击力(平均=1)，防止尺度漂移发散
            avg = sum(self.attack.values()) / len(teams)
            if avg > 0:
                for t in teams:
                    self.attack[t] /= avg

            # 防守力: 用全部失球(主+客)。主场失球 = att[opp]*def[t], 客场失球 = att[opp]*def[t]*home_adv
            def_goals = defaultdict(float)
            def_exp = defaultdict(float)
            for h, a, hg, ag in matches:
                def_goals[h] += ag
                def_exp[h] += self.attack[a]
                def_goals[a] += hg
                def_exp[a] += self.attack[h] * self.home_adv
            for t in teams:
                if def_exp[t] > 0:
                    self.defence[t] = (def_goals[t] + smoothing) / def_exp[t]

    def _train_dc(self, matches, iterations=200, smoothing=0.3):
        """Dixon-Coles: 先用双泊松估 attack/defence/home_adv, 再牛顿法估低分相关性 rho"""
        self._train_poisson(matches, iterations, smoothing)
        self.rho = self._estimate_rho(matches)

    def _estimate_rho(self, matches, steps=60, lo=-0.3, hi=0.3):
        """固定 lambda, 牛顿法最大化 rho 的对数似然。
        rho 修正低分结果的关联: 独立泊松会低估/高估 0:0/1:0/0:1/1:1。
        允许为负(现代足球数据常见), 有效范围由 tau>0 约束, 这里保守取 [-0.3, 0.3]。"""
        rho = 0.05
        for _ in range(steps):
            d1 = d2 = 0.0
            for h, a, hg, ag in matches:
                lh = self.attack[h] * self.defence[a] * self.home_adv
                la = self.attack[a] * self.defence[h]
                if hg == 0 and ag == 0:
                    d = 1 - lh * la * rho
                    d1 += -lh * la / d
                    d2 += -(lh * la) ** 2 / d ** 2
                elif hg == 0 and ag == 1:
                    d = 1 + lh * rho
                    d1 += lh / d
                    d2 += -lh ** 2 / d ** 2
                elif hg == 1 and ag == 0:
                    d = 1 + la * rho
                    d1 += la / d
                    d2 += -la ** 2 / d ** 2
                elif hg == 1 and ag == 1:
                    d = 1 - rho
                    d1 += -1 / d
                    d2 += -1 / d ** 2
            if abs(d2) < 1e-12:
                break
            rho -= d1 / d2
            if rho < lo:
                rho = lo
            elif rho > hi:
                rho = hi
        return rho

    @staticmethod
    def _tau(hg, ag, lh, la, rho):
        """Dixon-Coles 修正因子, 只作用于低分结果; 防御性保证为正"""
        if hg == 0 and ag == 0:
            return max(1e-9, 1 - lh * la * rho)
        if hg == 0 and ag == 1:
            return max(1e-9, 1 + lh * rho)
        if hg == 1 and ag == 0:
            return max(1e-9, 1 + la * rho)
        if hg == 1 and ag == 1:
            return max(1e-9, 1 - rho)
        return 1.0

    def _lambda(self, home, away):
        lh = self.attack[home] * self.defence[away] * self.home_adv
        la = self.attack[away] * self.defence[home]
        return lh, la

    def score_probs(self, home, away, max_goals=10):
        """返回 {(hg, ag): 概率}"""
        if home not in self.attack or away not in self.attack:
            raise KeyError(f"训练数据里没有 {home} 或 {away}")
        lh, la = self._lambda(home, away)

        def pois(k, lam):
            return math.exp(-lam) * lam ** k / math.factorial(k)

        probs = {}
        for hg in range(max_goals + 1):
            for ag in range(max_goals + 1):
                p = pois(hg, lh) * pois(ag, la)
                if self.method == "dc":
                    p *= self._tau(hg, ag, lh, la, self.rho)
                probs[(hg, ag)] = p
        # Dixon-Coles 修正后归一化, 保证概率和为 1
        if self.method == "dc":
            total = sum(probs.values())
            if total > 0:
                for k in probs:
                    probs[k] /= total
        return probs, lh, la


# ---------- 盘口结算引擎 ----------

def split_line(line):
    """把盘口拆成整数盘/半球盘的组合(处理平半、半一等)。返回 [(子盘口, 权重)]"""
    s = -1 if line < 0 else 1
    a = abs(line)
    n = int(math.floor(a + 1e-9))
    frac = a - n
    if frac < 1e-9:
        return [(line, 1.0)]
    if abs(frac - 0.25) < 1e-9:
        return [(s * n, 0.5), (s * (n + 0.5), 0.5)]
    if abs(frac - 0.5) < 1e-9:
        return [(s * (n + 0.5), 1.0)]
    if abs(frac - 0.75) < 1e-9:
        return [(s * (n + 0.5), 0.5), (s * (n + 1.0), 0.5)]
    return [(line, 1.0)]


def settle(probs, x_of, line):
    """按比分分布结算某个盘口。x_of(score) 给出关键值。
    押"上/大"方, 返回五类概率: 全赢/半赢/走盘/半输/全输"""
    subs = split_line(line)
    res = {"full_win": 0.0, "half_win": 0.0, "push": 0.0,
           "half_loss": 0.0, "full_loss": 0.0}
    for score, p in probs.items():
        x = x_of(score)
        outcome = 0.0
        for sub, w in subs:
            m = x - sub
            r = 1.0 if m > 0 else (-1.0 if m < 0 else 0.0)
            outcome += w * r
        if outcome > 0.999:
            res["full_win"] += p
        elif outcome < -0.999:
            res["full_loss"] += p
        elif abs(outcome) < 0.001:
            res["push"] += p
        elif outcome > 0:
            res["half_win"] += p
        else:
            res["half_loss"] += p
    return res


def win_rate(res):
    """等效赢盘率 = 全赢 + 0.5*半赢(半盘折算成全盘口径)"""
    return res["full_win"] + 0.5 * res["half_win"]


def ev_of(res, odds):
    """期望值 EV(每押 1 元本金)。odds 为净赔率(水位): 赢赚 odds, 输亏 1"""
    return (res["full_win"] * odds
            + res["half_win"] * odds / 2
            + res["half_loss"] * (-0.5)
            + res["full_loss"] * (-1.0))


# ---------- 盘口名 ----------

def ah_name(line):
    if abs(line) < 1e-9:
        return "平手"
    side = "主让" if line > 0 else "主受"
    a = abs(line)
    names = {0.25: "平半(0/0.5)", 0.5: "半球", 0.75: "半一(0.5/1)", 1.0: "一球",
             1.25: "一球球半(1/1.5)", 1.5: "球半", 1.75: "球半两球(1.5/2)",
             2.0: "两球", 2.25: "两球两球半(2/2.5)", 2.5: "两球半"}
    return side + names.get(a, str(a))


def ou_name(line):
    a = abs(line)
    names = {2.0: "2球", 2.25: "2/2.5", 2.5: "2.5", 2.75: "2.5/3", 3.0: "3球",
             3.25: "3/3.5", 3.5: "3.5"}
    return names.get(a, str(a))


# ---------- 数据加载 ----------

def load_csv(path):
    matches = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.reader(f):
            if len(row) < 4:
                continue
            try:
                hg, ag = int(row[2]), int(row[3])
            except ValueError:
                continue
            matches.append((row[0].strip(), row[1].strip(), hg, ag))
    return matches


def fmt_pct(x):
    return f"{x * 100:.1f}%"


def main():
    argv = sys.argv[1:]
    csv_idx = argv.index("--csv") if "--csv" in argv else -1
    matches = SAMPLE_MATCHES
    src = "内置示例数据"
    if csv_idx >= 0:
        path = argv[csv_idx + 1]
        matches = load_csv(path)
        src = f"CSV: {path}"

    # 位置参数 = 主队 客队
    pos = [a for a in argv if not a.startswith("--")]
    if csv_idx >= 0:
        pos = [a for a in argv[:csv_idx] + argv[csv_idx + 2:]
               if not a.startswith("--")]

    use_dc = "--dc" in argv
    model = PoissonModel()
    model.train(matches, method="dc" if use_dc else "poisson")

    if len(pos) >= 2:
        h, a = pos[0], pos[1]
    else:
        h, a = "曼城", "阿森纳"

    model_name = "Dixon-Coles" if model.method == "dc" else "双泊松"
    rho_str = f" | rho={model.rho:.3f}" if model.method == "dc" else ""
    print(f"数据来源: {src}  ({len(matches)} 场) | 模型: {model_name}{rho_str} | 主场优势系数: {model.home_adv:.2f}")
    probs, lh, la = model.score_probs(h, a)

    print(f"\n========== {h} vs {a} ==========")
    print(f"期望进球: {h} {lh:.2f}  :  {la:.2f} {a}")

    # 胜平负
    hw = sum(p for (hg, ag), p in probs.items() if hg > ag)
    dr = sum(p for (hg, ag), p in probs.items() if hg == ag)
    aw = sum(p for (hg, ag), p in probs.items() if hg < ag)
    print(f"胜平负: 主 {fmt_pct(hw)}  平 {fmt_pct(dr)}  客 {fmt_pct(aw)}")

    # 判断是否指定了盘口
    ah_line = None
    ou_line = None
    ah_odds = ou_odds = None
    for i, a in enumerate(argv):
        if a == "--ah":
            ah_line = float(argv[i + 1])
        elif a == "--ah-odds":
            ah_odds = float(argv[i + 1])
        elif a == "--ou":
            ou_line = float(argv[i + 1])
        elif a == "--ou-odds":
            ou_odds = float(argv[i + 1])

    if ah_line is not None:
        res = settle(probs, lambda s: s[0] - s[1], ah_line)  # 关键值=比分差(主队视角)
        print(f"\n----- 亚盘 {ah_name(ah_line)} (上盘={h}) -----")
        print(f"全赢 {fmt_pct(res['full_win'])}  半赢 {fmt_pct(res['half_win'])}  "
              f"走盘 {fmt_pct(res['push'])}  半输 {fmt_pct(res['half_loss'])}  全输 {fmt_pct(res['full_loss'])}")
        print(f"等效赢盘率: {fmt_pct(win_rate(res))}")
        if ah_odds is not None:
            ev = ev_of(res, ah_odds)
            print(f"水位 {ah_odds:.2f} → EV(每1元): {ev:+.3f}  "
                  f"({'有肉' if ev > 0 else '负期望,别碰'})")

    if ou_line is not None:
        res = settle(probs, lambda s: s[0] + s[1], ou_line)  # 关键值=总进球
        print(f"\n----- 大小球 {ou_name(ou_line)} (押大) -----")
        print(f"全赢 {fmt_pct(res['full_win'])}  半赢 {fmt_pct(res['half_win'])}  "
              f"走盘 {fmt_pct(res['push'])}  半输 {fmt_pct(res['half_loss'])}  全输 {fmt_pct(res['full_loss'])}")
        print(f"大球等效胜率: {fmt_pct(win_rate(res))}")
        if ou_odds is not None:
            ev = ev_of(res, ou_odds)
            print(f"水位 {ou_odds:.2f} → EV(每1元): {ev:+.3f}  "
                  f"({'有肉' if ev > 0 else '负期望,别碰'})")

    # 没指定盘口时输出常用盘口总览表
    if ah_line is None and ou_line is None:
        REF = 0.90  # 基准水位, 用于横向比较哪个盘口有肉
        print(f"\n----- 大小球盘口表 (押大 | 参考水位 {REF}) -----")
        print(f"  {'盘口':<8} {'大球胜率':<10} {'走盘':<10} {'EV/1元':<10}")
        for line in [2.0, 2.25, 2.5, 2.75, 3.0, 3.25, 3.5]:
            res = settle(probs, lambda s: s[0] + s[1], line)
            ev = ev_of(res, REF)
            flag = " ←有肉" if ev > 0 else ""
            print(f"  {ou_name(line):<8} {fmt_pct(win_rate(res)):<10} "
                  f"{fmt_pct(res['push']):<10} {ev:+.3f}{flag}")

        print(f"\n----- 亚盘盘口表 (上盘={h} | 参考水位 {REF}) -----")
        print(f"  {'盘口':<22} {'上盘胜率':<10} {'走盘':<10} {'EV/1元':<10}")
        for line in [-1.5, -1.25, -1.0, -0.75, -0.5, -0.25, 0.0,
                     0.25, 0.5, 0.75, 1.0, 1.25, 1.5]:
            res = settle(probs, lambda s: s[0] - s[1], line)
            ev = ev_of(res, REF)
            flag = " ←有肉" if ev > 0 else ""
            print(f"  {ah_name(line):<22} {fmt_pct(win_rate(res)):<10} "
                  f"{fmt_pct(res['push']):<10} {ev:+.3f}{flag}")


if __name__ == "__main__":
    main()
