"""分支活动的状态层：条件求值 + 分支选择。

数据来自 depgraph 的 branch 段（导出时从 eventBranchEvents 整理）。
运行时的玩家选择存在 profile.eventBranchState[eventId].alternatives，
这是 profile 顶层字段，不在 state 里。

只写 alternatives。pending 和 lastAlternative 是游戏的内部状态：
  pending          未完成的选择事务，写了等于把存档卡在"等选择"
  lastAlternative  最后一次选择的幂等快照，改了就破坏重试语义
"""


class BranchBoard:
    """分支活动的条件判定与状态写入。

    不直接持有 state，靠宿主 board 提供：
      cleared_quests()   已通关的战斗集合
      store              用来读写 profile 顶层字段之外的东西
      profile            整个 profile（eventBranchState 在这里）
    """

    def __init__(self, board):
        self.board = board
        self.graph = board.graph
        self.profile = board.profile
        self.state = board.profile

    # ------------------------------------------------ eventBranchState
    def _event_state(self, event_id, create=False):
        holder = self.state.get("eventBranchState")
        if holder is None:
            if not create:
                return None
            holder = self.state["eventBranchState"] = {}
        key = str(int(event_id))
        row = holder.get(key)
        if row is None:
            if not create:
                return None
            row = holder[key] = {
                "userId": (self.profile.get("state") or {})
                          .get("gameUser", {}).get("userId"),
                "eventId": int(event_id),
                "alternatives": {},
            }
        return row

    def alternatives(self, event_id):
        """这个活动每个分支被选过几次。{alternativeId: count}"""
        row = self._event_state(event_id) or {}
        raw = row.get("alternatives") or {}
        out = {}
        for key, value in raw.items():
            try:
                out[int(key)] = int(value)
            except (TypeError, ValueError):
                continue
        return out

    def chosen(self, event_id):
        """被选过的分支 id 集合（count > 0）。"""
        return {alt for alt, count in self.alternatives(event_id).items() if count > 0}

    # ------------------------------------------------ 条件求值
    def _item_quantity(self, item_id):
        for row in self.profile.get("state", {}).get("userItemList") or []:
            if str(row.get("itemId")) == str(item_id):
                try:
                    return int(row.get("quantity") or 0)
                except (TypeError, ValueError):
                    return 0
        return 0

    def branch_requirements(self, quest_id):
        """这一关还缺哪些条件。返回 [{kind, id, need, have, ok, text}]。

        空列表 = 全部满足（或者不是分支活动的关卡）。
        求值规则照搬游戏 event-branch.js 的 conditions()/available()：
          三种条件各自求值，然后按 operand 合并（AND 全真 / OR 任一真）。
        """
        point = self.graph.branch_point(quest_id)
        if point is None:
            return []
        event_id = self.graph.branch_of_quest(quest_id)
        chosen = self.chosen(event_id) if event_id is not None else set()
        cleared = self.board.cleared_quests()
        items = []
        for need in point.get("requires") or []:
            kind = need.get("kind")
            ident = need.get("id")
            if kind == "quest":
                ok = int(ident) in cleared if ident is not None else False
                items.append({
                    "kind": "quest", "id": ident, "need": True,
                    "have": ok, "ok": ok,
                    "text": "通关 %s" % ident,
                })
            elif kind == "item":
                want = int(need.get("quantity") or 1)
                have = self._item_quantity(ident)
                items.append({
                    "kind": "item", "id": ident, "need": want, "have": have,
                    "ok": have >= want,
                    "text": "持有 %s ×%d（当前 %d）" % (ident, want, have),
                })
            elif kind == "alternative":
                ok = int(ident) in chosen if ident is not None else False
                label = self.alternative_label(event_id, ident)
                items.append({
                    "kind": "alternative", "id": ident, "need": True,
                    "have": ok, "ok": ok, "label": label,
                    "text": "选择「%s」" % label,
                })
        return items

    def alternative_label(self, event_id, alternative_id):
        """选项编号对应的选项文本。取不到就退回编号。"""
        want = int(alternative_id)
        for point in self.graph.branch_points(event_id).values():
            for choice in point.get("choices") or []:
                if int(choice.get("alternativeId") or 0) == want and choice.get("text"):
                    return choice["text"]
        return "#%d" % want

    def branch_open(self, quest_id):
        """这一关现在能不能打。

        没有 requires 的节点直接放行（游戏里 !a.length 也返回 true）。
        OR 只需要任一满足，AND 需要全满足。
        """
        point = self.graph.branch_point(quest_id)
        if point is None:
            return True
        items = self.branch_requirements(quest_id)
        if not items:
            return True
        if (point.get("operand") or "AND").upper() == "OR":
            return any(item["ok"] for item in items)
        return all(item["ok"] for item in items)

    def branch_accessible(self, event_id):
        """这个活动里当前可打的关卡 id 列表。"""
        out = []
        for quest_id in self.graph.branch_points(event_id):
            if self.branch_open(int(quest_id)):
                out.append(int(quest_id))
        return sorted(out)

    # ------------------------------------------------ 写入
    def choose(self, event_id, alternative_id):
        """把某个分支记为"选过"。只累加 alternatives，不碰 pending/lastAlternative。

        游戏里是 count += 1，保留历史选择（重打可以选别的，两边都 > 0）。
        返回 (changed, before, after)。
        """
        alt = int(alternative_id)
        row = self._event_state(event_id, create=True)
        before = dict(row.get("alternatives") or {})
        current = int(before.get(str(alt)) or 0)
        if current:
            return False, before, dict(before)
        row["alternatives"][str(alt)] = 1
        after = dict(row.get("alternatives") or {})
        return True, before, after

    def unchoose(self, event_id, alternative_id):
        """撤销一个分支选择（编辑器独有能力，游戏里没有）。

        游戏只有累加；编辑器要能退回去，所以把计数清零而不是删键，
        保持 alternatives 的结构稳定。
        """
        alt = int(alternative_id)
        row = self._event_state(event_id)
        if row is None:
            return False
        current = int((row.get("alternatives") or {}).get(str(alt)) or 0)
        if not current:
            return False
        row["alternatives"][str(alt)] = 0
        return True

    def set_item_quantity(self, item_id, quantity):
        """改活动道具数量。道具行不存在就建。返回 (changed, before, after)。"""
        rows = self.profile.setdefault("state", {}).setdefault("userItemList", [])
        want = max(0, int(quantity))
        for row in rows:
            if str(row.get("itemId")) == str(item_id):
                try:
                    before = int(row.get("quantity") or 0)
                except (TypeError, ValueError):
                    before = 0
                if before == want:
                    return False, before, want
                row["quantity"] = want
                return True, before, want
        state = self.profile.get("state") or {}
        user = (state.get("gameUser") or {}).get("userId")
        rows.append({"itemId": str(item_id), "quantity": want, "userId": user})
        return True, 0, want
