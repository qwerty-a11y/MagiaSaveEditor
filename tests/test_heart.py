"""心魔战（GROUPBATTLE）的回归测试。

判定标准来自 offline/src/group-battle.js，不在编辑器里另造一套：

  :34  quotaDay()          按 dayTerminationTime 的时分切日 -> 每日配额日
  :65  project()           跨日重置场次 / 当日伤害 / 继承 MP
  :120 threshold()         段位取 requiredGp、勋章取 threshold 的最近下界
  :142 score()             evaluation = clamp(1000,3500,(5-dead)*500+dead*300+magia*200+doppel*300+skill*100+connect*100)
                           gp = damage * gpRate * evaluation / 1e8（先约分再乘，防溢出）
                           medal = min(70, 30 + 10*floor(gp/10000))
  :124 bossForDamage()     每击破一次换下一形态，HP = base + step*已击破数
  :138 胜负                 survive-turn-limit-v1：打满回合即胜利，不要求击杀

这里验证的是编辑器的读写与这套规则一致：界面显示的段位 / 勋章 / Boss 形态
必须与存档里的数值按引擎公式对得上，写入时也不许留下互相矛盾的组合。
"""

import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import archive as archive_mod  # noqa: E402
from magiasave.catalog import Catalog  # noqa: E402
from magiasave.errors import ValidationError  # noqa: E402
from magiasave.masters import Masters  # noqa: E402
from magiasave.model import Editor  # noqa: E402

SAMPLE = os.environ.get("MAGIA_SAMPLE", r"H:/magia_server/magia-save-chino2+-1795607830171.zip")
CATALOG = os.path.join(ROOT, "data", "event-catalog.json")


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def expect_error(label, fn, code):
    try:
        fn()
    except ValidationError as exc:
        check(label, exc.code == code, "%s (%s)" % (exc.code, exc))
        return
    except Exception as exc:  # noqa: BLE001
        check(label + "（异常类型不符）", False, "%s: %s" % (type(exc).__name__, exc))
        return
    check(label + "（没有报错）", False)


def load():
    return Editor(archive_mod.SlotArchive.load(SAMPLE), Catalog(), Masters())


def engine_gp(damage, gp_rate, evaluation):
    """group-battle.js:147-150：先约分再乘，避免超过 2^53。"""
    numerator = gp_rate * evaluation
    denominator = 100000000
    divisor = math.gcd(numerator, denominator)
    numerator //= divisor
    denominator //= divisor
    return (damage // denominator) * numerator + ((damage % denominator) * numerator) // denominator


def engine_evaluation(players, dead, magia, doppel, skill, connect):
    """group-battle.js:146。"""
    raw = (players - dead) * 500 + dead * 300 + magia * 200 + doppel * 300 + skill * 100 + connect * 100
    return max(1000, min(3500, raw))


def engine_medal(gp):
    """group-battle.js:153。"""
    return min(70, 30 + 10 * (gp // 10000))


def engine_boss(base, step, level_base, total_damage):
    """group-battle.js:126-130。"""
    def spent(n):
        return n * base + step * n * (n - 1) // 2
    low, high = 0, total_damage // base + 1
    while low + 1 < high:
        mid = (low + high) // 2
        if spent(mid) <= total_damage:
            low = mid
        else:
            high = mid
    return {"level": level_base + low,
            "maxHp": base + step * low,
            "currentHp": base + step * low - (total_damage - spent(low)),
            "defeated": low}


def main():
    with open(CATALOG, encoding="utf-8") as handle:
        catalog = json.load(handle)
    hearts = [row for row in catalog["events"]
              if row.get("family") == "group-battle" and row.get("battle")]
    # 数据包一共 26 个 GROUPBATTLE 小节：24 期来自 group-battle-periods.json，
    # 2036 / 2039 各自一份独立数据文件（policy 不同但游戏照样开启）。
    check("事件目录收录全部心魔战期", len(hearts) == 26, "%d 期" % len(hearts))
    all_hearts = {row["eventId"] for row in catalog["events"]
                  if row.get("family") == "group-battle"}
    check("26 期全部有战斗规则", all_hearts == {row["eventId"] for row in hearts},
          str(sorted(all_hearts - {row["eventId"] for row in hearts})))
    for standalone in (2036, 2039):
        row = [x for x in hearts if x["eventId"] == standalone]
        check("独立数据的期 %d 已收录" % standalone, len(row) == 1)
        check("期 %d 有战斗关卡" % standalone, len(row[0]["quests"]) >= 1)
        check("期 %d 有段位阶梯" % standalone, len(row[0]["battle"]["gradeLadder"]) == 15)
        check("期 %d Boss 数值来自数据包" % standalone,
              row[0]["battle"]["bossHp"] > 0
              and row[0]["battle"]["bossHpIncrement"] > 0,
              "%s / %s" % (row[0]["battle"]["bossHp"], row[0]["battle"]["bossHpIncrement"]))

    entry = [row for row in hearts if row["eventId"] == 2001][0]
    battle = entry["battle"]
    check("回合上限取自 limitedTurn", battle["limitTurn"] == 6)
    check("每日场次取自 maxBattleCount", battle["dailyBattles"] == 3)
    check("重置时间取自 dayTerminationTime", battle["resetTime"] == 1600)
    check("Boss HP 曲线取自 bossHpIncrement", battle["bossHpIncrement"] == 20000)
    check("段位阶梯 15 档", len(battle["gradeLadder"]) == 15)
    check("段位阶梯按 GP 升序",
          [x["gp"] for x in battle["gradeLadder"]]
          == sorted(x["gp"] for x in battle["gradeLadder"]))
    check("勋章 5 档", [x["emblem"] for x in battle["emblemLadder"]]
          == ["C", "B", "A", "S", "SS"])

    editor = load()
    state = editor.heart_state()
    check("能读到已参加的期", len(state["joined"]) >= 1, "%d 期" % len(state["joined"]))

    # 逐期核对：界面显示的段位 / 勋章 / Boss 形态必须能被引擎公式复算
    for row in state["rows"]:
        if not row["joined"]:
            continue
        member = row["member"]
        b = row["battle"]
        want_grade = None
        for step in b["gradeLadder"]:
            if member["totalGp"] >= step["gp"]:
                want_grade = step["grade"]
        check("期 %d 段位与 GP 一致" % row["eventId"],
              row["grade"] == want_grade,
              "%s vs %s" % (row["grade"], want_grade))
        want_emblem = None
        for step in b["emblemLadder"]:
            if member["maxDailyDamage"] >= step["damage"]:
                want_emblem = step["emblem"]
        check("期 %d 勋章与单日伤害一致" % row["eventId"],
              row["emblem"] == want_emblem,
              "%s vs %s" % (row["emblem"], want_emblem))
        want_boss = engine_boss(b["bossHp"], b["bossHpIncrement"],
                                b["bossLevel"], member["totalDamage"])
        check("期 %d Boss 形态与累计伤害一致" % row["eventId"],
              (row["boss"]["level"], row["boss"]["maxHp"], row["boss"]["currentHp"])
              == (want_boss["level"], want_boss["maxHp"], want_boss["currentHp"]),
              "%s vs %s" % (row["boss"], want_boss))
        check("期 %d 档位值落在阶梯内" % row["eventId"],
              row["grade"] in [x["grade"] for x in b["gradeLadder"]])

    # GP 公式：用存档里真实的战斗凭证回算，必须与存的 gp 一致
    raw_profile = archive_mod.SlotArchive.load(SAMPLE).profile
    holder = raw_profile.get("groupBattle") or {}
    receipts = holder.get("receipts") or []
    checked = 0
    for receipt in receipts:
        key = json.loads(receipt["key"])
        history = [row for row in holder.get("history") or []
                   if row.get("userQuestBattleResultId") == receipt["id"]]
        if not history:
            continue
        row = history[0]
        players = len(key.get("playerList") or [])
        evaluation = engine_evaluation(players, key.get("deadNum") or 0,
                                       key.get("magiaNum") or 0,
                                       key.get("doppelNum") or 0,
                                       key.get("skillNum") or 0,
                                       key.get("connectNum") or 0)
        check("凭证 %s 的评价系数" % receipt["id"],
              evaluation == row["evaluationBonusRate"],
              "%d vs %d" % (evaluation, row["evaluationBonusRate"]))
        gp = engine_gp(row["damage"], row["gpRate"], evaluation)
        check("凭证 %s 的 GP" % receipt["id"], gp == row["gp"],
              "%d vs %d" % (gp, row["gp"]))
        check("凭证 %s 的勋章" % receipt["id"],
              engine_medal(row["gp"]) == row["medal"],
              "%d vs %d" % (engine_medal(row["gp"]), row["medal"]))
        checked += 1
    check("至少回算了一条战斗凭证", checked >= 1, "%d 条" % checked)

    # 写入：改 GP 必须连带重算段位
    editor = load()
    before = editor.heart_state()["joined"][0]
    outcome = editor.apply([{"op": "heart.set", "eventId": before["eventId"],
                             "totalGp": 2600000}], force=False)
    check("heart.set 落到 groupBattle 路径",
          any("groupBattle" in path for path in outcome["changed"]),
          str(outcome["changed"]))
    after = [row for row in editor.heart_state()["joined"]
             if row["eventId"] == before["eventId"]][0]
    check("段位随 GP 重算", after["grade"] == "S1", after["grade"])
    check("段位是引擎公式的结果", after["grade"] == "S1"
          and before["grade"] == "D2", "%s -> %s" % (before["grade"], after["grade"]))

    # 写入：改单日最高伤害必须连带重算勋章，并同步 dailyDamage
    editor = load()
    target = editor.heart_state()["joined"][0]
    editor.apply([{"op": "heart.set", "eventId": target["eventId"],
                   "maxDailyDamage": 25000000}], force=False)
    after = [row for row in editor.heart_state()["joined"]
             if row["eventId"] == target["eventId"]][0]
    check("勋章随单日伤害重算", after["emblem"] == "S", after["emblem"])
    check("当日伤害与最高单日伤害同步",
          after["dailyDamage"] == after["member"]["maxDailyDamage"],
          "%s vs %s" % (after["dailyDamage"], after["member"]["maxDailyDamage"]))

    # 拒绝写入的路径：引擎不接受的字段一个都不能进
    editor = load()
    target = editor.heart_state()["joined"][0]
    for field in ("grade", "maxEmblem", "quotaDay", "history", "receipts",
                  "groupId", "userId", "member"):
        expect_error("拒绝写 %s" % field,
                     lambda f=field: editor.apply(
                         [{"op": "heart.set", "eventId": target["eventId"], f: 1}],
                         force=False),
                     "invalid_argument")

    # 未参加的期不能伪造 membership
    editor = load()
    joined_ids = {row["eventId"] for row in editor.heart_state()["joined"]}
    missing = [row for row in editor.heart_state()["rows"]
               if not row["joined"] and row["eventId"] not in joined_ids]
    check("存在未参加的期", len(missing) >= 1, "%d 期" % len(missing))
    expect_error("未参加的期拒绝写入",
                 lambda: editor.apply([{"op": "heart.set",
                                        "eventId": missing[0]["eventId"],
                                        "totalGp": 1000}], force=False),
                 "path_missing")

    # 详情页把心魔战单独挂一块，且心魔战期不该出现「没有独立状态字段」
    editor = load()
    detail = editor.event_detail("group-battle:2001")
    check("详情页带 heart 块", "heart" in detail)
    check("heart 块带战斗规则", detail["heart"]["battle"]["limitTurn"] == 6)
    check("heart 块带 Boss 形态", detail["heart"]["boss"]["level"] >= 1)
    other = editor.event_detail("group-battle:2003")
    check("未参加的期 joined=False", other["heart"]["joined"] is False)

    # 存档往返：写入后段位/勋章/GP 都能被引擎读回
    work = os.path.join(ROOT, "_work")
    os.makedirs(work, exist_ok=True)
    out = os.path.join(work, "heart-roundtrip.zip")
    editor = load()
    target = editor.heart_state()["joined"][0]
    editor.apply([{"op": "heart.set", "eventId": target["eventId"],
                   "totalGp": 4000000, "maxDailyDamage": 30000000}], force=False)
    editor.save(out)
    reloaded = Editor(archive_mod.SlotArchive.load(out), Catalog(), Masters())
    row = [r for r in reloaded.heart_state()["joined"]
           if r["eventId"] == target["eventId"]][0]
    check("往返后 GP 保留", row["member"]["totalGp"] == 4000000, str(row["member"]["totalGp"]))
    check("往返后段位是 S3", row["grade"] == "S3", row["grade"])
    check("往返后勋章是 SS", row["emblem"] == "SS", row["emblem"])

    print()
    print("心魔战 全部通过")


if __name__ == "__main__":
    main()
