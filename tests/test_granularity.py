"""跨粒度检查：章 / 话 / 节 / 战斗 / raw 直写必须走同一条一致性路径。

这一套测的不是某个功能，而是「无论从哪个入口改事实层，推论都由同一个
ProgressSync 推出来」。如果哪天又有人在某个 op 里绕过 store 直接写裸 dict，
这里会失败。
"""

import json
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


def chapter_state(editor, chapter_id):
    meta = editor.unlocks_catalog()["chapters"]
    ids = [int(x) for x in meta[str(chapter_id)].get("sections") or []]
    rows = {int(r["sectionId"]): r for r in editor.state["userSectionList"]}
    done = sum(1 for sid in ids if (rows.get(sid) or {}).get("cleared") is True)
    flag = next((r["cleared"] for r in editor.state["userChapterList"]
                 if r["chapterId"] == chapter_id), None)
    return flag, done, len(ids)


def inconsistent(editor):
    meta = editor.unlocks_catalog()["chapters"]
    rows = {int(r["sectionId"]): r for r in editor.state["userSectionList"]}
    state = {int(r["chapterId"]): r for r in editor.state["userChapterList"]}
    bad = []
    for key, chapter in meta.items():
        ids = [int(x) for x in chapter.get("sections") or []]
        if not ids:
            continue
        all_cleared = all((rows.get(sid) or {}).get("cleared") is True for sid in ids)
        if bool((state.get(int(key)) or {}).get("cleared")) != all_cleared:
            bad.append(int(key))
    return bad


def main():
    target = 22
    meta = None

    # ---- 路径一：按章（chapter.clear）
    by_chapter = open_editor("granularity-chapter")
    meta = by_chapter.unlocks_catalog()["chapters"]
    by_chapter.apply([{"op": "chapter.clear", "chapterId": target, "cleared": True}])
    chapter_result = chapter_state(by_chapter, target)
    check("按章通关后章节已通", chapter_result[0] is True and chapter_result[1] == chapter_result[2],
          str(chapter_result))
    check("按章通关后无不一致", not inconsistent(by_chapter), str(inconsistent(by_chapter)[:3]))

    # ---- 路径二：按节（section.set 逐节；只对存档里已有行的小节）
    by_section = open_editor("granularity-section")
    ids = [int(x) for x in meta[str(target)].get("sections") or []]
    present = {int(r["sectionId"]) for r in by_section.state["userSectionList"]}
    for sid in ids:
        # sync 可能已经按依赖图补出了行，所以每次都重新读当前状态。
        # canPlay 不再接受写入——它由 sync 按依赖图推导。
        if sid not in present:
            try:
                by_section.apply([{"op": "section.ensure", "sectionId": sid}])
            except ValidationError as exc:
                if exc.code != "already_present":
                    raise
        by_section.apply([{"op": "section.set", "sectionId": sid, "cleared": True}])
        present = {int(r["sectionId"]) for r in by_section.state["userSectionList"]}
    section_result = chapter_state(by_section, target)
    check("按节逐条通关后章节自动已通",
          section_result[0] is True and section_result[1] == section_result[2],
          str(section_result))
    check("按节通关后无不一致", not inconsistent(by_section), str(inconsistent(by_section)[:3]))
    check("两条路径的章节状态一致",
          chapter_result[0] == section_result[0],
          "%s vs %s" % (chapter_result, section_result))

    # ---- 路径三：按战斗（quest.set）不该误改章节
    by_quest = open_editor("granularity-quest")
    before = chapter_state(by_quest, target)
    quest_ids = []
    for sid in ids:
        for qid in ((by_quest.unlocks_catalog().get("bySection", {}).get(str(sid)) or {})
                    .get("requiredQuestIds") or []):
            quest_ids.append(int(qid))
    for qid in quest_ids[:3]:
        by_quest.apply([{"op": "quest.set", "questBattleId": qid, "cleared": True}])
    after = chapter_state(by_quest, target)
    check("按战斗只改战斗不改章节状态", before[0] == after[0],
          "%s -> %s" % (before, after))
    check("按战斗后仍无不一致", not inconsistent(by_quest), str(inconsistent(by_quest)[:3]))

    # ---- 路径四：raw 直写小节也要触发推论
    by_raw = open_editor("granularity-raw")
    rows = [r for r in by_raw.state["userSectionList"] if r["sectionId"] in ids]
    path = "state.userSectionList[sectionId=%d].cleared" % (rows[0]["sectionId"] if rows
                                                            else ids[0])
    try:
        by_raw.apply([{"op": "raw.set", "path": path, "value": True}])
        raw_ok = True
    except Exception as exc:  # noqa: BLE001
        raw_ok = False
        print("      raw.set 拒绝（可接受）:", exc)
    if raw_ok:
        check("raw 直写后仍无不一致", not inconsistent(by_raw),
              str(inconsistent(by_raw)[:3]))

    # ---- 路径五：回退也必须走同一条路
    # 回退一节会沿派生链把后面的话一起退（自洽优先）：第 N 话没通，第 N+1 话
    # 的解锁依据就不存在了，留着会造成"里面有没通关的、整章却标已通"。
    rollback = open_editor("granularity-rollback")
    rollback.apply([{"op": "chapter.clear", "chapterId": target, "cleared": True}])
    rollback.apply([{"op": "section.set", "sectionId": ids[0], "cleared": False}])
    flag, done, total = chapter_state(rollback, target)
    check("按节回退后章节自动回退", flag is False,
          "%s %d/%d" % (flag, done, total))
    check("回退第一节会连带退掉后面的话", done == 0, "%d/%d" % (done, total))
    check("回退后无不一致", not inconsistent(rollback), str(inconsistent(rollback)[:3]))

    # ---- 反过来：只补第一节不会把后面的也补上（精准操作）
    rollback.apply([{"op": "section.set", "sectionId": ids[0], "cleared": True}])
    flag, done, total = chapter_state(rollback, target)
    check("补回第一节只通第一节", done == 1, "%d/%d" % (done, total))
    check("章节仍为未通", flag is False, str(flag))

    # ---- 点最后一节 → DFS 按依赖把前面补全
    rollback.apply([{"op": "section.set", "sectionId": ids[-1], "cleared": True}])
    flag, done, total = chapter_state(rollback, target)
    check("点最后一节补全整章", flag is True and done == total,
          "%s %d/%d" % (flag, done, total))

    # ---- 推论层无状态：sync 可重复调用且结果稳定
    probe = open_editor("granularity-idempotent")
    probe._board_cache = None
    working = json.loads(json.dumps(probe.profile))
    board = probe.progress(working)
    first = board.sync()
    second = board.sync()
    check("sync 首次有效果", isinstance(first, dict), str(first))
    check("sync 幂等（第二次无改动）",
          all(second.get(key) == 0 for key in ("derived", "unlocked", "removed", "chapters")),
          str(second))

    print()
    print("跨粒度一致性 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
