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
    def __init__(self, store, graph, baseline=None, stamp=None, peers=None,
                 profile=None):
        self.store = store
        self.graph = graph
        # profile 是整棵树。分支活动的选择状态在 profile.eventBranchState，
        # 不在 state 里，所以必须留着整棵树的引用。
        self.profile = profile if profile is not None else store.state
        self.baseline = baseline or {}
        self.stamp = stamp
        self.peers = peers or {}
        self._branch = None
        # 本次事务刚建出来的行：A0 只清理这里的行（上游不成立才收回）。
        # 之前就存在的行一律不删——那是玩家进度。
        self.created_sections = set()
        self.created_quests = set()

    # ---- 分支活动：条件判定与选择状态
    def branch(self):
        """延迟建 BranchBoard：只有碰到分支活动才需要它。"""
        if self._branch is None:
            from .branch import BranchBoard
            self._branch = BranchBoard(self)
        return self._branch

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

    # ---- 事实层：批量（章 / 整段）
    def set_chapter(self, chapter_id, cleared):
        """把一章的全部判据战斗设成目标状态。只改战斗，其余靠管道推导。"""
        touched = 0
        for sid in self.graph.sections_of(chapter_id):
            for qid in self._clear_predicate(sid):
                if self.set_quest(int(qid), cleared=cleared):
                    touched += 1
        return touched

    def set_section_with_quests(self, section_id, cleared):
        """把一节的判据战斗设成目标状态。"""
        touched = 0
        for qid in self._clear_predicate(section_id):
            if self.set_quest(int(qid), cleared=cleared):
                touched += 1
        return touched

    # ---- 推论层：章节行
    def chapter_rows(self):
        rows = self.store.state.get(CHAPTER_TABLE)
        if rows is None:
            rows = self.store.state[CHAPTER_TABLE] = []
        return rows

    def chapter_row(self, chapter_id):
        return self.store.find(CHAPTER_TABLE, CHAPTER_KEY, int(chapter_id))

    # 由剧情自洽逻辑**推导 cleared** 的族。
    #
    # 判据统一是「requiredQuestIds 全部通关」——这是游戏 settlement.js 的规则。
    # 所以只有真正带 requiredQuestIds 的族才能进来：
    #   MAIN / SUB       主线与支线（话级 DFS）
    #   EVENT_S          养成活动：有 required，无门控，纯粹线性
    #   TOWER            活动塔：有 required，无门控
    #   DAILYTOWER       每日塔：有 required + 节内链式（openSection 193 条）
    #   EXTERMINATION    歼灭战：节内链式 + 战斗全通
    #   BRANCH           分支活动：每节一场战斗，cleared 看那一场；
    #                    "能不能打"另由 _sync_branch_points 按分支条件算
    #
    # 不在这里的：
    #   GROUPBATTLE  没有 requiredQuestIds；胜负由族内自己的结算决定，
    #                套「战斗全通」会得出与存档矛盾的结果（420341 就是反例：
    #                存档里 cleared=False，但它的战斗是通关的）
    #   WITCH        同上，没有 requiredQuestIds
    #   CHARA/COSTUME 角色剧情 / 衣装剧情，by design 不参与主线自洽
    MANAGED_QUEST_TYPES = (
        "MAIN", "SUB", "EVENT_S", "TOWER", "DAILYTOWER", "EXTERMINATION",
        "BRANCH",
    )

    def manages(self, section_id):
        """这一节的 cleared / 前置链是否由剧情自洽逻辑负责。"""
        node = self.graph.dep.section(section_id) or {}
        return node.get("questType") in self.MANAGED_QUEST_TYPES

    def manages_branch(self, section_id):
        """这一段是分支活动的小节。"""
        node = self.graph.dep.section(section_id) or {}
        return node.get("questType") == "BRANCH"

    def _clear_predicate(self, section_id):
        """这一节「通关」的战斗判据；不受管的节返回空（不推 cleared）。

        受管（MAIN / SUB）：
          1. 有 sectionRules.requiredQuestIds -> 就用它（游戏结算的唯一判据）；
          2. 属于某章但没有规则（103304..103306 这类）-> 该节全部战斗。
        """
        if not self.manages(section_id):
            return []
        required = self.graph.quests_of_section(section_id)
        if required:
            return [int(q) for q in required]
        # 没有 requiredQuestIds 的族（集团战 / 魔女战）用该节全部战斗当判据
        return [int(q) for q in self.graph.all_quests_of_section(section_id)]

    def _section_cleared_by_quests(self, section_id):
        """这一节的判据战斗是否全部通关（事实判据，不看 cleared 字段）。"""
        required = self._clear_predicate(section_id)
        if not required:
            return False
        cleared = self.cleared_quests()
        return all(qid in cleared for qid in required)

    # ==================== 归一化 + 固定顺序收敛 ====================
    # 所有编辑粒度（战斗 / 话 / 章）先归一化成战斗锚点，再走固定四步：
    #   1. 链扩展  通关向前补依赖链；回退向后退派生链
    #   2. cleared  按判据战斗推导通关状态，补出该有的行
    #   3. unlock   按依赖图推导解锁，建出下游行
    #   4. 清理     最后才删多余行（判断依赖前三步的结果）

    def combat_order(self, section_id):
        return [int(q) for q in self.graph.all_quests_of_section(section_id)]

    def _first_quest(self, section_id):
        order = self.combat_order(section_id)
        return order[0] if order else None

    def _last_quest(self, section_id):
        order = self.combat_order(section_id)
        return order[-1] if order else None

    # -------- 话级 DFS：向前补依赖 / 向后退派生
    #
    # 话内的战斗由 _fill_anchor 处理，出了话的边界一律走标准 DFS，
    # 递归关系来自 depgraph 里预计算好的 requires / requiredBy。
    # 章不是独立节点：章依赖已经在导出时映射成「父章最后话 -> 子章第一话」。

    def _fill_section(self, section_id):
        """把一话的判据战斗全部设为通关。返回改动条数。"""
        touched = 0
        for qid in self._clear_predicate(section_id):
            if self.set_quest(int(qid), cleared=True, create=True):
                touched += 1
        return touched

    def _clear_section(self, section_id):
        touched = 0
        for qid in self._clear_predicate(section_id):
            if self.set_quest(int(qid), cleared=False):
                touched += 1
        return touched

    def chain_to_prerequisites(self, section_id, anchor_quest=None):
        """DFS：从这一话出发，把所有（递归）前置话整节补通。

        锚点所在那一话只补到锚点（点第 3 关 -> 1、2、3 通）；
        其余前置话整节补通——它们只是"能进得去"的条件，不是编辑目标。

        标准 DFS，显式栈，visited 防环：
          visited 在**入栈时**标记，保证每个话只处理一次。
        """
        anchor_section = int(section_id)
        anchor_quest = None if anchor_quest is None else int(anchor_quest)
        touched = 0

        # ---- 1. 锚点所在话：只补到锚点
        targets = [int(q) for q in self._clear_predicate(anchor_section)]
        if anchor_quest is not None and anchor_quest in targets:
            targets = targets[:targets.index(anchor_quest) + 1]
        elif anchor_quest is not None:
            # 锚点不是判据（挑战关）-> 不动判据战斗
            targets = []
        for qid in targets:
            if self.set_quest(int(qid), cleared=True, create=True):
                touched += 1

        # ---- 2. 前置话：DFS 沿 requires 一路向上
        visited = {anchor_section}
        stack = list(self.graph.section_requires(anchor_section))
        while stack:
            sid = int(stack.pop())
            if sid in visited:
                continue
            visited.add(sid)
            if not self.manages(sid):
                continue
            touched += self._fill_section(sid)
            for dep in self.graph.section_requires(sid):
                if int(dep) not in visited:
                    stack.append(int(dep))
        return touched

    def chain_from_derived(self, section_id, anchor_quest=None, whole_section=False):
        """DFS：把锚点之外的全部（递归）下游话整节退成未通关。

        锚点所在的话**不参与 DFS**：它只退锚点那一场（回退第 2 关不动同话的
        1、3、4 关）。下游的话整节退——派生链断了，后面的解锁依据就没了。
        """
        anchor_section = int(section_id)
        # whole_section: 整话 / 整章回退——锚点所在话整节退。
        # 否则只退锚点那一场（回退第 2 关不动第 1、3、4 关）。
        touched = 0
        if whole_section or anchor_quest is None:
            touched = self._clear_section(anchor_section)
        elif self.set_quest(int(anchor_quest), cleared=False):
            touched += 1
        visited = {anchor_section}
        stack = list(self.graph.section_required_by(anchor_section))
        while stack:
            sid = int(stack.pop())
            if sid in visited:
                continue
            visited.add(sid)
            if not self.manages(sid):
                continue
            # 派生链断了，下游话的解锁依据就不存在了 —— 按「有行 = 可玩」的
            # 语义，锁定只能用删行表达（canPlay 恒 true，不靠它表达状态）。
            # 战斗行要跟着一起删，否则会留下一堆没有所属小节的孤儿行。
            for qid in self.graph.all_quests_of_section(sid):
                self.store.remove(QUEST_TABLE, QUEST_KEY, int(qid))
            self._drop_section(sid)
            touched += 1
            for dep in self.graph.section_required_by(sid):
                if int(dep) not in visited:
                    stack.append(int(dep))
        return touched

    # -------- 挑战关（HARD）
    #
    # 游戏规则：
    #   1. 本话普通关全部通关 => 本话挑战关解锁（建行）；
    #   2. 同话内挑战关链式：第 1 关无前置，第 N 关要第 N-1 关通关；
    #   3. 不同话的挑战关之间无依赖。
    # 挑战关不参与小节通关判定，只在满足条件时按上一条建行。

    def challenge_open(self, quest_id):
        """这一场挑战关现在能不能打。"""
        if not self.graph.is_challenge(quest_id):
            return False
        node = self.graph.dep.quest(quest_id) or {}
        sid = node.get("sectionId")
        if sid is None:
            return False
        if self.graph.challenge_needs_section(quest_id):
            if not self._section_cleared_by_quests(int(sid)):
                return False
        cleared = self.cleared_quests()
        for dep in self.graph.challenge_requires(quest_id):
            if int(dep) not in cleared:
                return False
        return True

    def _unlock_challenges(self):
        """本话普通关全通后，按链式顺序建出挑战关的行。

        只建到「第一个还没通关的挑战关」为止：后面的要先通前一关。
        返回改动条数。
        """
        graph = self.graph
        touched = 0
        quest_ids = {int(r.get(QUEST_KEY)) for r in self.quests()
                     if r.get(QUEST_KEY) is not None}
        cleared = self.cleared_quests()
        for sid in graph.dep.section_ids():
            if not self.manages(sid):
                continue
            challenges = [int(q) for q in graph.all_quests_of_section(sid)
                          if graph.is_challenge(q)]
            if not challenges:
                continue
            if not self._section_cleared_by_quests(sid):
                continue
            challenges.sort(key=lambda q: (graph.dep.quest(q) or {}).get('index') or 0)
            for qid in challenges:
                if qid in quest_ids:
                    if qid not in cleared:
                        break   # 这一关还没通，后面的先不开
                    continue
                self.store.ensure(QUEST_TABLE, QUEST_KEY, qid, self._quest_template())
                quest_ids.add(qid)
                touched += 1
                break           # 一次只开一场，通了下轮再开下一场
        return touched

    # -------- 角色剧情 / 衣装剧情的门控
    #
    # 这两族和主线不同：canPlay 是动态的，由拥有关系与剧情进度决定。
    # 游戏侧权威实现：battle.js characterSectionOpen()。
    #
    # 判定顺序（缺一不可）：
    #   COSTUME: 拥有该角色 && 拥有该衣装
    #   CHARA  : 拥有该角色
    #            && 前置话通关（openSection）
    #            && 羁绊点数 >= bondsPt
    #            && 第 4 话还要 rank / magiaLevel / 前置第 3 话（魔女化身挑战）

    def story_requirements(self, section_id):
        """这一段剧情还缺哪些条件。返回 [{kind, need, ok, text}]。

        规则（按操作员定的）：
          - 角色剧情（CHARA）：**不做门控**。入口本身已经限定"必须先有这个角色"，
            数据异常也不会崩游戏，玩家想怎么改就怎么改。
          - 衣装剧情（COSTUME）：与"是否拥有该衣装"绑定。没有衣装不让编辑，
            免得改出一堆玩家没衣服的剧情进度。

        空列表 = 可以编辑。
        """
        node = self.graph.dep.section(section_id) or {}
        story = (node.get("unlockedBy") or {}).get("characterStory") or {}
        if story.get("family") != "COSTUME":
            return []
        chara_id = story.get("charaId")
        live2d = str(story.get("live2dId"))
        owned, worn = self._owned_appearance()
        has = (chara_id is not None and int(chara_id) in owned
               and (int(chara_id), live2d) in worn)
        if has:
            return []
        return [{
            "kind": "costume", "need": live2d, "ok": False,
            "text": "拥有该衣装（%s）" % live2d,
        }]

    def story_open(self, section_id):
        """这一段剧情现在能不能编辑。"""
        return not self.story_requirements(section_id)

    # -------- 删除角色 / 衣装时的连带回退
    #
    # 衣装剧情绑在「角色 + 衣装」上：删掉其中一个，对应的剧情段就没有存在依据了，
    # 要连同战斗行一起删掉，否则会留下「有剧情进度但没有衣装」的孤儿行。

    def costume_story_sections(self, chara_id, live2d_id=None):
        """这个角色（或这一件衣装）名下的衣装剧情节。"""
        out = []
        for sid, entry in self.graph.dep.character_story_sections().items():
            if entry.get("family") != "COSTUME":
                continue
            if int(entry.get("charaId") or 0) != int(chara_id):
                continue
            if live2d_id is not None and str(entry.get("live2dId")) != str(live2d_id):
                continue
            out.append(int(sid))
        return sorted(out)

    def chara_story_sections(self, chara_id):
        """这个角色名下的角色剧情节（CHARA）。"""
        out = []
        for sid, entry in self.graph.dep.character_story_sections().items():
            if entry.get("family") != "CHARA":
                continue
            if int(entry.get("charaId") or 0) != int(chara_id):
                continue
            out.append(int(sid))
        return sorted(out)

    def drop_story(self, section_id):
        """删掉一段剧情：战斗行 + 小节行一并删，返回条数。"""
        removed = 0
        for qid in self.graph.all_quests_of_section(int(section_id)):
            if self.store.remove(QUEST_TABLE, QUEST_KEY, int(qid)):
                removed += 1
        if self._drop_section(int(section_id)):
            removed += 1
        return removed

    def drop_chara_stories(self, chara_id):
        """删角色时连带清掉它的角色剧情与全部衣装剧情。

        衣装会跟着角色一起消失，所以衣装剧情也必须一起退——否则会留下
        「有衣装剧情进度，但角色和衣装都没了」的孤儿行。
        """
        removed = 0
        for sid in self.chara_story_sections(chara_id):
            removed += self.drop_story(sid)
        for sid in self.costume_story_sections(chara_id):
            removed += self.drop_story(sid)
        return removed

    def drop_costume_story(self, chara_id, live2d_id):
        """删一件衣装时连带清掉它的衣装剧情。"""
        removed = 0
        for sid in self.costume_story_sections(chara_id, live2d_id):
            removed += self.drop_story(sid)
        return removed

    def _sync_branch_points(self):
        """分支活动的建行 / 删行。

        「有行 = 可玩」的语义在这里同样成立：入边满足就建行，不满足就删。
        只处理 BRANCH 族的关卡，其余族不受影响。

        每轮只处理一次，不递归：一个点的状态变化只影响它的下游，
        下游在 settle 的下一轮里会被处理到。
        """
        branch = self.branch()
        sections = {int(r.get(SECTION_KEY)): r for r in self.sections()
                    if r.get(SECTION_KEY) is not None}
        quest_ids = {int(r.get(QUEST_KEY)) for r in self.quests()
                     if r.get(QUEST_KEY) is not None}
        cleared = self.cleared_quests()
        touched = 0
        for event_id in self.graph.branch_event_ids():
            for key, point in self.graph.branch_points(event_id).items():
                quest_id = int(key)
                if quest_id in cleared:
                    continue        # 已通关的关卡不删，那是玩家进度
                open_now = branch.branch_open(quest_id)
                present = quest_id in quest_ids
                if open_now and not present:
                    owner = self.graph.dep.section_of_quest(quest_id)
                    if owner is not None and self.section(int(owner)) is None:
                        row, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY,
                                                   int(owner),
                                                   self._section_template())
                        row['canPlay'] = True
                        sections[int(owner)] = row
                    self.store.ensure(QUEST_TABLE, QUEST_KEY, quest_id,
                                      self._quest_template())
                    quest_ids.add(quest_id)
                    touched += 1
                elif not open_now and present:
                    anchored = set(getattr(self, 'anchored_sections', ()) or ())
                    owner = self.graph.dep.section_of_quest(quest_id)
                    if owner is not None and int(owner) in anchored:
                        continue
                    self.store.remove(QUEST_TABLE, QUEST_KEY, quest_id)
                    quest_ids.discard(quest_id)
                    touched += 1
        return touched

    def fill_chapter(self, chapter_id):
        """整章通关时把本章还没通的话补齐。

        线性章里 DFS 已经覆盖；非线性章有分支小节不在主链上，
        靠这一步补齐（规则 5：插入一步，把本章仍未通关的话设为通关）。
        """
        touched = 0
        for sid in self.graph.sections_of(chapter_id):
            if not self.manages(sid):
                continue
            if self._section_cleared_by_quests(sid):
                continue
            touched += self._fill_section(sid)
        return touched

    def _derive_cleared(self):
        graph = self.graph
        cleared_quests = self.cleared_quests()
        touched = 0
        sections = {int(r.get(SECTION_KEY)): r for r in self.sections()
                    if r.get(SECTION_KEY) is not None}
        for sid in graph.dep.section_ids():
            if sid in sections or not self.manages(sid):
                continue
            required = self._clear_predicate(sid)
            if not required or not all(qid in cleared_quests for qid in required):
                continue
            row, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY, sid,
                                       self._section_template())
            row['canPlay'] = True
            sections[sid] = row
            touched += 1
        for sid, row in sections.items():
            if not self.manages(sid):
                continue
            required = self._clear_predicate(sid)
            if not required:
                continue
            all_cleared = all(qid in cleared_quests for qid in required)
            if row.get('cleared') is True and not all_cleared and row.get('clearedAt'):
                continue
            if row.get('cleared') is not all_cleared:
                row['cleared'] = all_cleared
                touched += 1
        return touched

    def _derive_unlock(self):
        graph = self.graph
        sections = {int(r.get(SECTION_KEY)): r for r in self.sections()
                    if r.get(SECTION_KEY) is not None}
        # 战斗存在性用集合判，不要每建一次就线性扫全表：
        # 1746 行 × 数千次 = 上百万次比较，是这条链上最大的单项开销。
        quest_ids = {int(r.get(QUEST_KEY)) for r in self.quests()
                     if r.get(QUEST_KEY) is not None}
        touched = 0

        def create_section(sid):
            row, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY, sid,
                                       self._section_template())
            row['canPlay'] = True
            sections[sid] = row
            return row

        for _round in range(8):
            added = 0
            for sid, row in list(sections.items()):
                if row.get('cleared') is not True:
                    continue
                for target in graph.dep.unlock_sections(sid):
                    target = int(target)
                    if target in sections or not self.manages(target):
                        continue
                    gates = graph.section_sources(target)['allOfSections']
                    if gates and not all(
                            (sections.get(int(p)) or {}).get('cleared') is True
                            for p in gates):
                        continue
                    create_section(target)
                    added += 1
                for target in graph.dep.unlock_quests(sid):
                    target = int(target)
                    owner = graph.dep.section_of_quest(target)
                    if owner is not None and not self.manages(owner):
                        continue
                    # 挑战关不走 unlock 传播：它们由 _unlock_challenges 按
                    # 「本话普通关全通 + 同话链式」单独开放。
                    if graph.is_challenge(target):
                        continue
                    if target in quest_ids:
                        continue
                    self.store.ensure(QUEST_TABLE, QUEST_KEY, target,
                                      self._quest_template())
                    quest_ids.add(target)
                    added += 1
            touched += added
            if not added:
                break

        # 分支活动：入边满足就建行，不满足就删行。
        # 它的门控是 quest / item / alternative 三选一组合，不能用「战斗全通」
        # 或者「前置话通关」来表达，必须按节点的 requires 逐条求值。
        touched += self._sync_branch_points()

        # 挑战关：本话普通关全通后按链式顺序开放（每轮只开一场）
        touched += self._unlock_challenges()

        # 主线 / 支线的 canPlay 恒为 true：游戏里 settlement.js:1449 建行时
        # 唯一赋值就是 canPlay = true，此后永不回头改（已有行一律跳过）。
        # 所以"有行 = 可玩"，不需要也不应该在这里推导 canPlay。
        completion = graph.completion_map(self.cleared_sections())
        for cid in graph.dep.chapter_ids():
            entry = graph.entry_section(cid)
            if entry is None or int(entry) in sections:
                continue
            if not self.manages(int(entry)):
                continue
            if not graph.gate_open(cid, completion):
                continue
            create_section(int(entry))
            for qid in self._clear_predicate(int(entry)):
                if self.quest(int(qid)) is None:
                    self.store.ensure(QUEST_TABLE, QUEST_KEY, int(qid),
                                      self._quest_template())
            touched += 1
        return touched

    def _sweep(self, keep_transient=False):
        if keep_transient:
            return 0
        created = set(getattr(self, 'created_sections', ()) or ())
        if not created:
            return 0
        graph = self.graph
        baseline = self._baseline_sections()
        sections = {int(r.get(SECTION_KEY)): r for r in self.sections()
                    if r.get(SECTION_KEY) is not None}
        completion = graph.completion_map(self.cleared_sections())
        removed = 0
        # 本次操作的锚点小节永远保留：玩家点进来的那一节本来就该在，
        # 哪怕它这次一场战斗都没通（比如只清挑战关）。
        anchored = set(getattr(self, 'anchored_sections', ()) or ())
        for sid in list(created):
            row = sections.get(int(sid))
            if row is None:
                continue
            if int(sid) in baseline or int(sid) in anchored:
                continue
            if row.get('cleared') is True:
                continue
            if not self.manages(int(sid)):
                continue
            src = graph.section_sources(int(sid))
            if src['chapter'] is not None:
                if graph.gate_open(src['chapter'], completion):
                    continue
            else:
                deps = list(src['sections']) + list(src['allOfSections'])
                if not deps:
                    continue
                if any((sections.get(int(d)) or {}).get('cleared') is True
                       for d in deps):
                    continue
            self._drop_section(int(sid))
            del sections[int(sid)]
            removed += 1
        return removed

    def sync(self, keep_transient=False):
        """兼容入口：每次事务收尾都跑一遍完整管道。"""
        return self.settle(keep_transient)

    def settle(self, keep_transient=False):
        """第二步到第四步跑到不动点，最后才清理。

        cleared 与 unlock 互相触发：补通一节可能让某章够到门控，进而建出
        新的入口节，那个新节又需要推 cleared。所以要迭代；清理必须在
        收敛之后，否则会删掉下一轮还要用的行。
        """
        derived = 0
        unlocked = 0
        for _round in range(12):
            step = self._derive_cleared() + self._derive_unlock()
            derived += step
            if not step:
                break
        removed = self._sweep(keep_transient)
        completion = self.graph.completion_map(self.cleared_sections())
        return {'derived': derived, 'unlocked': unlocked,
                'removed': removed,
                'chapters': self._sync_chapters(completion)}

    def _normalize(self, granularity, ident, cleared):
        if granularity == 'quest':
            sid = self.graph.dep.section_of_quest(int(ident))
            return ((sid, int(ident)) if sid is not None else (None, None))
        # 整话 / 整章的锚点必须落在**判据**战斗上（不含 HARD 挑战关）：
        # 通关要锚最后一关，回退要锚第一关，而挑战关不参与通关判定。
        if granularity == 'section':
            sid = int(ident)
            quests = self._clear_predicate(sid)
            if not quests:
                return sid, None
            return sid, (quests[-1] if cleared else quests[0])
        if granularity == 'chapter':
            sections = self.graph.sections_of(int(ident))
            if not sections:
                return None, None
            sid = int(sections[-1] if cleared else sections[0])
            quests = self._clear_predicate(sid)
            if not quests:
                return sid, None
            return sid, (quests[-1] if cleared else quests[0])
        return None, None

    def apply(self, granularity, ident, cleared):
        sid, quest_id = self._normalize(granularity, ident, cleared)
        self.anchored_sections = set() if sid is None else {int(sid)}
        if sid is None:
            return {'granularity': granularity, 'ident': ident,
                    'cleared': cleared, 'anchor': None, 'touched': 0}
        touched = 0
        if quest_id is not None:
            if self.set_quest(int(quest_id), cleared=cleared, create=cleared):
                touched += 1
        elif self.section(sid) is None and cleared:
            row, _ = self.store.ensure(SECTION_TABLE, SECTION_KEY, int(sid),
                                       self._section_template())
            row['canPlay'] = True
            touched += 1
        if cleared:
            touched += self.chain_to_prerequisites(sid, quest_id)
            if granularity == 'chapter':
                # 整章通关：本章每一话都要补。只锚最后一话不够——非线性章里
                # 分支话可能不在它的依赖链上（33 章的 103306 就没有 requires）。
                for other in self.graph.sections_of(int(ident)):
                    if int(other) == int(sid):
                        continue
                    if not self.manages(int(other)):
                        continue
                    touched += self._fill_section(int(other))
                    touched += self.chain_to_prerequisites(int(other), None)
        else:
            # 整话 / 整章回退时锚点话整节退；单关回退只退那一场。
            touched += self.chain_from_derived(
                sid, quest_id, whole_section=(granularity != 'quest'))
        outcome = self.settle()
        outcome.update({'granularity': granularity, 'ident': ident,
                        'cleared': cleared, 'anchor': quest_id,
                        'kind': 'section' if quest_id is None else 'quest',
                        'anchorSection': sid, 'touched': touched})
        return outcome

    def _sync_chapters(self, completion):
        touched = 0
        for chapter_id, done in completion.items():
            row = self.chapter_row(chapter_id)
            if row is None:
                if not done:
                    continue
                owner = (self.store.state.get("gameUser") or {}).get("userId")
                if not isinstance(owner, str) or not owner.strip():
                    from ..errors import ValidationError
                    raise ValidationError("缺少当前存档的玩家标识", code="missing_chapter_owner")
                row = {CHAPTER_KEY: chapter_id, "userId": owner, "cleared": False}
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
        """删掉「按依赖图不该有、也不在基线里」的**主线 / 支线**行。

        判据：
          - 在基线里        → 玩家真实进度，永远保留
          - 已通关          → 历史事实，永远保留
          - 不归本链管      → 保留（别的族的行由各自的实现负责）
          - 依赖图说该有行  → 保留
        其余（前置已退）删掉。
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
                        or not self.manages(sid)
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