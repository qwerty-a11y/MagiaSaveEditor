"""冒烟测试：前端每个页面依赖的接口都必须能返回 200。

这一套是为了兜住「重构删掉了某个属性/方法，但只有点到那个页面才炸」的情况
——ROOT_SECTIONS 那次就是章节地图页挂了而单测全绿。

覆盖：server.py 里全部 view 路由 + 主要编辑入口 + 前端渲染所需字段。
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


def editor():
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, "smoke.zip")
    archive_mod.SlotArchive.load(SAMPLE).save(path)
    return Editor(archive_mod.SlotArchive.load(path))


def main():
    ed = editor()

    # 每个 (接口名, 调用, 必须包含的字段)
    # 调用写成 lambda，返回 dict。字段用来确认不是空壳。
    CASES = [
        ("overview", lambda: ed.overview(), ("player", "currency", "counts")),
        ("status", lambda: ed.status_view(), ("rows",)),
        ("arena", lambda: ed.arena_view(), ("rows",)),
        ("items", lambda: ed.items_view(None, 0, 20), ("rows", "total")),
        ("items-families", lambda: ed.item_families("player"), ("families",)),
        ("items-groups", lambda: ed.item_groups(None, "player"), ("groups",)),
        ("items-timelines", lambda: ed.item_timelines_view(), ("rows",)),
        ("charas", lambda: ed.charas_view(None, 0, 20), ("rows", "total")),
        ("chara-catalog", lambda: ed.chara_catalog(None, 0, 20), ("rows",)),
        ("pieces", lambda: ed.pieces_view(None, 0, 20), ("rows", "total")),
        ("piece-catalog", lambda: ed.piece_catalog(None, 0, 10), ("rows",)),
        ("decks", lambda: ed.decks_view(), ("decks",)),
        ("formations", lambda: ed.formations_view(), ("rows",)),
        ("events", lambda: ed.events_view(None, None, None, 0, 20), ("rows", "total")),
        ("chapters", lambda: ed.chapters_view(), ("rows", "total")),
        ("challenges", lambda: ed.challenges_view(), ("groups",)),
        ("gifts", lambda: ed.gifts_view(), ("groups",)),
        ("quests-tree", lambda: ed.quest_tree(None, None, False), ("parts",)),
        ("section-tree", lambda: ed.section_tree(None, False), ("parts",)),
        ("materials", lambda: ed.materials_view(), ("rows",)),
        ("raw", lambda: ed.raw("state.gameUser"), ("value",)),
    ]

    for name, call, fields in CASES:
        try:
            data = call()
        except Exception as exc:  # noqa: BLE001
            check("接口 %s 可调用" % name, False, "%s: %s" % (type(exc).__name__, exc))
            continue
        missing = [f for f in fields if f not in (data or {})]
        check("接口 %s 可调用" % name, not missing,
              "缺字段 %s" % missing if missing else "%d 个键" % len(data or {}))

    # 需要参数的接口：用真实 id 打一遍
    chara_row = ed.rows("userCharaList")[0]
    chara_id = chara_row.get("charaId")
    card_uid = chara_row.get("userCardId")
    PARAM_CASES = [
        ("chara", lambda: ed.chara_detail(card_uid, chara_id), ()),
        ("attribute", lambda: ed.attribute_view(chara_id), ()),
        ("awakening", lambda: ed.awakening_view(card_uid, chara_id), ()),
        ("stories", lambda: ed.stories_view(chara_id), ()),
        ("piece", lambda: ed.piece_detail(ed.rows("userPieceList")[0].get("id")), ()),
        ("piece-master", lambda: ed.piece_master_view(
            ed.rows("userPieceList")[0].get("pieceId")), ()),
        ("section", lambda: ed.section_detail(
            ed.rows("userSectionList")[0].get("sectionId")), ()),
        ("section-tree", lambda: ed.section_tree(None, True), ()),
    ]
    for name, call, _fields in PARAM_CASES:
        try:
            data = call()
            check("接口 %s 可调用" % name, isinstance(data, dict) and bool(data),
                  "%d 个键" % len(data or {}))
        except Exception as exc:  # noqa: BLE001
            check("接口 %s 可调用" % name, False,
                  "%s: %s" % (type(exc).__name__, exc))

    # 章节地图：ROOT_SECTIONS 那次就是这里挂的
    chapters = ed.chapters_view()["rows"]
    map_fail = []
    for row in chapters[:6]:
        try:
            data = ed.chapter_map(row["chapterId"])
            if not isinstance(data, dict):
                map_fail.append((row["chapterId"], "返回不是 dict"))
        except Exception as exc:  # noqa: BLE001
            map_fail.append((row["chapterId"], "%s: %s" % (type(exc).__name__, exc)))
    check("章节地图全部可打开", not map_fail, str(map_fail[:3]))

    # 活动详情：每种族各打一个
    events = ed.events_view(None, None, None, 0, 500)["rows"]
    families = {}
    for row in events:
        families.setdefault(row["family"], row["key"])
    event_fail = []
    for family, key in families.items():
        try:
            data = ed.event_detail(key)
            if not isinstance(data, dict):
                event_fail.append((key, "返回不是 dict"))
        except Exception as exc:  # noqa: BLE001
            event_fail.append((key, "%s: %s" % (type(exc).__name__, exc)))
    check("每种活动族的详情可打开", not event_fail,
          "%d 族，失败 %s" % (len(families), event_fail[:3]))

    # 类常量必须都在（重构删掉 ROOT_SECTIONS 导致章节地图崩）
    for name in ("ROOT_SECTIONS", "PROTECTED_CHARA_IDS", "SPIRIT_FIELDS",
                 "CHALLENGE_TABLES", "ARENA_STATE_FIELDS", "ARENA_USER_FIELDS"):
        check("类常量 %s 存在" % name, hasattr(Editor, name),
              "" if hasattr(Editor, name) else "被删掉了")

    print()
    print("接口冒烟 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
