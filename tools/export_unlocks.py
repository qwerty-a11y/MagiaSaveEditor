"""导出关卡解锁图（battle.sectionRules）与完整任务表（tables.questBattle）。

数据来源：APK 的 MCATBIN1 catalog。

  battle.sectionRules[sectionId] = {
      requiredQuestIds: [...]        该小节包含的任务（全通 = 小节通关）
      unlock: {sectionIds, questBattleIds, chapterIds}   通关后开放的东西
      completedChapter: {chapterId, requiredSectionIds}  该小节属于哪个章的完成条件
  }

输出：data/unlocks.json（含前置反查与章节聚合）、data/quests-full.json
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_compact_catalog import CompactCatalog, as_int  # noqa: E402

DEFAULT_CATALOG = os.path.join(os.path.dirname(ROOT), "_re", "catalog_full.json")


def dump(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
    return os.path.getsize(path)


def main(argv=None):
    argv = argv or sys.argv
    catalog_path = argv[1] if len(argv) > 1 else DEFAULT_CATALOG
    out_dir = os.path.join(ROOT, "data")
    os.makedirs(out_dir, exist_ok=True)
    def _apply_runtime_patches(root):
        """把 build-runtime.js 在运行时补进主数据的条目合并进来（与游戏一致）。

        目前只有第二部第12章第6话：原始 MCATBIN1 缺 section 103306 与 7 条 questBattle，
        游戏侧由 offline/tools/build-runtime.js 在启动时补入 data/part2-ch12-ep6-original.json。
        """
        patch_path = os.path.join(ROOT, "data", "part2-ch12-ep6.json")
        if not os.path.isfile(patch_path):
            return root
        patch = json.load(open(patch_path, encoding="utf-8"))
        tables = root.setdefault("tables", {})
        for kind in ("section", "questBattle"):
            bucket = tables.setdefault(kind, {})
            for key, row in (patch.get(kind) or {}).items():
                bucket.setdefault(key, row)
        return root

    root = _apply_runtime_patches(CompactCatalog(open(catalog_path, "rb").read()).root_value())
    tables = root["tables"]
    battle = root.get("battle") or {}
    rules = battle.get("sectionRules") or {}

    by_section = {}
    prerequisites = {}
    chapter_sections = {}
    required_sections = {}
    section_to_chapter = {}
    for key, row in rules.items():
        section_id = as_int(row.get("sectionId") or key)
        if not section_id:
            continue
        unlock = row.get("unlock") or {}
        entry = {
            "sectionId": section_id,
            "requiredQuestIds": [as_int(x) for x in row.get("requiredQuestIds") or []],
            "unlockSections": [as_int(x) for x in unlock.get("sectionIds") or []],
            "unlockQuests": [as_int(x) for x in unlock.get("questBattleIds") or []],
            "unlockChapters": [as_int(x) for x in unlock.get("chapterIds") or []],
        }
        completed = row.get("completedChapter")
        if isinstance(completed, dict):
            entry["chapterId"] = as_int(completed.get("chapterId"))
            entry["chapterSections"] = [as_int(x) for x in completed.get("requiredSectionIds") or []]
            if entry["chapterId"]:
                bucket = required_sections.setdefault(str(entry["chapterId"]), set())
                for sid in entry["chapterSections"]:
                    bucket.add(sid)
                    # 官方归属反查表：sectionId -> chapterId（权威，优先于编号推导）
                    section_to_chapter.setdefault(sid, entry["chapterId"])
        by_section[str(section_id)] = entry
        for target in entry["unlockSections"]:
            prerequisites.setdefault(str(target), set()).add(section_id)

    # 小节布局（分支章的剧情树：坐标 + 连线 + 图标）
    section_meta = {}
    for key, row in tables["section"].items():
        section_id = as_int(row.get("sectionId") or key)
        if not section_id:
            continue
        connect = []
        for token in str(row.get("connectPointIds") or "").split(","):
            token = token.strip()
            if token.isdigit():
                connect.append(int(token))
        section_meta[str(section_id)] = {
            "sectionId": section_id,
            "title": row.get("title"),
            "x": as_int(row.get("pointX")),
            "y": as_int(row.get("pointY")),
            "connect": connect,
            "iconId": as_int(row.get("iconId")),
            "parameter": as_int(row.get("parameter")),
            "secret": bool(row.get("secret")),
            "chapterId": None,
        }

    # 章归属：优先用官方 completedChapter.chapterId 查表（权威），
    # 第二部（1021xx-1033xx）的 questType 是 None，只靠编号推导会漏；
    # 没有官方归属时才退回 sectionId 编码规则兜底。
    for key, row in tables["section"].items():
        sid = as_int(row.get("sectionId") or key)
        if not sid:
            continue
        official = section_to_chapter.get(sid)
        if official is not None:
            chapter_sections.setdefault(str(official), set()).add(sid)
            continue
        if not str(sid).startswith("10"):
            continue
        chapter_id = (sid // 100) % 100
        chapter_sections.setdefault(str(chapter_id), set()).add(sid)

    chapters = {}
    chapter_table = tables.get("chapter") or {}
    for key, row in chapter_table.items():
        chapter_id = as_int(row.get("chapterId") or key)
        if not chapter_id:
            continue
        required_ids = sorted(required_sections.get(str(chapter_id), set()))
        chapter_section_ids = sorted(chapter_sections.get(str(chapter_id), set()) | set(required_ids))
        layout = []
        for sid in chapter_section_ids:
            meta = section_meta.get(str(sid))
            if not meta or meta["x"] is None or meta["y"] is None:
                continue
            meta = dict(meta)
            meta["chapterId"] = chapter_id
            layout.append(meta)
        layout.sort(key=lambda item: (item["y"], item["x"], item["sectionId"]))
        chapters[str(chapter_id)] = {
            "chapterId": chapter_id,
            "layout": layout,
            "chapterNo": as_int(row.get("chapterNo")),
            "chapterNoForView": row.get("chapterNoForView"),
            "chapterType": row.get("chapterType"),
            "partNo": as_int(row.get("partNo")),
            "questType": row.get("questType"),
            "title": row.get("title"),
            "sectionCount": as_int(row.get("sectionCount")),
            "sections": chapter_section_ids,
            "requiredSections": required_ids,
        }

    # 章级前置：通关某一节会解锁哪些章 → 那些章的前置就是这一节所在的章
    chapter_prereq = {}
    for key, entry in by_section.items():
        source = entry.get("chapterId")
        for target in entry.get("unlockChapters") or []:
            if source and target and int(source) != int(target):
                chapter_prereq.setdefault(str(int(target)), set()).add(int(source))

    # 数据里没有 unlockChapters 的章节（支线第 4 章以后是典型）不会被上面扫到，
    # 但它们在同部内章号连续，前置就是「同 partNo + 同 questType 的上一章」。
    # 不补这一层，整章通关时推不出下一章入口、整章回退也递归不到后续章。
    #
    # 注意章号会重复：partNo=3 里「现代神滨篇」是章 1..8（id 34..41），
    # 而「Scene0」也是章 1（id 42）。所以按已存在的 chapterPrerequisites
    # 先切出「连续段」，只在段内接续，避免把 42 当前置塞给 35。
    by_sequence = {}
    for key, meta in chapters.items():
        if not isinstance(meta, dict):
            continue
        part = meta.get("partNo")
        number = meta.get("chapterNo")
        quest_type = meta.get("questType")
        if part is None or not number:
            continue
        by_sequence.setdefault((part, quest_type, int(number)), []).append(int(key))

    # 已知前置关系给出段边界：被别的章明确指认为子章的，说明它属于那一支
    def in_same_run(previous_id, chapter_id):
        """两个章号相邻的候选，是否属于同一条连续链。"""
        previous_ids = {previous_id}
        # 上一章的章号若比当前大（说明是另一段重新计数），不算连续
        prev_meta = chapters.get(str(previous_id)) or {}
        curr_meta = chapters.get(str(chapter_id)) or {}
        return (prev_meta.get("partNo") == curr_meta.get("partNo")
                and prev_meta.get("questType") == curr_meta.get("questType")
                and prev_meta.get("chapterNo") == curr_meta.get("chapterNo") - 1)

    for (part, quest_type, number), chapter_ids in by_sequence.items():
        if len(chapter_ids) != 1:
            # 章号重复的组（如 partNo=3 的两个「章 1」）不参与自动接续
            continue
        chapter_id = chapter_ids[0]
        if str(chapter_id) in chapter_prereq:
            continue
        previous_ids = by_sequence.get((part, quest_type, number - 1)) or []
        if len(previous_ids) != 1:
            continue
        previous = previous_ids[0]
        if previous != chapter_id and in_same_run(previous, chapter_id):
            chapter_prereq.setdefault(str(chapter_id), set()).add(previous)

    unlocks_path = os.path.join(out_dir, "unlocks.json")
    size = dump(unlocks_path, {
        "bySection": by_section,
        "prerequisites": {key: sorted(value) for key, value in prerequisites.items()},
        "chapters": chapters,
        "chapterPrerequisites": {key: sorted(value) for key, value in chapter_prereq.items()},
        "counts": {"sections": len(by_section), "prerequisiteEdges": sum(len(v) for v in prerequisites.values()),
                   "chapters": len(chapters), "chapterEdges": sum(len(v) for v in chapter_prereq.values())},
    })
    print("unlocks.json sections=%d chapters=%d bytes=%d" % (len(by_section), len(chapters), size))

    # 完整任务表
    quests = {}
    for key, row in (tables.get("questBattle") or {}).items():
        quest_id = as_int(row.get("questBattleId") or key)
        if not quest_id:
            continue
        missions = []
        for index in range(1, 4):
            master = row.get("missionMaster%d" % index)
            missions.append({
                "code": as_int(row.get("mission%d" % index)),
                "name": (master or {}).get("name") if isinstance(master, dict) else None,
                "description": (master or {}).get("description") if isinstance(master, dict) else None,
            })
        quests[str(quest_id)] = {
            "questBattleId": quest_id,
            "sectionId": as_int(row.get("sectionId")),
            "sectionIndex": as_int(row.get("sectionIndex")),
            "questBattleType": row.get("questBattleType"),
            "bossFlag": bool(row.get("bossFlag")),
            "ap": as_int(row.get("consumeType") and 0 or 0) or None,
            "exp": as_int(row.get("exp")),
            "riche": as_int(row.get("riche")),
            "missions": missions,
        }
    quests_path = os.path.join(out_dir, "quests-full.json")
    size = dump(quests_path, {"quests": quests,
                              "counts": {"quests": len(quests), "source": "catalog MCATBIN1"}})
    print("quests-full.json quests=%d bytes=%d" % (len(quests), size))
    return 0


if __name__ == "__main__":
    sys.exit(main())
