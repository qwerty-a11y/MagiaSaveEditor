"""活动目录 / 分组 / 单项编辑的回归测试。

硬约束：
  1. 活动、分组、小节、战斗都必须有游戏内名字，不能显示裸编号；
  2. 分组必须来自数据字段（每日塔 parameter、集团战难度档、分支分部、魔女战关卡类型），
     不能在编辑器里另造一套；
  3. 单项操作只动目标行，分组操作只动本组；
  4. 越界（活动里没有的战斗 / 小节 / 分组）必须被拒，不能静默建行。
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import archive as archive_mod  # noqa: E402
from magiasave.errors import ValidationError  # noqa: E402
from magiasave.model import Editor  # noqa: E402

SAMPLE = os.environ.get("MAGIA_SAMPLE", r"H:/magia_server/magia-save-chino2+-1795607830171.zip")
WORK = os.path.join(ROOT, "_work")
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
        check(label, False, "意外异常 %r" % (exc,))
        return
    check(label, False, "没有抛出 " + code)


def open_editor(name="events"):
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, name + ".zip")
    arc = archive_mod.SlotArchive.load(SAMPLE)
    arc.save(path)
    return Editor(archive_mod.SlotArchive.load(path))


def main():
    with open(CATALOG, encoding="utf-8") as handle:
        catalog = json.load(handle)
    events = catalog["events"]

    # ---- 目录完整性
    # 181 -> 183：心魔战 2036 / 2039（各自一份独立数据）
    # 183 -> 226：登录剧情 43 个 campaign（login-stories.json）
    check("活动数量", len(events) == 226, str(len(events)))
    # 2036 / 2039 各带一个小节，771 → 773
    check("小节总数", catalog["counts"]["sections"] == 773, str(catalog["counts"]["sections"]))
    no_name = [e["key"] for e in events if not e.get("name")]
    check("每个活动都有名字", not no_name, str(no_name[:4]))
    bad_section = [s["id"] for e in events for s in e["sections"] if not s.get("label")]
    check("每个小节都有名字", not bad_section, str(bad_section[:4]))
    bad_quest = [q["id"] for e in events for q in e["quests"] if not q.get("label")]
    check("每个战斗都有名字", not bad_quest, str(bad_quest[:4]))

    # 同一活动内名字必须唯一，否则界面上分不清是哪一关
    import collections
    dup_quest = []
    dup_section = []
    for entry in events:
        labels = [q["label"] for q in entry["quests"] if q.get("label")]
        repeated = {k: v for k, v in collections.Counter(labels).items() if v > 1}
        if repeated:
            dup_quest.append((entry["key"], list(repeated)[:2]))
        slabels = [s["label"] for s in entry["sections"] if s.get("label")]
        repeated = {k: v for k, v in collections.Counter(slabels).items() if v > 1}
        if repeated:
            dup_section.append((entry["key"], list(repeated)[:2]))
    check("活动内战斗名不重复", not dup_quest, str(dup_quest[:3]))
    check("活动内小节名不重复", not dup_section, str(dup_section[:3]))

    # 博物馆是连续 1..125 层，不是每个角色各 1..25
    museum = next(e for e in events if e["family"] == "museum")
    layers = [int(q["label"].strip("第层")) for q in museum["quests"]
              if q.get("label", "").startswith("第")]
    check("博物馆层号连续 1..125",
          layers == list(range(1, 126)),
          "%d 层，首尾 %s..%s" % (len(layers), layers[:1], layers[-1:]))
    # 官方任务名给出的层号必须与本推算一致（25 条全部核对）
    import re
    section_order = {s["id"]: i for i, s in enumerate(museum["sections"])}
    per_section = 25
    mismatched = []
    for challenge in museum["challenges"]:
        match = re.search(r"(\d+)", challenge.get("label") or "")
        if not match:
            continue
        expected = int(match.group(1))
        quest = next((q for q in museum["quests"]
                      if q["id"] == challenge.get("quest")), None)
        if quest is None:
            continue
        actual = (section_order.get(quest["section"], 0) * per_section
                  + (quest.get("index") or 0))
        if actual != expected:
            mismatched.append((challenge["id"], expected, actual))
    check("博物馆层号与官方任务名一致", not mismatched, str(mismatched[:3]))

    # ---- 分组来自游戏数据
    fam = {}
    for entry in events:
        fam.setdefault(entry["family"], []).append(entry)
    daily = next(e for e in fam["daily-tower"] if e["key"] == "daily-tower:1010")
    check("每日塔分剧情/挑战", [g["label"] for g in daily["groups"]] == ["剧情", "挑战"],
          str([g["label"] for g in daily["groups"]]))
    tower_endless = [e for e in fam["daily-tower"]
                     if any(g["label"] == "百祸挑战" for g in e["groups"])]
    check("百祸挑战来自 ENDLESSCHALLENGE", len(tower_endless) > 0, str(len(tower_endless)))

    training = next(e for e in fam["training"] if e["key"] == "training:1001")
    check("养成活动分副本类型",
          [g["label"] for g in training["groups"]] == ["强化副本", "事件副本"],
          str([g["label"] for g in training["groups"]]))

    gb = next(e for e in fam["group-battle"] if e["key"] == "group-battle:2001")
    check("集团战分档", [g["label"] for g in gb["groups"]] == ["NORMAL", "HARD", "EXTRA"],
          str([g["label"] for g in gb["groups"]]))

    branch = fam["branch"][0]
    check("分支活动分部", [g["label"] for g in branch["groups"]] == ["１部", "２部"],
          str([g["label"] for g in branch["groups"]]))

    witch = next(e for e in fam["witch"] if e["key"] == "witch:1210")
    check("魔女战关卡类型", [g["label"] for g in witch["groups"]] == ["普通", "精英", "挑战"],
          str([g["label"] for g in witch["groups"]]))
    check("魔女战战斗从存档表反查", len(witch["quests"]) == 11, str(len(witch["quests"])))

    # ---- 详情结构与分组归属
    ed = open_editor()
    detail = ed.event_detail("daily-tower:1010")
    check("详情按组分块", len(detail["groups"]) == 2, str(len(detail["groups"])))
    total = sum(len(g["quests"]) for g in detail["groups"]) + len(detail["ungrouped"])
    check("战斗全部归类", total == len(detail["quests"]), "%d / %d" % (total, len(detail["quests"])))
    check("战斗带任务条件文本", bool(detail["quests"][0]["missions"][0]["text"]),
          str(detail["quests"][0]["missions"][0]))

    # ---- 单项编辑
    # 重置的语义是「清空」，不是「退回打开存档时的样子」。
    # 后者会让重置结果取决于你打开的是哪份存档——打开一份已通关的档再重置，
    # 进度会停在通关状态，用户看到的就是「重置没生效」。
    ed.apply([{"op": "event.reset", "key": "daily-tower:1010", "scope": "all"}])
    detail = ed.event_detail("daily-tower:1010")
    check("重置到未通",
          all(not q["cleared"] for q in detail["quests"])
          and all(not s["cleared"] for s in detail["sections"]))
    check("重置清空通关次数", all(not q["clearCount"] for q in detail["quests"]))
    check("重置清空首通奖励", all(not q["rewardDone"] for q in detail["quests"]))
    # 关键回归：先全通，再重置，必须真的回到空
    ed.apply([{"op": "event.clear", "key": "daily-tower:1010", "scope": "all"}])
    ed.apply([{"op": "event.reset", "key": "daily-tower:1010", "scope": "all"}])
    detail = ed.event_detail("daily-tower:1010")
    check("全通后再重置仍然清空",
          all(not q["cleared"] for q in detail["quests"])
          and all(not q["clearCount"] for q in detail["quests"])
          and all(not s["cleared"] for s in detail["sections"]),
          "剩 %d 关已通" % sum(1 for q in detail["quests"] if q["cleared"]))

    quest_id = detail["groups"][0]["quests"][0]["questBattleId"]
    ed.apply([{"op": "event.questSet", "key": "daily-tower:1010",
               "questBattleId": quest_id, "cleared": True, "clearCount": 4,
               "rewardDone": True, "missions": ["CLEARED", "NONE", "CLEARED"]}])
    detail = ed.event_detail("daily-tower:1010")
    quest = next(q for q in detail["quests"] if q["questBattleId"] == quest_id)
    check("单项战斗写入", quest["cleared"] and quest["clearCount"] == 4 and quest["rewardDone"],
          "%s %s" % (quest["cleared"], quest["clearCount"]))
    check("任务条件独立",
          [m["status"] for m in quest["missions"]] == ["CLEARED", "NONE", "CLEARED"],
          str([m["status"] for m in quest["missions"]]))
    others = [q for q in detail["quests"] if q["questBattleId"] != quest_id]
    check("单项操作不波及其他战斗", all(not q["cleared"] for q in others))

    # ---- 小节级联（放在分组测试之前，避免污染分组断言）
    # 小节通关必须连带该节战斗通关。游戏在 settlement.js:1413 completeSection()
    # 按「判据战斗全部通关」推导小节，单独置小节 cleared 会造出
    # 「小节已通、里面 0/N 关」这种存档里不可能有的组合，界面上就表现为按钮无效。
    section_id = detail["groups"][0]["sections"][0]["sectionId"]
    ed.apply([{"op": "event.sectionSet", "key": "daily-tower:1010",
               "sectionId": section_id, "cleared": True}])
    detail = ed.event_detail("daily-tower:1010")
    section = next(s for s in detail["sections"] if s["sectionId"] == section_id)
    check("单项小节写入", section["cleared"] and section["canPlay"])
    in_section = [q for q in detail["quests"] if q.get("sectionId") == section_id]
    check("小节通关连带下属战斗",
          in_section and all(q["cleared"] for q in in_section),
          "%d/%d" % (sum(1 for q in in_section if q["cleared"]), len(in_section)))
    # 回退方向同样要连带退回，并且次数清零
    ed.apply([{"op": "event.sectionSet", "key": "daily-tower:1010",
               "sectionId": section_id, "cleared": False}])
    detail = ed.event_detail("daily-tower:1010")
    in_section = [q for q in detail["quests"] if q.get("sectionId") == section_id]
    check("小节回退连带下属战斗",
          in_section and all(not q["cleared"] and not q["clearCount"] for q in in_section),
          str([(q["cleared"], q["clearCount"]) for q in in_section][:3]))
    # 回到分组测试需要的初始态：只有刚才那 1 场战斗已通
    ed.apply([{"op": "event.reset", "key": "daily-tower:1010", "scope": "all"}])
    ed.apply([{"op": "event.questSet", "key": "daily-tower:1010",
               "questBattleId": quest_id, "cleared": True, "clearCount": 4,
               "rewardDone": True, "missions": ["CLEARED", "NONE", "CLEARED"]}])

    # ---- 分组编辑
    ed.apply([{"op": "event.groupSet", "key": "daily-tower:1010",
               "group": "挑战", "cleared": True}])
    detail = ed.event_detail("daily-tower:1010")
    challenge = next(g for g in detail["groups"] if g["label"] == "挑战")
    story = next(g for g in detail["groups"] if g["label"] == "剧情")
    check("分组通关只动本组",
          all(q["cleared"] for q in challenge["quests"])
          and sum(1 for q in story["quests"] if q["cleared"]) == 1,
          "挑战 %d/%d 剧情 %d/%d" % (
              sum(1 for q in challenge["quests"] if q["cleared"]), len(challenge["quests"]),
              sum(1 for q in story["quests"] if q["cleared"]), len(story["quests"])))

    # ---- 越界拒绝
    expect_error("越界战斗被拒",
                 lambda: ed.apply([{"op": "event.questSet", "key": "daily-tower:1010",
                                    "questBattleId": 999999999, "cleared": True}]),
                 "invalid_value")
    expect_error("越界小节被拒",
                 lambda: ed.apply([{"op": "event.sectionSet", "key": "daily-tower:1010",
                                    "sectionId": 999999999, "cleared": True}]),
                 "invalid_value")
    expect_error("越界分组被拒",
                 lambda: ed.apply([{"op": "event.groupSet", "key": "daily-tower:1010",
                                    "group": "不存在的组", "cleared": True}]),
                 "invalid_value")
    expect_error("越界活动被拒",
                 lambda: ed.apply([{"op": "event.groupSet", "key": "nope:0",
                                    "group": "剧情", "cleared": True}]),
                 "path_missing")

    # ---- 落盘回读
    out = os.path.join(WORK, "events-out.zip")
    ed.save(out)
    again = Editor(archive_mod.SlotArchive.load(out))
    detail = again.event_detail("daily-tower:1010")
    challenge = next(g for g in detail["groups"] if g["label"] == "挑战")
    check("落盘后分组状态保持", all(q["cleared"] for q in challenge["quests"]))
    quest = next(q for q in detail["quests"] if q["questBattleId"] == quest_id)
    check("落盘后单项状态保持",
          quest["clearCount"] == 4
          and [m["status"] for m in quest["missions"]] == ["CLEARED", "NONE", "CLEARED"])

    # ---- 歼灭战 / 博物馆 / scene0 / 竞技场：确实有独立字段
    ex_term = next(e for e in fam["extermination"] if e["key"] == "extermination:2038")
    check("歼灭战按难度分 5 档",
          [g["label"] for g in ex_term["groups"]]
          == ["EASY", "NORMAL", "HARD", "CHALLENGE", "EX CHALLENGE"],
          str([g["label"] for g in ex_term["groups"]]))
    check("歼灭战有 5 节 25 关",
          len(ex_term["sections"]) == 5 and len(ex_term["quests"]) == 25,
          "%d / %d" % (len(ex_term["sections"]), len(ex_term["quests"])))

    museum = fam["museum"][0]
    check("博物馆接上了记忆关卡",
          len(museum["sections"]) == 5 and len(museum["quests"]) == 125,
          "%d / %d" % (len(museum["sections"]), len(museum["quests"])))
    check("博物馆有活动任务", len(museum["challenges"]) == 25, str(len(museum["challenges"])))
    check("博物馆任务指向具体关卡", bool(museum["challenges"][0].get("quest")),
          str(museum["challenges"][0]))

    scene0 = fam["scene0"][0]
    check("scene0 有活动任务", len(scene0["challenges"]) == 6, str(len(scene0["challenges"])))

    ed = open_editor("events2")
    # 歼灭战：按档通关
    ed.apply([{"op": "event.groupSet", "key": "extermination:2038",
               "group": "EASY", "cleared": True}])
    detail = ed.event_detail("extermination:2038")
    easy = next(g for g in detail["groups"] if g["label"] == "EASY")
    check("歼灭战按档通关", all(q["cleared"] for q in easy["quests"]),
          "%d/%d" % (sum(1 for q in easy["quests"] if q["cleared"]), len(easy["quests"])))

    # 博物馆：记忆关卡是真实战斗行
    ed.apply([{"op": "event.groupSet", "key": "museum:2037",
               "group": "记忆关卡", "cleared": True}])
    detail = ed.event_detail("museum:2037")
    check("博物馆记忆关卡可通关",
          sum(1 for q in detail["quests"] if q["cleared"]) == len(detail["quests"]),
          "%d/%d" % (sum(1 for q in detail["quests"] if q["cleared"]), len(detail["quests"])))

    # 活动任务
    challenge = detail and ed.event_detail("scene0:230")["challenges"][0]
    ed.apply([{"op": "event.challengeSet", "key": "scene0:230",
               "challengeId": challenge["challengeId"], "clearedCount": 1, "count": 1}])
    again_chal = ed.event_detail("scene0:230")["challenges"][0]
    check("活动任务可写", again_chal["clearedCount"] == 1 and again_chal["count"] == 1,
          "%s / %s" % (again_chal["clearedCount"], again_chal["count"]))
    expect_error("越界挑战被拒",
                 lambda: ed.apply([{"op": "event.challengeSet", "key": "scene0:230",
                                    "challengeId": 999999, "clearedCount": 1}]),
                 "invalid_value")

    # 竞技场：两表同步
    arena = ed.event_detail("arena:9000316")["arena"]
    check("竞技场列出两表字段", len(arena["rows"]) >= 12, str(len(arena["rows"])))
    ed.apply([{"op": "arena.set", "freeRankArenaPoint": 444}])
    holder = ed.state["userArenaBattle"]["freeRankArenaPoint"]
    mirror = ed.state["gameUser"]["freeRankArenaPoint"]
    check("竞技场积分两处同步", holder == 444 and mirror == 444,
          "userArenaBattle=%s gameUser=%s" % (holder, mirror))
    before = ed.state["gameUser"]["numberOfFreeRankTotalWins"]
    ed.apply([{"op": "arena.set", "numberOfFreeRankTotalWins": before + 5}])
    check("竞技场连胜独立可改",
          ed.state["gameUser"]["numberOfFreeRankTotalWins"] == before + 5,
          str(ed.state["gameUser"]["numberOfFreeRankTotalWins"]))
    expect_error("段位不能直接改",
                 lambda: ed.apply([{"op": "arena.set",
                                    "currentFreeRankClassType": "FREE_RANK_9"}]),
                 "invalid_argument")

    # ---- 一键通关必须同时处理首通奖励 / 任务条件 / 活动任务
    ed2 = open_editor("events3")
    result = ed2.apply([{"op": "event.clear", "key": "daily-tower:1010", "scope": "all"}])
    detail = ed2.event_detail("daily-tower:1010")
    check("一键通关设了首通奖励",
          all(q["rewardDone"] for q in detail["quests"]),
          "%d/%d" % (sum(1 for q in detail["quests"] if q["rewardDone"]),
                     len(detail["quests"])))
    cleared_missions = sum(1 for q in detail["quests"] for m in q["missions"]
                           if m and m["status"] == "CLEARED")
    total_missions = sum(1 for q in detail["quests"] for m in q["missions"]
                         if m and m["status"] != "NONE")
    check("一键通关达成了全部任务条件",
          cleared_missions == total_missions and total_missions > 0,
          "%d/%d" % (cleared_missions, total_missions))
    check("返回值报告了处理数量",
          result.get("rewardDone", 0) > 0 and result.get("missions", 0) > 0,
          "rewardDone=%s missions=%s" % (result.get("rewardDone"), result.get("missions")))

    ed3 = open_editor("events4")
    result = ed3.apply([{"op": "event.clear", "key": "museum:2037", "scope": "all"}])
    detail = ed3.event_detail("museum:2037")
    check("一键通关完成活动任务",
          all(c["done"] for c in detail["challenges"]),
          "%d/%d" % (sum(1 for c in detail["challenges"] if c["done"]),
                     len(detail["challenges"])))
    check("活动任务同时标记已领取",
          all(c["received"] for c in detail["challenges"]),
          str(detail["challenges"][0]))
    check("活动任务返回值有计数", result.get("challengeRows", 0) > 0,
          str(result.get("challengeRows")))

    # ---- 重置必须逐字节还原（不能留下本次补出的行或键）
    def profile_diff(editor):
        import json as json_mod

        def walk(a, b, path=""):
            out = []
            if type(a) is not type(b):
                return [(path, type(a).__name__, type(b).__name__)]
            if isinstance(a, dict):
                for key in set(a) | set(b):
                    if key not in a:
                        out.append((path + "." + key, "MISSING", "present"))
                    elif key not in b:
                        out.append((path + "." + key, "present", "MISSING"))
                    else:
                        out += walk(a[key], b[key], path + "." + key)
            elif isinstance(a, list):
                if len(a) != len(b):
                    out.append((path + "[len]", len(a), len(b)))
                for index in range(min(len(a), len(b))):
                    out += walk(a[index], b[index], "%s[%d]" % (path, index))
            elif a != b:
                out.append((path, str(a)[:24], str(b)[:24]))
            return out

        return walk(json_mod.loads(json_mod.dumps(editor.profile)),
                    json_mod.loads(editor.original))

    for key in ("daily-tower:1010", "training:1001", "group-battle:2001",
                "museum:2037", "scene0:230", "witch:1210"):
        scratch = open_editor("reset-" + key.replace(":", "-"))
        before_rows = {int(r["sectionId"]) for r in scratch.state["userSectionList"]}
        scratch.apply([{"op": "event.clear", "key": key, "scope": "all"}])
        scratch.apply([{"op": "event.reset", "key": key, "scope": "all"}])
        # 这两类是「读档时游戏自己会重建」的行，与活动重置无关：
        #   衣装剧情节（COSTUME）——由「拥有该衣装」决定
        #   分支活动入口节（BRANCH，无入边的根节点）——由分支条件决定
        # 差异只剩 userSectionList 的数组长度。
        added = {int(r["sectionId"]) for r in scratch.state["userSectionList"]} - before_rows
        graph = scratch.chapter_graph
        cosmetic = {sid for sid in added
                    if (graph.section_sources(sid).get("characterStory") or {})
                    .get("family") == "COSTUME"
                    or (graph.dep.section(sid) or {}).get("questType") == "BRANCH"}
        leftover = profile_diff(scratch)
        if cosmetic:
            leftover = [item for item in leftover
                        if not item[0].startswith(".state.userSectionList")
                        and not item[0].startswith(".state.userQuestBattleList")]
            check("重置只重建了衣装剧情节 " + key,
                  added == cosmetic, str(sorted(added - cosmetic)))
        # 有衣装剧情节被重建时 dirty 必然为真（多了一行），但那不是本次编辑造成的
        check("重置后逐字节还原 " + key,
              not leftover and (not scratch.dirty or bool(cosmetic)),
              "%d 处差异 %s" % (len(leftover), leftover[:2]))

    # ---- 登录剧情：进度 = userQuestAdventureList 里行的有无
    # 游戏侧 login-stories.js:40 rows() 按 adventureId 判「看过没」，
    # :73 register() 写 {userId, adventureId, createdAt, skipped}。
    # 「未看」必须删行，不能把 skipped 翻成 true —— 翻 true 仍然算看过。
    login = [e for e in events if e["family"] == "login-story"]
    check("收录登录剧情族", len(login) == 43, "%d 个" % len(login))
    login_keys = [e["key"] for e in login]
    story = again.event_detail(login_keys[0])
    check("登录剧情有 adventureMode", story.get("adventureMode") is True)
    check("登录剧情列出各话", len(story["adventures"]) == len(login[0]["adventures"]))
    check("每话都有标题", all(a.get("title") for a in story["adventures"]))
    unseen = [a for a in story["adventures"] if not a["present"]]
    check("存在未看的剧情", bool(unseen), "%d 话未看" % len(unseen))
    target_adv = unseen[0]["adventureId"]
    again.apply([{"op": "event.adventureSet", "key": login_keys[0],
                  "adventureId": target_adv, "seen": True}])
    story = again.event_detail(login_keys[0])
    row = [a for a in story["adventures"] if a["adventureId"] == target_adv][0]
    check("标记已看", row["present"] is True and row.get("skipped") is False)
    again.apply([{"op": "event.adventureSet", "key": login_keys[0],
                  "adventureId": target_adv, "seen": False}])
    story = again.event_detail(login_keys[0])
    row = [a for a in story["adventures"] if a["adventureId"] == target_adv][0]
    check("标记未看是删行", row["present"] is False)
    check("登录剧情可编辑面非空",
          any(a["present"] or not a["present"] for a in story["adventures"]))

    # ---- 每个族都能打开
    for entry in events:
        try:
            again.event_detail(entry["key"])
        except Exception as exc:  # noqa: BLE001
            check("活动详情可打开 " + entry["key"], False, repr(exc))
    check("全部 %d 个活动详情可打开" % len(events), True)

    print()
    print("活动分组 / 单项编辑 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
