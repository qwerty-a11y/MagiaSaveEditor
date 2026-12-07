"""主线挑战关（HARD）的适配。

硬约束：
  1. 挑战关必须在 section_detail 里列出来（不能只列通关判据）；
  2. 挑战关带 challenge 标记，前端据此分选项卡；
  3. 挑战关不参与小节通关判定——清挑战关不等于这一话通了；
  4. 挑战关同样支持单关通关 + 自动三星。

数据事实：questBattleType 只有 NORMAL / HARD / ENDLESS / NONE。
HARD 全部 802 条都在 MAIN 章内，是同一 NORMAL 关卡的高难版本。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import archive as archive_mod  # noqa: E402
from magiasave.model import Editor  # noqa: E402

SAMPLE = os.environ.get(
    "MAGIA_SAMPLE",
    r"H:/magia_server/magia-save-chino2-1795372212442-edited-1795372910342.zip")
WORK = os.path.join(ROOT, "_work")


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def open_editor(name):
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, name + ".zip")
    archive_mod.SlotArchive.load(SAMPLE).save(path)
    return Editor(archive_mod.SlotArchive.load(path))


def main():
    editor = open_editor("challenge-list")
    graph = editor.chapter_graph

    hard_sections = []
    for sid in graph.section_ids():
        node = graph.dep.section(sid) or {}
        if node.get("questType") != "MAIN":
            continue
        all_ids = graph.all_quests_of_section(sid)
        required = set(graph.required_quests(sid))
        if any(int(q) not in required for q in all_ids):
            hard_sections.append(sid)
    check("存在带挑战关的主线小节", len(hard_sections) > 100, "%d 节" % len(hard_sections))

    sample = hard_sections[0]
    detail = editor.section_detail(sample)
    ids = [q["questBattleId"] for q in detail["quests"]]
    required = set(graph.required_quests(sample))
    challenges = [q for q in detail["quests"] if q["challenge"]]
    check("detail 列出了全部战斗（不只判据）",
          set(int(x) for x in ids) == set(int(x) for x in graph.all_quests_of_section(sample)),
          "%d vs %d" % (len(ids), len(graph.all_quests_of_section(sample))))
    check("挑战关被标成 challenge", bool(challenges), str(len(challenges)))
    check("挑战关不在通关判据里",
          all(int(q["questBattleId"]) not in required for q in challenges),
          str([q["questBattleId"] for q in challenges]))
    check("普通关标成 required",
          all(q["required"] for q in detail["quests"] if not q["challenge"]),
          str([(q["questBattleId"], q["required"]) for q in detail["quests"]]))

    fresh = open_editor("challenge-isolated")
    fg = fresh.chapter_graph
    target = None
    for sid in fg.section_ids():
        if fresh.progress(fresh.profile).section(sid) is not None:
            continue
        req = fg.required_quests(sid)
        if not req:
            continue
        if len(fg.all_quests_of_section(sid)) == len(req):
            continue
        target = sid
        break
    check("找到未通关且带挑战关的小节", target is not None, str(target))

    fdetail = fresh.section_detail(target)
    hard_ids = [q["questBattleId"] for q in fdetail["quests"] if q["challenge"]]
    normal_ids = [q["questBattleId"] for q in fdetail["quests"] if not q["challenge"]]
    check("这一节两类战斗都有", bool(hard_ids and normal_ids),
          "%s / %s" % (normal_ids, hard_ids))

    for qid in hard_ids:
        fresh.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    board = fresh.progress(fresh.profile)
    check("清全部挑战关后小节仍未通关",
          (board.section(target) or {}).get("cleared") is not True,
          str((board.section(target) or {}).get("cleared")))
    check("挑战关本身确实通关了",
          all((board.quest(q) or {}).get("cleared") is True for q in hard_ids),
          str([(q, (board.quest(q) or {}).get("cleared")) for q in hard_ids]))

    row = board.quest(hard_ids[0])
    check("挑战关通关自动三星",
          [row.get("missionStatus%d" % i) for i in (1, 2, 3)]
          == ["CLEARED", "CLEARED", "CLEARED"],
          str([row.get("missionStatus%d" % i) for i in (1, 2, 3)]))
    check("挑战关计入通关次数", row.get("clearCount") == 1, str(row.get("clearCount")))

    for qid in normal_ids:
        fresh.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    board = fresh.progress(fresh.profile)
    check("普通关全通后小节通关",
          (board.section(target) or {}).get("cleared") is True,
          str((board.section(target) or {}).get("cleared")))

    fresh.apply([{"op": "quest.set", "questBattleId": hard_ids[0], "cleared": False}])
    board = fresh.progress(fresh.profile)
    check("回退挑战关后小节仍通关",
          (board.section(target) or {}).get("cleared") is True,
          str((board.section(target) or {}).get("cleared")))

    print()
    print("主线挑战关 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
