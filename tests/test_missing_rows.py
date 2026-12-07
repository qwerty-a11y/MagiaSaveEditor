"""存档缺行时的编辑入口：点「通关」必须建行，不能报「找不到任务」。

场景来源：剧情页会把 catalog 里的全部战斗都列出来（present=False），
玩家点某一关的「通关」时，后端不能因为存档里没有这一行就拒绝——
那正是玩家要补的进度。三条入口都要能补：
  quest.set / quest.mission / section.set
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

SAMPLE = os.environ.get(
    "MAGIA_SAMPLE",
    r"H:/magia_server/magia-save-chino2-1795372212442-edited-1795372910342.zip")
WORK = os.path.join(ROOT, "_work")

# 存档里完全没有第 24 章的任何行（sections=363, quests=1603 中 1024xx = 0）
MISSING_SECTION = 102402
MISSING_QUESTS = list(range(1024021, 1024030))


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def open_editor(name):
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, name + ".zip")
    archive_mod.SlotArchive.load(SAMPLE).save(path)
    return Editor(archive_mod.SlotArchive.load(path))


def section_row(editor, section_id):
    for row in editor.state.get("userSectionList") or []:
        if int(row.get("sectionId") or 0) == int(section_id):
            return row
    return None


def quest_row(editor, quest_id):
    for row in editor.state.get("userQuestBattleList") or []:
        if int(row.get("questBattleId") or 0) == int(quest_id):
            return row
    return None


def main():
    editor = open_editor("missing-rows")
    check("存档里没有这一节", section_row(editor, MISSING_SECTION) is None)
    check("存档里没有这些战斗",
          all(quest_row(editor, qid) is None for qid in MISSING_QUESTS))

    # ---- 逐关点「通关」
    for qid in MISSING_QUESTS:
        editor.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    cleared = [qid for qid in MISSING_QUESTS
               if (quest_row(editor, qid) or {}).get("cleared") is True]
    check("九关全部补行并通关", cleared == MISSING_QUESTS, str(cleared))

    row = section_row(editor, MISSING_SECTION)
    check("战斗补行后小节也补出来了", row is not None, str(MISSING_SECTION))
    check("小节随之标记为通关", (row or {}).get("cleared") is True, str(row))
    check("小节可玩", (row or {}).get("canPlay") is True, str(row))

    detail = editor.section_detail(MISSING_SECTION)
    check("详情页显示已收录", detail["present"] is True)
    check("详情页显示已通关", detail["cleared"] is True)
    # 详情页现在也列挑战关（HARD），它们不参与通关判定，所以只查普通关
    normal = [q for q in detail["quests"] if not q["challenge"]]
    check("详情页列出普通关",
          len(normal) == len(MISSING_QUESTS),
          "%d vs %d" % (len(normal), len(MISSING_QUESTS)))
    check("详情页普通关全通",
          all(q["cleared"] for q in normal),
          str([q["questBattleId"] for q in normal if not q["cleared"]]))
    check("详情页也列出了挑战关",
          any(q["challenge"] for q in detail["quests"]),
          "%d 个挑战关" % len([q for q in detail["quests"] if q["challenge"]]))

    # ---- 重复点击是 noop
    again = editor.apply([{"op": "quest.set", "questBattleId": MISSING_QUESTS[0],
                           "cleared": True}])
    check("重复点击不产生改动", again.get("noop") is True, str(again))

    # ---- 星级按钮同样要能补行
    editor2 = open_editor("missing-rows-mission")
    editor2.apply([{"op": "quest.mission", "questBattleId": MISSING_QUESTS[0],
                    "index": 1, "status": "CLEARED"}])
    check("星级按钮也能补行",
          (quest_row(editor2, MISSING_QUESTS[0]) or {}).get("missionStatus1") == "CLEARED",
          str(quest_row(editor2, MISSING_QUESTS[0])))

    # ---- section.set 直接补小节
    editor3 = open_editor("missing-rows-section")
    editor3.apply([{"op": "section.set", "sectionId": MISSING_SECTION, "cleared": True}])
    row3 = section_row(editor3, MISSING_SECTION)
    check("section.set 也能补行", row3 is not None and row3.get("cleared") is True, str(row3))

    # ---- 战斗确实不存在于数据包时必须拒绝
    try:
        editor3.apply([{"op": "quest.set", "questBattleId": 999999999, "cleared": True}])
    except ValidationError as exc:
        check("数据包里没有的战斗仍被拒", exc.code == "path_missing", exc.code)
    else:
        check("数据包里没有的战斗仍被拒", False, "没有抛错")

    # ---- 补行后重开存档仍然在
    out = os.path.join(WORK, "missing-rows-out.zip")
    editor.save(out)
    reopened = Editor(archive_mod.SlotArchive.load(out))
    check("存档重开后战斗仍在",
          (quest_row(reopened, MISSING_QUESTS[0]) or {}).get("cleared") is True)
    check("存档重开后小节仍在",
          (section_row(reopened, MISSING_SECTION) or {}).get("cleared") is True)

    print()
    print("缺行补建 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
