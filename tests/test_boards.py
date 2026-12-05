"""板块架构的完整测试。

这一套不测具体功能，测的是**架构约束**是否成立：

  1. 每个板块都能独立构造、独立工作
  2. 板块之间只通过 peer 方法调用，不互掏表
  3. 所有 state 表的写入都经由板块（不在 model 里散落裸写）
  4. 板块边界正确：删角色只清自己的附属，队伍/战力交给 peer
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave.boards import build_boards  # noqa: E402
from magiasave.chaptergraph import ChapterGraph  # noqa: E402
from magiasave.store import StateStore  # noqa: E402

MODEL = os.path.join(ROOT, "magiasave", "model.py")
BOARDS = os.path.join(ROOT, "magiasave", "boards")


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def empty_state():
    return {
        "gameUser": {"userId": "u-1", "riche": 0},
        "user": {"loginName": "tester"},
        "userItemList": [], "userGiftList": [], "userStatusList": [],
        "userCardList": [], "userCharaList": [],
        "userCharaEnhancementCellList": [], "userCharaAtbEnhancementCellList": [],
        "userDoppelList": [], "userLive2dList": [],
        "userPieceList": [], "userDeckList": [], "userFormationSheetList": [],
        "userSectionList": [], "userQuestBattleList": [], "userChapterList": [],
        "userTotalForces": {"totalForces": 0},
    }


def make_boards(state):
    graph = ChapterGraph(json.load(open(os.path.join(ROOT, "data", "unlocks.json"),
                                        encoding="utf-8")))
    return build_boards(state, graph=graph, baseline={"state": {}}, stamp="2026/01/01 00:00:00")


def test_store():
    """最底层：只读写表，不含业务逻辑。"""
    state = {"items": [{"id": 1, "q": 10}]}
    store = StateStore(state)
    check("store 能读表", store.rows("items")[0]["id"] == 1)
    check("store 能查行", store.find("items", "id", 1)["q"] == 10)
    check("store 查不到返回 None", store.find("items", "id", 99) is None)
    row, created = store.ensure("items", "id", 2, {"q": 0})
    check("store 能建行", created and len(store.rows("items")) == 2)
    row["q"] = 5
    check("store 不拦业务字段", store.find("items", "id", 2)["q"] == 5)
    check("store 能删行", store.remove("items", "id", 2) and len(store.rows("items")) == 1)
    check("store 有标量接口",
          store.set("meta", "v", 3) and store.get("meta", "v") == 3)


def test_item_board():
    state = empty_state()
    boards = make_boards(state)
    item = boards["item"]
    item.set_item("YELL", 100)
    check("道具设置", item.amount("YELL") == 100)
    item.add_item("YELL", -30)
    check("道具增减", item.amount("YELL") == 70)
    item.add_item("YELL", -1000)
    check("道具不会减成负数", item.amount("YELL") == 0)
    item.set_gift(401, 5)
    check("礼物设置", int(item.gift(401)["quantity"]) == 5)
    item.set_money("riche", 999)
    check("货币（riche）走 gameUser", item.money("riche") == 999)
    item.set_money("MONEY", 12)
    check("货币（道具型）走 userItemList", item.money("MONEY") == 12)
    check("删道具", item.delete_item("YELL") and item.item("YELL") is None)


def test_status_board():
    state = empty_state()
    boards = make_boards(state)
    status = boards["status"]
    status.set_pair("AP", 50, "AP_MAX", 200)
    check("状态点当前值", status.point("AP") == 50)
    check("状态点上限值", status.point("AP_MAX") == 200)
    check("状态点幂等", status.set_pair("AP", 50, "AP_MAX", 200) == 0)


def test_card_board():
    state = empty_state()
    boards = make_boards(state)
    card = boards["card"]
    card.add({"id": "c1", "cardId": 10011, "level": 1, "attack": 10,
              "defense": 5, "hp": 20, "enabled": True})
    check("建卡", card.card("c1")["level"] == 1)
    check("改等级", card.set_field("c1", "level", 20))
    check("只读字段被板块拒绝", card.set_field("c1", "createdAt", "x") is False)
    check("白板可写", card.set_field("c1", "attack", 999))


def test_piece_board():
    state = empty_state()
    boards = make_boards(state)
    piece = boards["piece"]
    piece.add({"id": "p1", "pieceId": 1500, "level": 1, "lbCount": 0,
               "attack": 10, "defense": 5, "hp": 20})
    check("建结晶", piece.piece("p1")["level"] == 1)
    check("改突破", piece.set_field("p1", "lbCount", 2))
    check("白板可写（由 model 负责校验）", piece.set_field("p1", "attack", 100))


def test_chara_board_boundary():
    """核心：删角色时本板块只清自己的附属，队伍与战力交给 peer。"""
    state = empty_state()
    state["userCharaList"] = [
        {"charaId": 1001, "userCardId": "c-1001"},
        {"charaId": 1002, "userCardId": "c-1002"},
    ]
    state["userCardList"] = [
        {"id": "c-1001", "cardId": 10011, "attack": 100, "defense": 50, "hp": 200},
        {"id": "c-1002", "cardId": 10021, "attack": 80, "defense": 40, "hp": 160},
    ]
    state["userCharaEnhancementCellList"] = [
        {"charaId": 1001, "cellId": 1}, {"charaId": 1002, "cellId": 2}]
    state["userCharaAtbEnhancementCellList"] = [{"charaId": 1002, "cellId": 3}]
    state["userLive2dList"] = [{"charaId": 1002, "live2dId": "01"}]
    state["userDoppelList"] = [{"charaId": 1002, "doppelId": 1}]
    state["userDeckList"] = [
        {"deckType": 11, "userCardId1": "c-1001", "userCardId2": "c-1002"}]
    state["userTotalForces"]["totalForces"] = 630

    boards = make_boards(state)
    result = boards["chara"].remove(1002, protected=(1001,))

    check("角色行已删",
          [r["charaId"] for r in state["userCharaList"]] == [1001])
    check("卡片已删", [r["id"] for r in state["userCardList"]] == ["c-1001"])
    check("精神树已清",
          [r["charaId"] for r in state["userCharaEnhancementCellList"]] == [1001])
    check("属性格已清", state["userCharaAtbEnhancementCellList"] == [])
    check("衣装已清", state["userLive2dList"] == [])
    check("化身已清", state["userDoppelList"] == [])
    check("队伍引用由 peer 清掉（本板块不碰）",
          state["userDeckList"][0]["userCardId2"] is None
          and state["userDeckList"][0]["userCardId1"] == "c-1001",
          str(state["userDeckList"][0]))
    check("战力由 peer 重算",
          state["userTotalForces"]["totalForces"] == 350,
          str(state["userTotalForces"]))
    check("返回里标明哪些交给了 peer", set(result["peers"]) == {"deck", "forces"},
          str(result["peers"]))

    # 受保护角色不能删
    try:
        boards["chara"].remove(1001, protected=(1001,))
        check("受保护角色被拒", False, "没有抛异常")
    except PermissionError:
        check("受保护角色被拒", True)


def test_chara_board_source_has_no_foreign_tables():
    """chara.py 里不该出现队伍/战力的字段名——那属于 peer 的职责。"""
    src = open(os.path.join(BOARDS, "chara.py"), encoding="utf-8").read()
    forbidden = ("userCardId1", "userCardId2", "questPositionId",
                 "totalForces", "userDeckList\"", "userTotalForces\"")
    hits = [name for name in forbidden if name in src]
    # 允许出现 drop_card_references / recompute 这类方法名调用
    hits = [h for h in hits if ("board." + h) not in src]
    check("chara 板块不含队伍/战力字段名", not hits, str(hits))


def test_deck_board():
    state = empty_state()
    state["userDeckList"] = [
        {"deckType": 11, "userCardId1": "a", "userCardId2": "b"},
        {"deckType": 12, "userCardId1": "c", "userCardId2": None},
    ]
    boards = make_boards(state)
    deck = boards["deck"]
    check("查引用", len(deck.references_of("b")) == 1, str(deck.references_of("b")))
    cleared = deck.drop_card_references(["a", "c"])
    check("清引用", cleared == 2, str(cleared))
    check("被引用的格子已清空",
          state["userDeckList"][0]["userCardId1"] is None
          and state["userDeckList"][1]["userCardId1"] is None)


def test_forces_board():
    state = empty_state()
    state["userCharaList"] = [{"charaId": 1, "userCardId": "c1"}]
    state["userCardList"] = [{"id": "c1", "attack": 100, "defense": 50, "hp": 200}]
    state["userTotalForces"] = {"totalForces": 0}
    boards = make_boards(state)
    forces = boards["forces"]
    check("卡片战力求和", forces.card_sum(state["userCardList"][0]) == 350)
    forces.add(350)
    check("按增量加", forces.total() == 350)
    state["userCharaList"] = []
    check("重算归零", forces.recompute() == 0)


def test_progress_board():
    state = empty_state()
    boards = make_boards(state)
    progress = boards["progress"]
    touched = progress.set_chapter(22, True)
    check("整章设通有小节改动", touched > 0, str(touched))
    check("章节状态未写（要等 sync）", progress.chapter_row(22) is None)
    outcome = progress.sync()
    check("sync 推导出章节已通",
          progress.chapter_row(22)["cleared"] is True, str(outcome))
    check("sync 推出入口",
          progress.section(102301)["canPlay"] is True)
    second = progress.sync()
    check("sync 幂等",
          second == {"filled": 0, "chain": 0, "removed": 0,
                     "chapters": 0, "dropped": 0}, str(second))

    progress.set_chapter(22, False)
    progress.sync()
    check("回退后章节回退", progress.chapter_row(22)["cleared"] is False)


def test_boards_isolation():
    """每个板块只碰自己声明的表（除 peer 调用外）。"""
    # gameUser 是所有板块共享的（读 userId / riche），不算越界
    shared = {"gameUser", "user"}

    own = {
        "item": ["userItemList", "userGiftList", "gameUser"],
        "status": ["userStatusList"],
        "card": ["userCardList"],
        "piece": ["userPieceList"],
        "deck": ["userDeckList", "userFormationSheetList"],
        "forces": ["userTotalForces", "userCharaList", "userCardList"],
        "chara": ["userCharaList", "userCardList", "userCharaEnhancementCellList",
                  "userCharaAtbEnhancementCellList", "userLive2dList", "userDoppelList"],
        "progress": ["userSectionList", "userQuestBattleList", "userChapterList"],
    }
    all_tables = set()
    for tables in own.values():
        all_tables.update(tables)

    # 只算「真的读写表」的模式：find/ensure/remove/rows 传入了表名，
    # 或 state[...] 下标访问。单纯读 gameUser.userId 这种不算越界。
    access = re.compile(
        r'(?:find|ensure|remove|remove_where|rows|set)\(\s*"(\w+)"'
        r'|state\[\s*"(\w+)"\s*\]'
        r'|state\.get\(\s*"(\w+)"')
    offenders = []
    for name, tables in own.items():
        path = os.path.join(BOARDS, name + ".py")
        if not os.path.isfile(path):
            continue
        src = open(path, encoding="utf-8").read()
        used = set()
        for match in access.finditer(src):
            used.add(next(g for g in match.groups() if g))
        for table in used:
            if table in tables or table not in all_tables or table in shared:
                continue
            offenders.append((name, table))
    check("板块不越界引用别人的表", not offenders, str(offenders[:6]))


def test_model_uses_boards():
    """model.py 里的剧情/道具/卡片/结晶写入必须经板块，不能裸写 state。"""
    src = open(MODEL, encoding="utf-8").read()
    lines = src.split(chr(10))
    spans = []
    for i, line in enumerate(lines):
        m = re.match(r"    def (\w+)\(", line)
        if m:
            spans.append([m.group(1), i, len(lines)])
    for idx in range(len(spans) - 1):
        spans[idx][2] = spans[idx + 1][1]

    # 这些表的核心写入动作必须出现 self.board("...") 或 self.progress(
    GUARDED = {
        "item": ["userItemList", "userGiftList"],
        "status": ["userStatusList"],
        "card": ["userCardList"],
        "piece": ["userPieceList"],
        "progress": ["userSectionList", "userChapterList"],
    }
    # 只看「真的对这张表做写操作」的行，不看函数体里是否出现过表名
    # （快照、校验、白名单都只是读）
    offenders = []
    for fname, start, end in spans:
        if not fname.startswith("_op_"):
            continue
        body = chr(10).join(lines[start:end])
        if "self.board(" in body or "self.progress(" in body:
            continue
        for board_name, tables in GUARDED.items():
            for table in tables:
                # setdefault("表") 建表，或 state["表"] = ... 整表替换
                build = 'setdefault("%s"' % table
                replace = 'state["%s"] =' % table
                if build in body or replace in body:
                    offenders.append((fname, table))
    check("受影响 op 都经板块写入", not offenders, str(offenders[:8]))


def test_all_boards_constructible():
    """全部板块都能独立构造并给出基本响应。"""
    state = empty_state()
    boards = make_boards(state)
    expected = {"item", "status", "card", "piece", "deck", "forces", "chara", "progress"}
    check("板块齐全", set(boards) == expected, str(sorted(boards)))
    for name, board in boards.items():
        check("板块 %s 有 store" % name, getattr(board, "store", None) is not None)


def main():
    test_store()
    test_item_board()
    test_status_board()
    test_card_board()
    test_piece_board()
    test_chara_board_boundary()
    test_chara_board_source_has_no_foreign_tables()
    test_deck_board()
    test_forces_board()
    test_progress_board()
    test_boards_isolation()
    test_model_uses_boards()
    test_all_boards_constructible()
    print()
    print("板块架构 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
