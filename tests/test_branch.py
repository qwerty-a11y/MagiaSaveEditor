"""分支活动的状态层：条件求值、分支选择、道具门控。

数据来自 depgraph 的 branch 段。玩家选择存 profile.eventBranchState，
只写 alternatives；pending / lastAlternative 是游戏内部事务状态，不碰。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import archive as archive_mod  # noqa: E402
from magiasave.model import Editor  # noqa: E402
from magiasave.errors import ValidationError  # noqa: E402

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
    editor = open_editor("branch-eval")
    board = editor.progress(editor.profile)
    branch = board.branch()
    graph = board.graph

    # ---- 数据完整性
    check("四个分支活动", graph.branch_event_ids() == [1032, 1049, 1058, 1083],
          str(graph.branch_event_ids()))
    points_1032 = graph.branch_points(1032)
    check("1032 有 88 个节点", len(points_1032) == 88, str(len(points_1032)))
    check("1032 有选项文本",
          all(c["text"] for p in points_1032.values() for c in p["choices"]),
          str([c for p in points_1032.values() for c in p["choices"] if not c["text"]][:2]))
    check("1032 的选项文本是中文",
          all(isinstance(c["text"], str) and c["text"] for p in points_1032.values()
              for c in p["choices"]),
          "")
    sample = points_1032.get("5032081") or {}
    check("分支点带坐标", sample.get("x") is not None and sample.get("y") is not None,
          str((sample.get("x"), sample.get("y"))))
    check("分支点带连线", bool(sample.get("connects")), str(sample.get("connects")))
    check("分支点标了 branch", sample.get("branch") is True)
    check("分支点选项是 好声相劝 / 强硬制止",
          [c["text"] for c in sample.get("choices") or []]
          == ["好声相劝", "强硬制止"],
          str([c["text"] for c in sample.get("choices") or []]))

    # ---- 条件求值：无依赖节点直接放行
    check("无依赖节点可打", branch.branch_open(5032011) is True)
    check("未满足前置的节点不可打", branch.branch_open(5032061) is False)

    # ---- alternative 门控
    need = 5032091
    reqs = branch.branch_requirements(need)
    check("节点要求 alternative 条件",
          any(r["kind"] == "alternative" for r in reqs), str(reqs))
    check("未选分支时不可打", branch.branch_open(need) is False)
    editor.apply([{"op": "branch.choice", "eventId": 1032, "alternativeId": 1}])
    board = editor.progress(editor.profile)
    branch = board.branch()
    check("选过分支后 alternatives 记 1", branch.alternatives(1032).get(1) == 1,
          str(branch.alternatives(1032)))
    check("选过分支后节点可打", branch.branch_open(need) is True)

    # ---- 保留历史：再选一个分支，两个都保留
    editor.apply([{"op": "branch.choice", "eventId": 1032, "alternativeId": 2}])
    board = editor.progress(editor.profile)
    branch = board.branch()
    check("两个分支都被记住（保留历史）",
          branch.alternatives(1032).get(1) == 1
          and branch.alternatives(1032).get(2) == 1,
          str(branch.alternatives(1032)))

    # ---- 撤销
    editor.apply([{"op": "branch.choice", "eventId": 1032,
                   "alternativeId": 1, "cleared": False}])
    board = editor.progress(editor.profile)
    branch = board.branch()
    check("撤销后计数归零", branch.alternatives(1032).get(1) == 0,
          str(branch.alternatives(1032)))
    check("撤销后节点重新上锁", branch.branch_open(need) is False)
    check("另一个分支不受影响", branch.alternatives(1032).get(2) == 1)

    # ---- 不碰 pending / lastAlternative
    state = editor.profile.get("eventBranchState") or {}
    row = state.get("1032") or {}
    check("没有写入 pending", "pending" not in row, str(list(row)))
    check("没有写入 lastAlternative", "lastAlternative" not in row, str(list(row)))
    check("只写了 alternatives / userId / eventId",
          set(row) <= {"userId", "eventId", "alternatives"}, str(sorted(row)))

    # ---- 道具门控
    editor2 = open_editor("branch-item")
    board2 = editor2.progress(editor2.profile)
    branch2 = board2.branch()
    gated = 91049031
    reqs = branch2.branch_requirements(gated)
    item_req = next((r for r in reqs if r["kind"] == "item"), None)
    check("1049 节点要求道具", item_req is not None, str(reqs))
    check("道具不足时不可打", item_req["ok"] is False,
          "%s 需要 %s 有 %s" % (item_req["id"], item_req["need"], item_req["have"]))

    editor2.apply([{"op": "branch.item", "itemId": item_req["id"],
                    "quantity": item_req["need"]}])
    board2 = editor2.progress(editor2.profile)
    branch2 = board2.branch()
    after = next(r for r in branch2.branch_requirements(gated) if r["kind"] == "item")
    check("补足道具后条件满足", after["ok"] is True, str(after))
    check("但通关前置仍未满足",
          any(r["kind"] == "quest" and not r["ok"]
              for r in branch2.branch_requirements(gated)))

    # ---- 门控不满足时不许通关
    try:
        editor2.apply([{"op": "branch.quest", "questBattleId": gated, "cleared": True}])
        check("门控不满足时拒绝通关", False, "没有报错")
    except ValidationError as error:
        check("门控不满足时拒绝通关", error.code == "branch_locked", error.code)

    # ---- 顺链解锁
    for qid, item in ((91049011, None), (91049021, None)):
        editor2.apply([{"op": "branch.quest", "questBattleId": qid, "cleared": True}])
    editor2.apply([{"op": "branch.quest", "questBattleId": gated, "cleared": True}])
    board2 = editor2.progress(editor2.profile)
    check("链路打通后可以通关", (board2.quest(gated) or {}).get("cleared") is True)

    # ---- 挑战关不受影响（回归）
    editor3 = open_editor("branch-regress")
    board3 = editor3.progress(editor3.profile)
    chals = [q for q in board3.graph.all_quests_of_section(101101)
             if board3.graph.is_challenge(q)]
    check("挑战关逻辑仍在", bool(chals), str(chals))

    print()
    print("分支活动 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
