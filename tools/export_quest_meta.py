#!/usr/bin/env python3
"""从 MCATBIN1 导出小节标题与战斗元数据（活动页显示名称用）。

还原典编辑器只需要 ID 就能改状态，但界面必须显示游戏内的名字，否则全是编号。
MCATBIN1 的 tables.section 有章节标题与类型参数，tables.questBattle 有难度、
Boss 标记与任务条件文本——这里把这两张表里界面要用到的字段单独导出，供
build_event_catalog.py 离线使用（不必每次重新解 60MB 的 catalog）。

输出 data/quest-meta.json:
  sections: {sectionId: {title, parameter, index, questType, openDate}}
  quests:   {questBattleId: {sectionId, sectionIndex, difficulty, boss, type,
                            missions[3], exp, riche, consume, limitTurn}}

用法：
  python tools/export_quest_meta.py --full-catalog path/to/catalog.json
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_compact_catalog import CompactCatalog  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value == int(value):
        return int(value)
    if isinstance(value, int):
        return value
    return None


def text(value):
    return value if isinstance(value, str) and value else None


def mission_of(row, index):
    master = row.get("missionMaster%d" % index)
    code = row.get("mission%d" % index)
    return {
        "code": text(code),
        "description": text((master or {}).get("description")) if isinstance(master, dict) else None,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出小节与战斗元数据")
    parser.add_argument("--full-catalog", required=True, help="MCATBIN1 catalog.json")
    parser.add_argument("--out", default=os.path.join(ROOT, "data", "quest-meta.json"))
    args = parser.parse_args(argv)

    with open(args.full_catalog, "rb") as handle:
        blob = handle.read()
    tables = CompactCatalog(blob).root_value().get("tables") or {}

    sections = {}
    for key, row in (tables.get("section") or {}).items():
        if not isinstance(row, dict):
            continue
        section_id = as_int(row.get("sectionId")) or as_int(key)
        if not section_id:
            continue
        sections[str(section_id)] = {
            "title": text(row.get("title")),
            "parameter": text(row.get("parameter")),
            "index": as_int(row.get("genericIndex")),
            "questType": text(row.get("questType")),
            "openDate": text(row.get("openDate")),
        }

    quests = {}
    for key, row in (tables.get("questBattle") or {}).items():
        if not isinstance(row, dict):
            continue
        quest_id = as_int(row.get("questBattleId")) or as_int(key)
        if not quest_id:
            continue
        quests[str(quest_id)] = {
            "sectionId": as_int(row.get("sectionId")),
            "sectionIndex": as_int(row.get("sectionIndex")),
            "difficulty": as_int(row.get("difficulty")),
            "boss": bool(row.get("bossFlag")),
            "type": text(row.get("questBattleType")),
            "consume": text(row.get("consumeType")),
            "exp": as_int(row.get("exp")),
            "riche": as_int(row.get("riche")),
            "limitTurn": as_int(row.get("limitTurn")),
            "title": text(row.get("title")),
            "missions": [mission_of(row, i) for i in (1, 2, 3)],
        }

    payload = {"sections": sections, "quests": quests,
               "counts": {"sections": len(sections), "quests": len(quests)}}
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
    size = os.path.getsize(args.out)
    print("quest-meta.json sections=%d quests=%d bytes=%d"
          % (len(sections), len(quests), size))
    with_title = sum(1 for row in sections.values() if row["title"])
    print("  带标题小节 %d / %d" % (with_title, len(sections)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
