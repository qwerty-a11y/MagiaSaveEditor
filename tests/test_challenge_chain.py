"""挑战关（HARD）的解锁规则。

游戏规则：
  1. 本话普通关全部通关 => 本话挑战关解锁；
  2. 同话内挑战关链式：第 1 关无前置，第 N 关要第 N-1 关通关；
  3. 不同话的挑战关之间**没有**依赖；
  4. 挑战关不参与小节通关判定。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import archive as archive_mod  # noqa: E402
from magiasave.model import Editor  # noqa: E402

SAMPLE = os.environ.get("MAGIA_SAMPLE", r"H:/magia_server/magia-save-chino2+-1795607830171.zip")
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
    editor = open_editor("chal-graph")
    graph = editor.chapter_graph

    # ---- 依赖图里的边
    check("挑战关被标成 HARD", graph.is_challenge(10220251))
    check("挑战关对应普通关", graph.challenge_of(10220251) == 1022021,
          str(graph.challenge_of(10220251)))
    check("第 1 关挑战无同话前置",
          graph.challenge_requires(10220251) == [],
          str(graph.challenge_requires(10220251)))
    check("第 2 关挑战依赖第 1 关",
          graph.challenge_requires(10220252) == [10220251],
          str(graph.challenge_requires(10220252)))
    check("挑战关要求本话普通关全通",
          graph.challenge_needs_section(10220251) is True)
    check("挑战关不在通关判据里",
          all(graph.is_challenge(q) is False or q not in graph.required_quests(102202)
              for q in graph.all_quests_of_section(102202) if graph.is_challenge(q)),
          "required=" + str(graph.required_quests(102202)))

    # ---- 未通关的话：挑战关不存在
    sid = 102202
    editor2 = open_editor("chal-progress")
    board = editor2.progress(editor2.profile)
    normals = [q for q in board.graph.all_quests_of_section(sid)
               if not board.graph.is_challenge(q)]
    chals = [q for q in board.graph.all_quests_of_section(sid)
             if board.graph.is_challenge(q)]
    check("这一话有普通关和挑战关", bool(normals and chals),
          "%d / %d" % (len(normals), len(chals)))
    check("普通关未通时挑战关未建行",
          all(board.quest(q) is None for q in chals),
          str([q for q in chals if board.quest(q) is not None]))

    # ---- 普通关全通 => 只开第 1 场挑战关
    for qid in normals:
        editor2.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    board = editor2.progress(editor2.profile)
    check("普通关全通后第 1 场挑战关建行",
          board.quest(chals[0]) is not None, str(chals[0]))
    check("后续挑战关仍未建行",
          all(board.quest(q) is None for q in chals[1:]),
          str([q for q in chals[1:] if board.quest(q) is not None]))
    check("第 1 场挑战关可打", board.challenge_open(chals[0]) is True)
    check("第 2 场挑战关不可打", board.challenge_open(chals[1]) is False)

    # ---- 通第 1 场挑战关 => 开第 2 场
    editor2.apply([{"op": "quest.set", "questBattleId": chals[0], "cleared": True}])
    board = editor2.progress(editor2.profile)
    check("通第 1 场后第 2 场建行",
          board.quest(chals[1]) is not None, str(chals[1]))
    check("第 2 场可打", board.challenge_open(chals[1]) is True)
    check("第 3 场仍不可打", board.challenge_open(chals[2]) is False)
    check("第 3 场仍未建行", board.quest(chals[2]) is None)

    # ---- 挑战关通关不影响小节状态
    check("小节早已通关（由普通关决定）",
          board.section(sid)["cleared"] is True)
    editor2.apply([{"op": "quest.set", "questBattleId": chals[1], "cleared": False}])
    board = editor2.progress(editor2.profile)
    check("回退挑战关不影响小节通关",
          board.section(sid)["cleared"] is True,
          str(board.section(sid).get("cleared")))

    # ---- 不同话的挑战关互不依赖
    other = None
    for probe in board.graph.section_ids():
        if probe == sid:
            continue
        items = [q for q in board.graph.all_quests_of_section(probe)
                 if board.graph.is_challenge(q)]
        if items:
            other = probe
            break
    check("找到另一话的挑战关", other is not None, str(other))
    other_chals = [q for q in board.graph.all_quests_of_section(other)
                   if board.graph.is_challenge(q)]
    check("不同话挑战关之间没有依赖",
          all(not set(board.graph.challenge_requires(q)) & set(chals)
              for q in other_chals),
          str([(q, board.graph.challenge_requires(q)) for q in other_chals[:3]]))

    # ---- 挑战关单关通关自动三星
    editor3 = open_editor("chal-star")
    for qid in normals:
        editor3.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    editor3.apply([{"op": "quest.set", "questBattleId": chals[0], "cleared": True}])
    row = editor3.progress(editor3.profile).quest(chals[0])
    check("挑战关通关自动三星",
          [row.get("missionStatus%d" % i) for i in (1, 2, 3)]
          == ["CLEARED", "CLEARED", "CLEARED"],
          str([row.get("missionStatus%d" % i) for i in (1, 2, 3)]))

    print()
    print("挑战关解锁 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
