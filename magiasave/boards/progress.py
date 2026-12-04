"""剧情进度板块：小节 / 战斗 / 章节。

这是「章 / 话 / 节 / 战斗」四条编辑路径共用的唯一实现，也是板块边界的一个例子：
本模块只关心剧情进度，碰别的板块（队伍、角色、道具）一律通过 peers 调用对方方法。

事实与推论
----------
`userSectionList` / `userQuestBattleList` 是事实；`userChapterList` 与入口
`canPlay` 是推论。推论由 `sync()` 按事实现算，不存标志、不存脏位——
`apply()` 每次收尾都调一次，成本是遍历已通关小节集合，量级 O(小节数)。
"""

MISSION_CLEARED = "CLEARED"
MISSION_NOT_CLEAR = "NON_CLEAR"
MISSION_NONE = "NONE"

SECTION_TABLE, SECTION_KEY = "userSectionList", "sectionId"
QUEST_TABLE, QUEST_KEY = "userQuestBattleList", "questBattleId"
CHAPTER_TABLE, CHAPTER_KEY = "userChapterList", "chapterId"

# 推论层的判定字段：清理空壳行时只看这些，不看业务字段
SECTION_STATE = ("cleared", "canPlay")
QUEST_STATE = ("cleared", "clearCount", "rewardDone",
               "firstClearedAt", "lastClearedAt",
               "missionStatus1", "missionStatus2", "missionStatus3")


class ProgressBoard:
    def __init__(self, store, graph, baseline=None, stamp=None, peers=None):
        self.store = store
        self.graph = graph
        self.baseline = baseline or {}
        self.stamp = stamp
        self.peers = peers or {}

    # ---- 事实层：读
    def section(self, section_id):
        return self.store.find(SECTION_TABLE, SECTION_KEY, int(section_id))

    def quest(self, quest_id):
        return self.store.find(QUEST_TABLE, QUEST_KEY, int(quest_id))

    def sections(self):
        return self.store.rows(SECTION_TABLE)

    def quests(self):
        return self.store.rows(QUEST_TABLE)

    def cleared_sections(self):
        return {int(row.get(SECTION_KEY)) for row in self.sections()
                if row.get("cleared") is True and row.get(SECTION_KEY) is not None}

    def cleared_quests(self):
        return {int(row.get(QUEST_KEY)) for row in self.quests()
                if row.get("cleared") is True and row.get(QUEST_KEY) is not None}

    # ---- 事实层：写（唯一入口）
    def _section_template(self, can_play):
        user = (self.store.state.get("gameUser") or {})
        data = {"canPlay": True if can_play is None else bool(can_play),
                "cleared": False}
        if user.get("userId"):
            data["userId"] = user["userId"]
        if self.stamp:
            data["createdAt"] = self.stamp
        return data

    def _quest_template(self):
        user = (self.store.state.get("gameUser") or {})
        data = {"cleared": False, "clearCount": 0, "rewardDone": False,
                "maxDamage": 0,
                "missionStatus1": MISSION_NOT_CLEAR,
                "missionStatus2": MISSION_NOT_CLEAR,
                "missionStatus3": MISSION_NOT_CLEAR}
        if user.get("userId"):
            data["userId"] = user["userId"]
        if self.stamp:
            data["createdAt"] = self.stamp
        return data

    def set_section(self, section_id, cleared=None, can_play=None, create=True):
        """设小节状态。返回是否有改动。"""
        row = self.section(section_id)
        if row is None:
            if not create or (cleared is not True and can_play is not True):
                return False
            row, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY, int(section_id),
                                       self._section_template(can_play))
        changed = False
        if cleared is not None and row.get("cleared") is not bool(cleared):
            row["cleared"] = bool(cleared)
            changed = True
        if can_play is not None and row.get("canPlay") is not bool(can_play):
            row["canPlay"] = bool(can_play)
            changed = True
        # 通关必然可玩
        if row.get("cleared") is True and row.get("canPlay") is not True:
            row["canPlay"] = True
            changed = True
        return changed

    def set_quest(self, quest_id, cleared=None, clear_count=None, reward_done=None,
                  missions=None, create=True):
        """设战斗状态。

        `clear_count` 只在显式给出时才写；`missions` 同理。这样回退一路
        `set_quest(cleared=False)` 不会顺手抹掉玩家真实的通关次数与任务达成记录
        ——那属于「不该由这次操作负责」的字段。
        """
        row = self.quest(quest_id)
        if row is None:
            if not create or cleared is not True:
                return False
            row, _ = self.store.ensure(QUEST_TABLE, QUEST_KEY, int(quest_id),
                                       self._quest_template())
        changed = False
        if cleared is not None and row.get("cleared") is not bool(cleared):
            row["cleared"] = bool(cleared)
            changed = True
            # 通关 → 达成；回退 → 未达成。NONE 一律不动（那条任务没有这个条件）
            for index in (1, 2, 3):
                key = "missionStatus%d" % index
                if row.get(key) == MISSION_NONE:
                    continue
                target = MISSION_CLEARED if cleared else MISSION_NOT_CLEAR
                if row.get(key) is not None and row.get(key) != target:
                    row[key] = target
            if "clearCount" in row:
                if cleared:
                    row["clearCount"] = max(1, int(row.get("clearCount") or 0))
                else:
                    row["clearCount"] = 0
        if clear_count is not None and int(row.get("clearCount") or 0) != int(clear_count):
            row["clearCount"] = int(clear_count)
            changed = True
        if reward_done is not None and row.get("rewardDone") is not bool(reward_done):
            row["rewardDone"] = bool(reward_done)
            changed = True
        if missions is not None:
            for index, value in enumerate(missions, start=1):
                key = "missionStatus%d" % index
                if value is not None and row.get(key) != value:
                    row[key] = value
                    changed = True
        if changed and self.stamp and row.get("cleared") is True:
            if "firstClearedAt" in row and not row.get("firstClearedAt"):
                row["firstClearedAt"] = self.stamp
            if "lastClearedAt" in row:
                row["lastClearedAt"] = self.stamp
        return changed

    def drop_section(self, section_id):
        return self.store.remove(SECTION_TABLE, SECTION_KEY, int(section_id))

    def drop_quest(self, quest_id):
        return self.store.remove(QUEST_TABLE, QUEST_KEY, int(quest_id))

    # ---- 事实层：批量（章 / 整段）
    def set_chapter(self, chapter_id, cleared):
        """把一章的小节与任务设成目标状态，返回改动条数。"""
        touched = 0
        for sid in self.graph.sections_of(chapter_id):
            if self.set_section(sid, cleared=cleared, can_play=True if cleared else None):
                touched += 1
            for qid in self.graph.quests_of_section(sid):
                if self.set_quest(qid, cleared=cleared):
                    touched += 1
        return touched

    def set_chapter_chain(self, chapter_id, cleared):
        """通关补齐前置链 / 回退递归后继链。

        返回 (处理过的章列表, 改动条数)。
        """
        order = (self.graph.completion_order(chapter_id) if cleared
                 else self.graph.rollback_order(chapter_id))
        touched = 0
        for cid in order:
            touched += self.set_chapter(cid, cleared)
        return order, touched

    # ---- 推论层
    def chapter_rows(self):
        rows = self.store.state.get(CHAPTER_TABLE)
        if rows is None:
            rows = self.store.state[CHAPTER_TABLE] = []
        return rows

    def chapter_row(self, chapter_id):
        return self.store.find(CHAPTER_TABLE, CHAPTER_KEY, int(chapter_id))

    def sync(self, keep_transient=False):
        """把事实推导成推论。无状态，可重复调用。

        返回 {"chapters": n, "entrances": n, "dropped": n}。
        """
        cleared = self.cleared_sections()
        completion = self.graph.completion_map(cleared)
        return {
            "chapters": self._sync_chapters(completion),
            "entrances": self._sync_entrances(completion),
            "dropped": 0 if keep_transient else self._drop_transient(),
        }

    def _sync_chapters(self, completion):
        touched = 0
        for chapter_id, done in completion.items():
            row = self.chapter_row(chapter_id)
            if row is None:
                if not done:
                    continue
                row = {CHAPTER_KEY: chapter_id, "cleared": False}
                if self.stamp:
                    row["createdAt"] = self.stamp
                self.chapter_rows().append(row)
                touched += 1
            if row.get("cleared") != done:
                row["cleared"] = done
                touched += 1
            # 只写原本存在的键，避免凭空造字段让「通关→回退」对不上
            if done:

                if "clearedAt" in row and not row.get("clearedAt"):
                    row["clearedAt"] = self.stamp
                if "canPlay" in row and row.get("canPlay") is not True:
                    row["canPlay"] = True
            elif row.get("clearedAt") is not None:
                row["clearedAt"] = None
        return touched

    def _sync_entrances(self, completion):
        wanted = self.graph.wanted_entrances(completion)
        touched = 0
        for sid in sorted(wanted):
            if self.set_section(sid, can_play=True):
                touched += 1
        owner = {}
        for cid in self.graph.chapters:
            ids = self.graph.sections_of(cid)
            if ids:
                owner[ids[0]] = cid
        base = self._baseline_sections()
        for row in self.sections():
            sid = int(row.get(SECTION_KEY) or 0)
            cid = owner.get(sid)
            if cid is None or sid in wanted:
                continue
            if row.get("cleared") is True or row.get("canPlay") is not True:
                continue
            if (base.get(sid) or {}).get("canPlay") is True:
                continue
            parents = self.graph.parents_of(cid)
            if not parents or any(completion.get(p) for p in parents):
                continue
            row["canPlay"] = False
            touched += 1
        return touched

    def _baseline_sections(self):
        out = {}
        for row in (self.baseline.get("state") or {}).get(SECTION_TABLE) or []:
            key = row.get(SECTION_KEY)
            if key is not None:
                out[int(key)] = row
        return out

    def _drop_transient(self):
        base_state = self.baseline.get("state") or {}
        base_sections = {int(r.get(SECTION_KEY)) for r in base_state.get(SECTION_TABLE) or []
                         if r.get(SECTION_KEY) is not None}
        base_quests = {int(r.get(QUEST_KEY)) for r in base_state.get(QUEST_TABLE) or []
                       if r.get(QUEST_KEY) is not None}
        entrances = set()
        for cid in self.graph.chapters:
            ids = self.graph.sections_of(cid)
            if ids:
                entrances.add(ids[0])
        dropped = 0
        if base_sections:
            keep = []
            for row in self.sections():
                sid = int(row.get(SECTION_KEY) or 0)
                if (sid in base_sections or row.get("cleared") is True
                        or (sid in entrances and row.get("canPlay") is True)):
                    keep.append(row)
                else:
                    dropped += 1
            if dropped:
                self.store.state[SECTION_TABLE] = keep
        quest_dropped = 0
        if base_quests:
            keep = []
            for row in self.quests():
                qid = int(row.get(QUEST_KEY) or 0)
                if qid in base_quests or row.get("cleared") is True:
                    keep.append(row)
                else:
                    quest_dropped += 1
            if quest_dropped:
                self.store.state[QUEST_TABLE] = keep
        return dropped + quest_dropped
