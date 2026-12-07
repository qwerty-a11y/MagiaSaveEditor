"""章级递归：整章通关必须补齐全部前置章。

覆盖三条链：
  1. 主线 11 → 12 → … → 33（source = sectionRules）
  2. 支线 52/53/54…（source = sideStory，多前置 AND）
  3. 第二部 21 → 22 → …（sectionRules，依赖第一部 11）

之前漏测的就是第 1 条：主线各章当时没有父章边，chapter.clear 对主线等于不递归。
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


def chapter_states(editor):
    return {int(r["chapterId"]): r.get("cleared") is True
            for r in editor.state.get("userChapterList") or []}


def section_state(editor, section_id):
    row = editor.progress(editor.profile).section(section_id)
    return None if row is None else (row.get("cleared") is True, row.get("canPlay") is True)


def main():
    editor = open_editor("recursion-edges")
    graph = editor.chapter_graph

    # ---- 每条链的父章边都必须存在（这是当初漏掉的东西）
    check("主线 12..20 逐章相连",
          all(graph.parents_of(c) == [c - 1] for c in range(12, 21)),
          str([(c, graph.parents_of(c)) for c in range(12, 21)]))
    check("主线 21 由第一部 11 开启", graph.parents_of(21) == [11], str(graph.parents_of(21)))
    check("主线 22..33 逐章相连",
          all(graph.parents_of(c) == [c - 1] for c in range(22, 34)),
          str([(c, graph.parents_of(c)) for c in range(22, 34)]))
    check("支线 53 是双门控", sorted(graph.parents_of(53)) == [13, 52],
          str(graph.parents_of(53)))

    # ---- 主线：通第 23 章要补齐 11..22
    editor.apply([{"op": "chapter.clear", "chapterId": 23, "cleared": True}])
    states = chapter_states(editor)
    missing = [c for c in range(11, 24) if states.get(c) is not True]
    check("通第 23 章补齐 11..23", not missing, str(missing))
    check("第 24 章入口打开", section_state(editor, 102401) == (False, True),
          str(section_state(editor, 102401)))
    check("第 25 章入口未建行", section_state(editor, 102501) is None)

    # ---- 主线更深处：通第 33 章要补齐 11..32
    # 33 章本身没有 completedChapter 判据（数据里 requiredSections 为空），
    # 游戏永远不会把它标成 cleared——它的小节可以全通，章状态只能是 None。
    deep = open_editor("recursion-deep")
    deep.apply([{"op": "chapter.clear", "chapterId": 33, "cleared": True}])
    states = chapter_states(deep)
    missing = [c for c in range(11, 33) if states.get(c) is not True]
    check("通第 33 章补齐 11..32", not missing, str(missing))
    check("33 章无通关判据，永远不是 cleared",
          states.get(33) is not True, str(states.get(33)))
    check("33 章的小节确实全部通关",
          all(section_state(deep, sid)[0] is True
              for sid in deep.chapter_graph.sections_of(33)),
          "章节 %d 个小节" % len(deep.chapter_graph.sections_of(33)))

    # ---- 支线：通第 56 章要补齐 52..55 与对应主线章
    sub = open_editor("recursion-sub")
    sub.apply([{"op": "chapter.clear", "chapterId": 56, "cleared": True}])
    states = chapter_states(sub)
    expected = [12, 13, 14, 15, 16, 52, 53, 54, 55, 56]
    missing = [c for c in expected if states.get(c) is not True]
    check("通第 56 章补齐主线和支线", not missing, str(missing))
    check("第 57 章入口打开", section_state(sub, 205701) == (False, True),
          str(section_state(sub, 205701)))

    # ---- 回退：第 23 章退回要连带 23 之后的主线章
    back = open_editor("recursion-back")
    back.apply([{"op": "chapter.clear", "chapterId": 25, "cleared": True}])
    result = back.apply([{"op": "chapter.clear", "chapterId": 23, "cleared": False}])
    check("回退 23 章会递归处理后继章", result.get("followers", 0) >= 2,
          str(result.get("followers")))
    states = chapter_states(back)
    check("23 章已退", states.get(23) is False, str(states.get(23)))
    check("24、25 章一起退",
          states.get(24) is not True and states.get(25) is not True,
          "%s / %s" % (states.get(24), states.get(25)))
    check("22 章保持已通", states.get(22) is True, str(states.get(22)))

    # ---- 递归只补前面，不碰后面
    fresh = open_editor("recursion-forward-only")
    fresh.apply([{"op": "chapter.clear", "chapterId": 22, "cleared": True}])
    states = chapter_states(fresh)
    check("通 22 章不会顺手把 23 章也标已通", states.get(23) is not True, str(states.get(23)))
    check("23 章入口建行但未通关",
          section_state(fresh, 102301) == (False, True), str(section_state(fresh, 102301)))

    print()
    print("章级递归 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
