"""推论同步：把事实层推导成 `userChapterList` 与入口 `canPlay`。

这是「章 / 话 / 节 / 战斗」四条路径共用的唯一实现。谁改了事实，`ProgressStore.dirty`
就是真；`apply()` 看到脏就跑一次 `sync`，与操作名无关，也不需要比对整表。
"""

from .progress import ProgressStore


class ProgressSync:
    """把事实推导成推论，写回 `userChapterList` 与入口小节。"""

    def __init__(self, graph, store, state, stamp=None):
        self.graph = graph
        self.store = store
        self.state = state
        self.stamp = stamp
        self.changed = []

    # ---- 读事实
    def cleared_sections(self):
        out = set()
        for row in self.store.all_of(ProgressStore.SECTION):
            if row.get("cleared") is True:
                out.add(int(row.get("sectionId")))
        return out

    def chapter_rows(self):
        rows = self.state.get("userChapterList")
        if rows is None:
            rows = self.state["userChapterList"] = []
        index = {}
        for data in rows:
            cid = data.get("chapterId")
            if cid is not None:
                index[int(cid)] = data
        return rows, index

    # ---- 写推论
    def sync(self, keep_transient=False):
        """跑一次完整推导，返回各类改动计数。

        顺序：先算完成度 → 落章节标志 → 开/收入口 → 清掉本会话补出的空壳行。
        清理放最后，因为它要看「打开存档时有哪些行」，与推论无关。

        keep_transient=True 时跳过清理：显式补行（*.ensure）补出来的行是玩家
        明确要的，不能当成「凑状态补的空壳」删掉。
        """
        cleared = self.cleared_sections()
        completion = self.graph.completion_map(cleared)
        chapters = self.sync_chapters(completion)
        entrances = self.sync_entrances(completion)
        dropped = 0 if keep_transient else self.drop_transient_rows()
        return {"chapters": chapters, "entrances": entrances, "dropped": dropped}

    def drop_transient_rows(self):
        """删掉「打开存档时没有、现在也不该存在」的空壳行。

        判定只有一条：不在基线里，且未通关（入口另有豁免，见 sync_entrances）。
        这样「整章通关 → 整章回退」能逐字节还原。
        """
        baseline_state = (getattr(self.store, "baseline", None) or {}).get("state") or {}
        base_sections = {int(r.get("sectionId")) for r in
                         (baseline_state.get("userSectionList") or [])
                         if r.get("sectionId") is not None}
        base_quests = {int(r.get("questBattleId")) for r in
                       (baseline_state.get("userQuestBattleList") or [])
                       if r.get("questBattleId") is not None}
        # 直接读 state 的当前内容（sync_entrances 刚改过 canPlay），
        # 不用 store 的 Row 缓存，避免读到收回前的旧值。
        # 入口集合：只有章节第一话算入口，这些可以因为「本章全通」而保留；
        # 非入口的 canPlay=True 不能作为保留理由（那是建行时顺手给的默认值）。
        entrance_ids = {sections[0] for cid in self.graph.chapters
                        for sections in [self.graph.sections_of(int(cid))] if sections}
        dropped = 0
        if base_sections:
            keep = []
            for row in self.state.get("userSectionList") or []:
                sid = int(row.get("sectionId") or 0)
                if (sid in base_sections or row.get("cleared") is True
                        or (sid in entrance_ids and row.get("canPlay") is True)):
                    keep.append(row)
                else:
                    dropped += 1
            if dropped:
                self.state["userSectionList"] = keep
        quest_dropped = 0
        if base_quests:
            keep = []
            for row in self.state.get("userQuestBattleList") or []:
                qid = int(row.get("questBattleId") or 0)
                if qid in base_quests or row.get("cleared") is True:
                    keep.append(row)
                else:
                    quest_dropped += 1
            if quest_dropped:
                self.state["userQuestBattleList"] = keep
        return dropped + quest_dropped

    def sync_chapters(self, completion):
        """章节 cleared = 该章所有小节是否通关。只写原本存在的键。"""
        rows, index = self.chapter_rows()
        touched = 0
        for chapter_id, done in completion.items():
            data = index.get(chapter_id)
            if data is None:
                if not done:
                    continue
                data = {"chapterId": chapter_id, "cleared": False}
                if self.stamp:
                    data["createdAt"] = self.stamp
                rows.append(data)
                index[chapter_id] = data
                touched += 1
            if data.get("cleared") != done:
                data["cleared"] = done
                touched += 1
            if done:
                if "clearedAt" in data and not data.get("clearedAt") and self.stamp:
                    data["clearedAt"] = self.stamp
                if "canPlay" in data and data.get("canPlay") is not True:
                    data["canPlay"] = True
            elif data.get("clearedAt") is not None:
                data["clearedAt"] = None
        if touched:
            self.changed.append("state.userChapterList")
        return touched

    def sync_entrances(self, completion):
        """入口 canPlay：本章全通 ⇒ 下一章第一话可玩。"""
        wanted = self.graph.wanted_entrances(completion)
        touched = 0
        for sid in sorted(wanted):
            row = self.store.find(ProgressStore.SECTION, sid)
            if row is None:
                row = self.store.ensure(ProgressStore.SECTION, sid,
                                        self._section_prefix())
            if row.get("canPlay") is not True:
                row.set("canPlay", True)
                touched += 1
        # 收回：只动「确实是章节入口、且它的前置章确实都没通」的小节。
        #
        #  - 活动小节（博物馆 REG_ACC、活动塔、魔女战等）不属于任何主线章节，
        #    它们的 canPlay 由活动自己的规则管，这里不碰；
        #  - 现代神滨篇 / scene0 这类「没有章级前置」的独立章，可能被玩家正常
        #    推进到，也不能凭推论把它关掉。
        entrance_owner = {}
        for cid in self.graph.chapters:
            sections = self.graph.sections_of(int(cid))
            if sections:
                entrance_owner[sections[0]] = int(cid)
        baseline = self._baseline_sections()
        for row in self.store.all_of(ProgressStore.SECTION):
            sid = int(row.get("sectionId"))
            owner = entrance_owner.get(sid)
            if owner is None or sid in wanted:
                continue
            if row.get("cleared") is True or row.get("canPlay") is not True:
                continue
            if baseline.get(sid, {}).get("canPlay") is True:
                continue
            # 只有「所有前置章都没通关」才收——说明这个入口是推论开出来的
            parents = self.graph.parents_of(owner)
            if not parents:
                continue
            if any(completion.get(pid) for pid in parents):
                continue
            row.set("canPlay", False)
            touched += 1
        return touched

    def _section_prefix(self):
        user = self.state.get("gameUser") or {}
        data = {"canPlay": True, "cleared": False}
        if user.get("userId"):
            data["userId"] = user["userId"]
        if self.stamp:
            data["createdAt"] = self.stamp
        return data

    def _baseline_sections(self):
        state = (getattr(self.store, "baseline", None) or {}).get("state") or {}
        out = {}
        for row in (state.get("userSectionList") or []):
            sid = row.get("sectionId")
            if sid is not None:
                out[int(sid)] = row
        return out
