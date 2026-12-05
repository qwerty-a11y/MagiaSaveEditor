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
        # 本次事务刚建出来的行（属主在 Editor 里登记），清理阶段不能碰
        self.protected_sections = set()
        self.protected_quests = set()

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
    def _section_template(self):
        """建行模板。

        canPlay 给 True：游戏里这一行**存在**就意味着可玩。settlement.js:1449
        建行时唯一赋值就是 next.canPlay = true，此后没有任何地方会把它改回 false
        （已有行一律跳过）。所以「建行 = 可玩」是权威语义，模板必须与之一致。
        """
        user = (self.store.state.get("gameUser") or {})
        data = {"canPlay": True, "cleared": False}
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

    def set_section(self, section_id, cleared=None, create=True):
        """设小节的通关状态。

        **不写 canPlay**：解锁状态由 _sync_story_chain 按前置关系唯一推导，
        任何调用方都没有权力直接改它。
        """
        row = self.section(section_id)
        if row is None:
            if not create or cleared is not True:
                return False
            row, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY, int(section_id),
                                       self._section_template())
        if cleared is None:
            return False
        if row.get("cleared") is bool(cleared):
            return False
        row["cleared"] = bool(cleared)
        return True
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

    def reconcile(self):
        """把整张图收敛到自洽。任何编辑之后都跑，不区分从哪个粒度进来。

        自洽的定义（全部来自游戏侧的权威规则）：

          1. 一节内：已通关的战斗若不在开头，它前面的 required 战斗必须也通
             （点第 3 关 ⇒ 1、2 关必然是通的）；
          2. 一章内：已通关的小节若不在开头，它前面的小节必须也通；
          3. 有行的节，其前置必须成立（否则删行，见 _sync_story_chain 的 A0）；
          4. 章的 cleared 由其 required sections 全通推出（_sync_chapters）。

        1、2 是**向前补**，3、4 是**向后收**。两者一起迭代到不动点：
        补完前面可能让后面够得着，收回后面也可能让前面失去依据。

        返回改动条数。
        """
        total = 0
        for _round in range(12):
            step = self._fill_forward_quests() + self._fill_forward_sections()
            total += step
            if not step:
                break
        return total

    def _fill_forward_quests(self):
        """每节内部向前补齐：已通关的战斗前面不能有空洞。"""
        changed = 0
        cleared = self.cleared_quests()
        for sid in self.graph.dep.section_ids():
            required = self.graph.quests_of_section(sid)
            if not required:
                continue
            done = [i for i, qid in enumerate(required) if qid in cleared]
            if not done:
                continue
            last = max(done)
            for qid in required[:last + 1]:
                if qid in cleared:
                    continue
                self.set_quest(qid, cleared=True)
                cleared.add(int(qid))
                changed += 1
        return changed

    def _fill_forward_sections(self):
        """每章内部向前补齐：任何一节开始有进度，它前面的小节必须整节补通。

        「开始有进度」= 本节任意一个战斗通关，或本节已标记通关。
        这是「前置」的本义：只要动了第 N 话，第 1..N-1 话就必然已经被打过
        ——游戏的推进入口不许跳过。

        补通的是本节的**判据战斗**（required，不含 HARD）；本节 cleared 由 sync 推出。
        """
        changed = 0
        cleared = self.cleared_quests()
        for cid in self.graph.dep.chapter_ids():
            sections = self.graph.sections_of(cid)
            if not sections:
                continue
            reached = -1
            for index, sid in enumerate(sections):
                if self._section_started(sid, cleared):
                    reached = index
            if reached <= 0:
                continue
            for sid in sections[:reached]:
                if self._section_cleared_by_quests(sid):
                    continue
                for qid in self.graph.quests_of_section(sid):
                    self.set_quest(int(qid), cleared=True)
                    cleared.add(int(qid))
                changed += 1
        return changed

    def _section_started(self, section_id, cleared=None):
        """这一节是否已经有进度（任意判据战斗通关，或已标记通关）。"""
        if (self.section(section_id) or {}).get("cleared") is True:
            return True
        cleared = cleared if cleared is not None else self.cleared_quests()
        return any(qid in cleared for qid in self.graph.quests_of_section(section_id))

    def _section_cleared_by_quests(self, section_id):
        """这一节的战斗是否全部通关（事实判据，不看 cleared 字段）。

        优先用 requiredQuestIds（游戏的通关判据，排除 HARD 等复战）；
        没有 sectionRules 的族（角色剧情 / 衣装剧情 / 活动族）退回该节全部战斗。
        """
        required = self.graph.quests_of_section(section_id)
        if not required:
            required = self.graph.all_quests_of_section(section_id)
        if not required:
            return False
        cleared = self.cleared_quests()
        return all(int(qid) in cleared for qid in required)

    def _chapter_cleared_by_quests(self, chapter_id):
        """这一章的通关判据小节是否全部由战斗全通推出。"""
        required = self.graph.required_sections(chapter_id)
        if not required:
            return False
        return all(self._section_cleared_by_quests(sid) for sid in required)

    def set_section_with_quests(self, section_id, cleared):
        """把一节与它的全部战斗一起设为通关 / 未通关。

        小节通关的定义就是「它的战斗全部通关」（见 _sync_story_chain 第 1、2 条），
        所以单独改小节的 cleared 而不动战斗，下一秒就会被链规则推翻。
        凡是「按小节」的入口都该走这个方法。
        """
        touched = 0
        if self.set_section(section_id, cleared=cleared):
            touched += 1
        for qid in self.graph.quests_of_section(section_id):
            if self.set_quest(int(qid), cleared=cleared):
                touched += 1
        return touched

    def drop_section(self, section_id):
        return self.store.remove(SECTION_TABLE, SECTION_KEY, int(section_id))

    def drop_quest(self, quest_id):
        return self.store.remove(QUEST_TABLE, QUEST_KEY, int(quest_id))

    # ---- 事实层：批量（章 / 整段）
    def set_chapter(self, chapter_id, cleared):
        """把一章的全部战斗设成目标状态，返回改动条数。

        只改战斗（事实）：小节 cleared / canPlay 与章状态都是推论。
        没有 sectionRules 的节（103305 / 103306 这类）退回该节全部战斗。
        """
        touched = 0
        for sid in self.graph.sections_of(chapter_id):
            quests = (self.graph.quests_of_section(sid)
                      or self.graph.all_quests_of_section(sid))
            for qid in quests:
                if self.set_quest(int(qid), cleared=cleared):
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
        """把事实推导成推论，并收敛到自洽。幂等：第二次起全部返回 0。

        顺序：先按图补行 → 再向前补齐（向前不能有空洞）→ 再收掉不成立的行 →
        最后重算章状态。补和收会互相触发，所以整体迭代到不动点。

        返回 {"filled", "chain", "removed", "chapters", "dropped"}。
        """
        # 注意：向前补齐（reconcile）不在这里跑。
        # sync 每次事务都会调用，若把「向前补齐」放进来，回退一关会被立刻补回去，
        # 玩家永远退不动。补齐只在编辑入口按方向显式调用（见 Editor._op_*）。
        chain, removed = self._sync_story_chain(keep_transient)
        filled = 0
        cleared = self.cleared_sections()
        completion = self.graph.completion_map(cleared)
        return {
            "filled": filled,
            "chain": chain,
            "removed": removed,
            "chapters": self._sync_chapters(completion),
            "dropped": 0 if keep_transient else self._drop_transient(),
        }

    def _sync_story_chain(self, keep_transient=False):
        """剧情链自洽。逐族照游戏侧的权威实现，全部查 depgraph。

        游戏里有六套独立机制会给 userSectionList 建行，这里按依赖顺序跑：

          A. unlock 传播      settlement.js: completeSection() :1436-1457
             requiredQuestIds 全通 ⇒ cleared；cleared 之后按 unlock 建下游行；
             已有行一律跳过；建 section 行时 canPlay = true（canPlay 唯一赋值点）。
             汇聚门控 sectionUnlockPrerequisites 走 AND。

          B. 章级门控         side-story.js:70 / puella-pillar.js:14
             章的全部前置章通关 ⇒ 建该章章行 + 入口节行（canPlay = true）。

          C. 角色/衣装剧情    session.js: characterProfile() :549
             拥有该角色 ⇒ 建节行，逐节按 characterSectionOpen() 算 canPlay。

          D. 第三部           puella-historia.js: project() :27/:36/:40
             章内顺序推进；modernUnlockRules 走「前一节通关 + 通关时代数」。

          E. 活动族           event-tower / daily-tower / event-branch / …
             有显式 sectionPrerequisites 的按 AND，其余按活动期由各自投影给行；
             编辑器不复活活动期，只保证已有行自洽。

        唯一在游戏之上的加工：把「已通关节本该解锁、但存档里缺行」的补出来——
        因为编辑器允许单节编辑，玩家可能把中间某节退回去，而游戏不会自动补。
        """
        graph = self.graph
        cleared_quests = self.cleared_quests()
        sections = {}
        for row in self.sections():
            sid = row.get(SECTION_KEY)
            if sid is not None:
                sections[int(sid)] = row
        touched = 0

        def create_section(sid):
            new, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY, sid,
                                       self._section_template())
            new["canPlay"] = True
            sections[sid] = new
            return new

        # ---- A1b. 判据战斗全通但还没有行的节，先建行再让 A1 推 cleared。
        #           reconcile() 向前补战斗时会制造这种状态（点第 2 话补通了第 1 话的
        #           战斗，但第 1 话的行还没建）。不建行的话 cleared 永远推不出来。
        for sid in graph.dep.section_ids():
            if sid in sections:
                continue
            # 与 A1 同一套判据：有规则用 required，没有规则退回全部战斗
            required = (graph.quests_of_section(sid)
                        or graph.all_quests_of_section(sid))
            if not required or not all(qid in cleared_quests for qid in required):
                continue
            create_section(sid)
            touched += 1

        # ---- A1. cleared 由 requiredQuestIds 全通决定（含刚建出来的行）
        #         游戏侧（settlement.js:1412）只在战斗全通时才把节标通关，
        #         从不会主动把已通关的节退回去——玩家显式标记的通关（带 clearedAt）
        #         是事实，不能因为战斗没打就抹掉。
        for sid in list(sections):
            # 有 sectionRules 的用判据战斗；角色/衣装/活动族没有规则，退回全部战斗
            required = graph.quests_of_section(sid) or graph.all_quests_of_section(sid)
            row = sections[sid]
            if not required:
                continue
            all_cleared = all(qid in cleared_quests for qid in required)
            if row.get("cleared") is True and not all_cleared and row.get("clearedAt"):
                continue
            if row.get("cleared") is not all_cleared:
                row["cleared"] = all_cleared
                touched += 1

        def create_quest(qid):
            self.store.ensure(QUEST_TABLE, QUEST_KEY, qid, self._quest_template())

        # ---- A0. 先清理：上游已不成立的行删掉。放在建行之前，
        #         否则会「建了又删」，并且 sync 不再幂等。
        #         基线行一律不动（那是玩家真实进度）。
        #         keep_transient 时不删——本次事务显式补出来的行要留住。
        baseline = self._baseline_sections()
        protected = set(getattr(self, "protected_sections", ()) or ())
        removed = 0
        for sid in ([] if keep_transient else list(sections)):
            if sid in baseline or sid in protected or sections[sid].get("cleared") is True:
                continue
            src = graph.section_sources(sid)
            if src.get("characterStory") or graph.puella_rule(sid) or graph.activity(sid):
                continue
            if src["chapter"] is not None:
                if not graph.gate_open(src["chapter"],
                                       graph.completion_map(self.cleared_sections())):
                    self._drop_section(sid)
                    del sections[sid]
                    removed += 1
                continue
            deps = list(src["sections"]) + list(src["allOfSections"])
            if not deps:
                continue
            if any((sections.get(dep) or {}).get("cleared") is True for dep in deps):
                continue
            self._drop_section(sid)
            del sections[sid]
            removed += 1

        # ---- A2. unlock 传播（收敛循环：中间缺行会断链）
        for _round in range(8):
            added = 0
            for sid in list(sections):
                if sections[sid].get("cleared") is not True:
                    continue
                for target in graph.dep.unlock_sections(sid):
                    if target in sections:
                        continue
                    gates = graph.section_sources(target)["allOfSections"]
                    if gates and not all(
                            (sections.get(p) or {}).get("cleared") is True for p in gates):
                        continue
                    create_section(target)
                    added += 1
                for target in graph.dep.unlock_quests(sid):
                    if self.quest(target) is not None:
                        continue
                    create_quest(target)
                    added += 1
            touched += added
            if not added:
                break

        # ---- B. 章级门控：前置章全通 ⇒ 建章行 + 入口节行
        cleared_sections = self.cleared_sections()
        completion = graph.completion_map(cleared_sections)
        for cid in graph.dep.chapter_ids():
            entry = graph.entry_section(cid)
            if entry is None:
                continue
            if not graph.gate_open(cid, completion):
                continue
            if entry not in sections:
                create_section(entry)
                touched += 1
            for qid in graph.dep.quests_of_section(entry):
                if self.quest(qid) is None:
                    create_quest(qid)
                    touched += 1

        # ---- C. 角色/衣装剧情：拥有角色 ⇒ 建节行 + 战斗行
        owned_chara, worn = self._owned_appearance()
        for sid, entry in graph.dep.character_story_sections().items():
            chara_id = entry.get("charaId")
            if chara_id is None or int(chara_id) not in owned_chara:
                continue
            if entry.get("family") == "COSTUME":
                if (int(chara_id), str(entry.get("live2dId"))) not in worn:
                    continue
            if sid not in sections:
                create_section(sid)
                touched += 1
            for qid in entry.get("quests") or []:
                if self.quest(qid) is None:
                    create_quest(qid)
                    touched += 1

        # ---- D. 第三部：章内顺序推进 + modernUnlockRules
        for sid in graph.dep.section_ids():
            rule = graph.puella_rule(sid)
            if not rule:
                continue
            if sid in sections:
                continue
            chapter = graph.puella_chapter(graph.chapter_of_section(sid))
            previous = rule.get("previousSectionId")
            if previous is None:
                continue
            if (sections.get(int(previous)) or {}).get("cleared") is not True:
                continue
            eras = rule.get("minimumCompletedEras")
            if eras is not None:
                done = 0
                for cid in graph.dep.puella_chapters():
                    entry = graph.puella_chapter(cid) or {}
                    last = entry.get("lastSectionId")
                    if last and (sections.get(int(last)) or {}).get("cleared") is True:
                        done += 1
                if done < eras:
                    continue
            create_section(sid)
            for qid in graph.dep.quests_of_section(sid):
                if self.quest(qid) is None:
                    create_quest(qid)
            touched += 1

        # ---- E. 活动族：只处理有显式 AND 门控的
        for sid in graph.dep.section_ids():
            gates = graph.all_of_quests(sid)
            if not gates or sid in sections:
                continue
            if not all(qid in cleared_quests for qid in gates):
                continue
            create_section(sid)
            for qid in graph.dep.quests_of_section(sid):
                if self.quest(qid) is None:
                    create_quest(qid)
            touched += 1

        return touched, removed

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
            # 只写原本存在的键，避免凭空造字段让「通关→回退」对不上。
            # canPlay 是「入口是否打开」：通关的章一定可玩，与它这次是否刚刚变化无关
            # ——行可能早就 cleared=True，只在本次才补出 canPlay。
            if done:
                if "clearedAt" in row and not row.get("clearedAt"):
                    row["clearedAt"] = self.stamp
                if "canPlay" in row and row.get("canPlay") is not True:
                    row["canPlay"] = True
                    touched += 1
            elif row.get("clearedAt") is not None:
                row["clearedAt"] = None
        return touched

    def _drop_section(self, section_id):
        target = int(section_id)
        self.store.state[SECTION_TABLE] = [
            row for row in (self.store.state.get(SECTION_TABLE) or [])
            if int(row.get(SECTION_KEY) or 0) != target]

    def _baseline_sections(self):
        out = {}
        for row in (self.baseline.get("state") or {}).get(SECTION_TABLE) or []:
            key = row.get(SECTION_KEY)
            if key is not None:
                out[int(key)] = row
        return out

    def _drop_transient(self):
        """删掉「按依赖图不该有、也不在基线里」的行。

        判据完全查依赖图，不重复 sync 的知识：
          - 在基线里        → 玩家真实进度，永远保留
          - 已通关          → 历史事实，永远保留
          - 依赖图说该有行  → 保留
        其余（活动期已过、前置已退、衣装已卸…）删掉。
        """
        base_state = self.baseline.get("state") or {}
        base_sections = {int(r.get(SECTION_KEY)) for r in base_state.get(SECTION_TABLE) or []
                         if r.get(SECTION_KEY) is not None}
        base_quests = {int(r.get(QUEST_KEY)) for r in base_state.get(QUEST_TABLE) or []
                       if r.get(QUEST_KEY) is not None}
        graph = self.graph
        cleared_sections = self.cleared_sections()
        completion = graph.completion_map(cleared_sections)
        owned_chara, worn = self._owned_appearance()
        protected = set(getattr(self, "protected_sections", ()) or ())

        dropped = 0
        if base_sections:
            keep = []
            for row in self.sections():
                sid = int(row.get(SECTION_KEY) or 0)
                if (sid in base_sections or sid in protected
                        or row.get("cleared") is True
                        or self._section_should_exist(sid, completion, owned_chara, worn)):
                    keep.append(row)
                else:
                    dropped += 1
            if dropped:
                self.store.state[SECTION_TABLE] = keep
        quest_dropped = 0
        if base_quests:
            present = {int(r.get(SECTION_KEY) or 0) for r in self.sections()}
            keep = []
            for row in self.quests():
                qid = int(row.get(QUEST_KEY) or 0)
                if (qid in base_quests or row.get("cleared") is True
                        or graph.section_of_quest(qid) in present):
                    keep.append(row)
                else:
                    quest_dropped += 1
            if quest_dropped:
                self.store.state[QUEST_TABLE] = keep
        return dropped + quest_dropped

    def _owned_appearance(self):
        """角色拥有情况由 chara 板块回答——本板块不掏它的表。"""
        chara = self.peers.get("chara")
        if chara is None:
            return set(), set()
        return chara.appearance()

    def _section_should_exist(self, section_id, completion, owned_chara, worn):
        """依赖图判定：这一节现在该不该有行。"""
        graph = self.graph
        sid = int(section_id)
        node = graph.by_section.get(str(sid)) or {}
        if graph.entry_section(graph.chapter_of_section(sid) or 0) == sid:
            if graph.gate_open(graph.chapter_of_section(sid), completion):
                return True
        src = graph.section_sources(sid)
        if src.get("seed"):
            return True
        story = src.get("characterStory")
        if story:
            chara_id = story.get("charaId")
            if chara_id is None or int(chara_id) not in owned_chara:
                return False
            if story.get("family") == "COSTUME":
                return (int(chara_id), str(story.get("live2dId"))) in worn
            return True
        rule = graph.puella_rule(sid)
        if rule:
            previous = rule.get("previousSectionId")
            if previous is None:
                return False
            row = self.section(previous)
            return bool(row and row.get("cleared") is True)
        gates = graph.all_of_quests(sid)
        if gates:
            cleared = self.cleared_quests()
            return all(qid in cleared for qid in gates)
        if src.get("sections"):
            return any((self.section(x) or {}).get("cleared") is True
                       for x in src["sections"] if x != sid)
        if src.get("allOfSections"):
            return all((self.section(x) or {}).get("cleared") is True
                       for x in src["allOfSections"] if x != sid)
        # 活动族：由活动期决定，编辑器不复活活动，也不主动删
        return bool(graph.activity(sid))