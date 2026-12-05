"""递归补全的边界语义。

两条硬约束：
  1. **只往前补，不往后补**。点第 3 关只补 1、2、3，第 4、5 关必须保持未通关；
  2. **cleared 是推论，不手写**。小节 / 章的通关状态只能由「战斗全通」推出来，
     补全本身只写战斗事实。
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

# 支线第 4 章：205401(4 关) → 205402(5 关) → 205403(3 关)
CHAPTER = 54
SECTIONS = [205401, 205402, 205403]


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def open_editor(name):
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, name + ".zip")
    archive_mod.SlotArchive.load(SAMPLE).save(path)
    return Editor(archive_mod.SlotArchive.load(path))


def quest_states(editor, section_id):
    """本节每个战斗的 (id, cleared)，按数据包顺序。"""
    graph = editor.chapter_graph
    rows = {int(r["questBattleId"]): r.get("cleared") is True
            for r in editor.state.get("userQuestBattleList") or []}
    return [(int(q), rows.get(int(q), False)) for q in graph.all_quests_of_section(section_id)]


def section_state(editor, section_id):
    board = editor.progress(editor.profile)
    row = board.section(section_id)
    return None if row is None else (row.get("cleared") is True, row.get("canPlay") is True)


def main():
    editor = open_editor("cascade-base")
    quests = [q for q, _ in quest_states(editor, SECTIONS[0])]
    check("第 4 章第 1 话有 4 关", len(quests) == 4, str(quests))

    # ---- 只点第 1 关：后面的三关不能被动
    e1 = open_editor("cascade-first")
    e1.apply([{"op": "quest.set", "questBattleId": quests[0], "cleared": True}])
    states = dict(quest_states(e1, SECTIONS[0]))
    check("只点第 1 关时第 1 关通关", states[quests[0]] is True, str(states))
    check("后面三关保持未通关",
          all(states[q] is False for q in quests[1:]), str(states))
    check("本话未全通，小节不算通关",
          section_state(e1, SECTIONS[0])[0] is False, str(section_state(e1, SECTIONS[0])))
    check("下一话不建行", section_state(e1, SECTIONS[1]) is None)

    # ---- 点第 3 关：补 1、2、3，第 4 关保持未通
    e2 = open_editor("cascade-third")
    e2.apply([{"op": "quest.set", "questBattleId": quests[2], "cleared": True}])
    states = dict(quest_states(e2, SECTIONS[0]))
    check("点第 3 关会把 1、2 补齐",
          all(states[q] is True for q in quests[:3]), str(states))
    check("第 4 关仍然未通关", states[quests[3]] is False, str(states))
    check("本话仍未全通", section_state(e2, SECTIONS[0])[0] is False,
          str(section_state(e2, SECTIONS[0])))

    # ---- 点最后一关：本话全通才升层
    e3 = open_editor("cascade-last")
    e3.apply([{"op": "quest.set", "questBattleId": quests[-1], "cleared": True}])
    states = dict(quest_states(e3, SECTIONS[0]))
    check("点最后一关时本话全通", all(states.values()), str(states))
    check("本话随之通关", section_state(e3, SECTIONS[0])[0] is True,
          str(section_state(e3, SECTIONS[0])))
    check("下一话建行并可玩", section_state(e3, SECTIONS[1]) == (False, True),
          str(section_state(e3, SECTIONS[1])))
    check("再下一话不建行", section_state(e3, SECTIONS[2]) is None)
    check("下一话的战斗全部未通关",
          all(not flag for _, flag in quest_states(e3, SECTIONS[1])),
          str(quest_states(e3, SECTIONS[1])))

    # ---- cleared 从不被手写：把它抹成 False，sync 会按战斗重新推出来
    board = e3.progress(e3.profile)
    board.section(SECTIONS[0])["cleared"] = False
    e3.sync_progress(e3.profile)
    check("手改小节 cleared 会被 sync 按战斗纠正回来",
          section_state(e3, SECTIONS[0])[0] is True,
          str(section_state(e3, SECTIONS[0])))

    # ---- 回退同样只影响自身
    e4 = open_editor("cascade-rollback")
    e4.apply([{"op": "quest.set", "questBattleId": quests[-1], "cleared": True}])
    e4.apply([{"op": "quest.set", "questBattleId": quests[1], "cleared": False}])
    check("回退一关后本话不再通关",
          section_state(e4, SECTIONS[0])[0] is False, str(section_state(e4, SECTIONS[0])))
    states = dict(quest_states(e4, SECTIONS[0]))
    check("回退只动那一关", states[quests[1]] is False and states[quests[0]] is True,
          str(states))

    # ---- 跨章：本章全通后才开下游章
    e5 = open_editor("cascade-chapter")
    for section_id in SECTIONS:
        for qid, _ in quest_states(e5, section_id):
            e5.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    check("整章通关后章行 cleared",
          (e5.progress(e5.profile).chapter_row(CHAPTER) or {}).get("cleared") is True,
          str(e5.progress(e5.profile).chapter_row(CHAPTER)))
    check("下游章入口已建行", section_state(e5, 205501) == (False, True),
          str(section_state(e5, 205501)))

    print()
    print("递归补全边界 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
