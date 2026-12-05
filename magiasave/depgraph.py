"""唯一依赖图（运行时读 data/depgraph.json，不推导、不写死）。

游戏侧把剧情推进拆成六套互不知晓的机制，散落在不同位置：

  1. battle.sectionRules[sid].unlock              小节通关 → 建 小节/战斗/章 的行
  2. battle.sectionRules[sid].completedChapter    小节集全通 → 章通关
  3. battle.sectionRules[sid].sectionUnlockPrerequisites
                                                  汇聚门控：全部父节通关才建行（AND）
  4. sideStory.chapters[cid]                      章级双门控 → 建该章首节的行
  5. battle.characterStories / costumeStories     角色剧情 / 衣装剧情建行 + 逐节门控
  6. newAccount.state                             开局种子行（不参与推导）

另有七套活动族各自建行（event-tower / daily-tower / event-branch / extermination /
group-battle / event-witch / event-training / museum / side-story / scene0 /
puella-historia），数据分散在 catalog 顶层与源码包 offline/data/ 下。

这些边由 tools/export_depgraph.py 一次抽干，合并成 data/depgraph.json。
本模块只做两件事：查表，和按表做纯函数推导。**不含任何写死的依赖关系。**

三类节点：chapter / section / quest，每个节点的出入边都在 graph 里，一对多双向。
"""

import json
import os

_DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
_CACHE = {}


def _load():
    path = os.path.join(_DATA, "depgraph.json")
    cached = _CACHE.get(path)
    if cached is None:
        with open(path, encoding="utf-8") as handle:
            cached = json.load(handle)
        _CACHE[path] = cached
    return cached


def _ids(values):
    out = []
    for value in values or ():
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            continue
    return out


class DepGraph:
    """章 / 小节 / 战斗 的统一依赖图。所有查询都是双向的。"""

    def __init__(self, data=None):
        data = data if data is not None else _load()
        self.raw = data
        self.chapters = data.get("chapters") or {}
        self.sections = data.get("sections") or {}
        self.quests = data.get("quests") or {}
        self.branch = data.get("branch") or {}
        self.counts = data.get("counts") or {}

    # ---------------------------------------------------------------- 节点
    def chapter(self, chapter_id):
        return self.chapters.get(str(chapter_id))

    def section(self, section_id):
        return self.sections.get(str(section_id))

    def quest(self, quest_id):
        return self.quests.get(str(quest_id))

    def chapter_ids(self):
        return sorted(int(k) for k in self.chapters)

    def section_ids(self):
        return sorted(int(k) for k in self.sections)

    def quest_ids(self):
        return sorted(int(k) for k in self.quests)

    # -------------------------------------------------------- 分支活动剧情树
    def branch_event(self, event_id):
        """一个分支活动的全部剧情树数据。"""
        return self.branch.get(str(event_id))

    def branch_event_ids(self):
        return sorted(int(k) for k in self.branch)

    def branch_point(self, quest_id):
        """这场战斗在剧情树里的节点；不是分支活动的关卡返回 None。"""
        key = str(quest_id)
        for event in self.branch.values():
            point = (event.get("points") or {}).get(key)
            if point is not None:
                return point
        return None

    def branch_of_quest(self, quest_id):
        """这场战斗属于哪个分支活动。"""
        key = str(quest_id)
        for event_id, event in self.branch.items():
            if key in (event.get("points") or {}):
                return int(event_id)
        return None

    def branch_points(self, event_id):
        event = self.branch_event(event_id) or {}
        return event.get("points") or {}

    # ------------------------------------------------------------- 章 → 小节
    def sections_of(self, chapter_id):
        node = self.chapter(chapter_id) or {}
        return _ids(node.get("sections"))

    def required_sections(self, chapter_id):
        """该章通关需要全通的那些小节（completedChapter 判据）。"""
        node = self.chapter(chapter_id) or {}
        return _ids(node.get("requiredSections"))

    def completed_by(self, chapter_id):
        """哪个小节通关会触发整章通关。没有判据的章返回 None。"""
        node = self.chapter(chapter_id) or {}
        value = node.get("completedBy")
        return int(value) if value is not None else None

    def entry_section(self, chapter_id):
        """该章的入口小节（sideStory 的 firstSectionId）。"""
        node = self.chapter(chapter_id) or {}
        value = node.get("entrySection")
        return int(value) if value is not None else None

    def chapter_of_section(self, section_id):
        node = self.section(section_id) or {}
        value = node.get("chapterId")
        return int(value) if value is not None else None

    # -------------------------------------------------------- 章 → 章（双向）
    def parent_chapters(self, chapter_id):
        """直接前置章。全部通关才建该章入口行（AND 语义）。"""
        node = self.chapter(chapter_id) or {}
        gate = node.get("gate") or {}
        return _ids(gate.get("allOfChapters"))

    def child_chapters(self, chapter_id):
        """直接后继章。反向边在导出时已算好并写进 unlocks.chapters，这里 O(1)。"""
        node = self.chapter(chapter_id) or {}
        return _ids((node.get("unlocks") or {}).get("chapters"))

    def ancestors_of(self, chapter_id):
        """全部前置章（递归，多个父时全走），近的在前。"""
        target = int(chapter_id)
        order = []
        seen = {target}
        frontier = [target]
        while frontier:
            nxt = []
            for cursor in frontier:
                for parent in self.parent_chapters(cursor):
                    if parent in seen:
                        continue
                    seen.add(parent)
                    order.append(parent)
                    nxt.append(parent)
            frontier = nxt
        return order

    def descendants_of(self, chapter_id):
        """全部后继章（递归，含分支）。"""
        out = set()
        stack = [int(chapter_id)]
        while stack:
            cursor = stack.pop()
            for child in self.child_chapters(cursor):
                if child not in out:
                    out.add(child)
                    stack.append(child)
        return out

    def completion_order(self, chapter_id):
        """前置链 + 目标。多个前置章时按层从远到近，最后才是目标。"""
        target = int(chapter_id)
        layers = []
        seen = {target}
        frontier = [target]
        while frontier:
            nxt = []
            for cursor in frontier:
                for parent in self.parent_chapters(cursor):
                    if parent in seen:
                        continue
                    seen.add(parent)
                    nxt.append(parent)
            if nxt:
                layers.append(nxt)
            frontier = nxt
        out = []
        for layer in reversed(layers):
            out.extend(layer)
        out.append(target)
        return out

    def rollback_order(self, chapter_id):
        """目标 + 全部后继章（深层优先）。回退时按这个顺序退。"""
        target = int(chapter_id)
        rest = sorted(self.descendants_of(target),
                      key=lambda cid: -len(self.ancestors_of(cid)))
        return [target] + rest

    def roots(self):
        """没有任何入边的章：既无章级门控，也无小节解锁，也不是种子。"""
        out = []
        for key, node in self.chapters.items():
            cid = int(key)
            if self.parent_chapters(cid):
                continue
            if self.chapter_sources(cid)["sections"]:
                continue
            out.append(cid)
        return sorted(out)

    def index_only_sections(self):
        """只有索引、游戏不建行的节（衣装剧情的未登记部分）。

        它们不是数据缺口——游戏本来就不给这些节建行（session.js 只遍历
        costumeStories.sections）。依赖图把它们单列，而不是编一个来源出来。
        """
        out = {}
        for key, node in self.sections.items():
            if node.get("costumeIndexOnly"):
                out[int(key)] = node["costumeIndexOnly"]
        return out

    def orphans(self):
        """有节点但没有任何入边、也不在种子里——数据缺口，必须点名。"""
        out = {"chapters": [], "sections": []}
        for key in self.chapters:
            cid = int(key)
            src = self.chapter_sources(cid)
            if src["seed"] or src["sections"] or src["chapters"]:
                continue
            out["chapters"].append(cid)
        for key, node in self.sections.items():
            sid = int(key)
            src = node.get("unlockedBy") or {}
            if src.get("seed") or src.get("sections") or src.get("allOfSections"):
                continue
            if src.get("chapter") is not None or src.get("characterStory"):
                continue
            if node.get("puella") or node.get("activity") or node.get("costumeIndexOnly"):
                continue
            out["sections"].append(sid)
        return out

    def costumed_but_unbuilt(self):
        """有衣装索引、但不在 costumeStories 建行清单里的节（游戏不会建行）。"""
        return sorted(set(self.section_ids()) - self.buildable_sections()
                      - set(self.seed_sections()))

    # --------------------------------------------------- 章的通关 / 解锁判据
    def is_complete(self, chapter_id, cleared_sections):
        """章是否全通。判据是 requiredSections；没有判据的章返回 None。"""
        required = self.required_sections(chapter_id)
        if not required:
            return None
        return all(sid in cleared_sections for sid in required)

    def completion_map(self, cleared_sections):
        out = {}
        for key in self.chapters:
            done = self.is_complete(int(key), cleared_sections)
            if done is not None:
                out[int(key)] = done
        return out

    def gate_open(self, chapter_id, completion_map):
        """该章的章级门控是否满足（全部前置章通关）。"""
        parents = self.parent_chapters(chapter_id)
        if not parents:
            return False
        return all(completion_map.get(parent) is True for parent in parents)

    def wanted_entrances(self, completion_map):
        """当前应当存在的章入口小节集合（章级门控全通的那些）。"""
        wanted = set()
        for key in self.chapters:
            cid = int(key)
            entry = self.entry_section(cid)
            if entry is None:
                continue
            if self.gate_open(cid, completion_map):
                wanted.add(entry)
        seed = {sid for key, node in self.sections.items()
                if (node.get("unlockedBy") or {}).get("seed")}
        wanted |= seed
        return wanted

    def seed_chapters(self):
        return sorted(int(k) for k, node in self.chapters.items()
                      if (node.get("unlockedBy") or {}).get("seed"))

    def seed_sections(self):
        return sorted(int(k) for k, node in self.sections.items()
                      if (node.get("unlockedBy") or {}).get("seed"))

    def chapter_sources(self, chapter_id):
        """谁给该章建行：{"sections": [...], "chapters": [...], "seed": bool}。"""
        node = self.chapter(chapter_id) or {}
        src = node.get("unlockedBy") or {}
        return {
            "sections": _ids(src.get("sections")),
            "chapters": _ids(src.get("chapters")),
            "seed": bool(src.get("seed")),
        }

    # ----------------------------------------------------- 小节 → 战斗（双向）
    def quests_of_section(self, section_id):
        node = self.section(section_id) or {}
        return _ids(node.get("quests"))

    def required_quests(self, section_id):
        """该小节通关需要全通的战斗（requiredQuestIds）。"""
        node = self.section(section_id) or {}
        return _ids(node.get("requiredQuests"))

    def section_of_quest(self, quest_id):
        node = self.quest(quest_id) or {}
        value = node.get("sectionId")
        return int(value) if value is not None else None

    def quest_sources(self, quest_id):
        node = self.quest(quest_id) or {}
        return _ids(node.get("unlockedBy"))

    # ------------------------------------------------ 挑战关（HARD）依赖
    def is_challenge(self, quest_id):
        node = self.quest(quest_id) or {}
        return node.get("type") == "HARD"

    def challenge_of(self, quest_id):
        """挑战关对应的普通关；不是挑战关返回 None。"""
        node = self.quest(quest_id) or {}
        return node.get("challengeOf")

    def challenge_requires(self, quest_id):
        """挑战关的直接前置（同话内上一场挑战关）。

        另外还要求本话普通关全部通关——见 challenge_open()。
        """
        node = self.quest(quest_id) or {}
        return _ids(node.get("requiresQuests"))

    def challenge_needs_section(self, quest_id):
        node = self.quest(quest_id) or {}
        return bool(node.get("requiresSectionCleared"))

    def mission_codes(self, quest_id):
        """该战斗的三条三星条件码。None 表示这一关没有这个条件。"""
        node = self.quest(quest_id) or {}
        out = list((node.get("missionCodes") or [])[:3])
        while len(out) < 3:
            out.append(None)
        return out

    # --------------------------------------------------- 小节 → 下游（双向）
    def unlock_sections(self, section_id):
        node = self.section(section_id) or {}
        return _ids((node.get("unlocks") or {}).get("sections"))

    # ------------------------------------------- 话级依赖（DFS 用，导出时算好）
    def section_requires(self, section_id):
        """这一话直接依赖哪些话（要它们全通）。O(1) 查表。"""
        node = self.section(section_id) or {}
        return _ids(node.get("requires"))

    def section_required_by(self, section_id):
        """这一话是哪些话的前置。O(1) 查表。"""
        node = self.section(section_id) or {}
        return _ids(node.get("requiredBy"))

    def unlock_quests(self, section_id):
        node = self.section(section_id) or {}
        return _ids((node.get("unlocks") or {}).get("quests"))

    def unlock_chapters(self, section_id):
        node = self.section(section_id) or {}
        return _ids((node.get("unlocks") or {}).get("chapters"))

    def section_sources(self, section_id):
        """谁给该小节建行。

        sections       单条 unlock.sectionIds 边就够（任一父节通关即可）
        allOfSections  汇聚门控 requirement：全部父节通关
        chapter        sideStory 的章级门控入口
        seed           开局种子直接给
        """
        node = self.section(section_id) or {}
        src = node.get("unlockedBy") or {}
        chapter = src.get("chapter")
        return {
            "sections": _ids(src.get("sections")),
            "allOfSections": _ids(src.get("allOfSections")),
            "chapter": int(chapter) if chapter is not None else None,
            "characterStory": src.get("characterStory"),
            "seed": bool(src.get("seed")),
        }

    def section_conditions(self, section_id):
        node = self.section(section_id) or {}
        return dict(node.get("conditions") or {})

    def has_own_gate(self, section_id):
        """该小节是否还有真实门控（前节 / 角色 / 章）。"""
        return bool(self.section_conditions(section_id)) or bool(
            self.section_sources(section_id)["allOfSections"])

    # -------------------------------------------------------- 角色/衣装剧情
    def character_story(self, section_id):
        """该节的角色剧情登记（charaId / live2dId / quests / doppelTrial）。"""
        node = self.section(section_id) or {}
        return (node.get("unlockedBy") or {}).get("characterStory")

    def character_story_sections(self):
        out = {}
        for key, node in self.sections.items():
            value = (node.get("unlockedBy") or {}).get("characterStory")
            if value:
                out[int(key)] = value
        return out

    def character_episodes(self, chara_id):
        """某角色的全部角色剧情节（按章内序号）。"""
        target = int(chara_id)
        out = []
        for sid, entry in self.character_story_sections().items():
            if entry.get("family") == "CHARA" and entry.get("charaId") == target:
                out.append(sid)
        return sorted(out, key=lambda sid: (self.section(sid) or {}).get("index") or 0)

    def costume_episodes(self, chara_id):
        """某角色的全部衣装剧情节。"""
        target = int(chara_id)
        out = []
        for sid, entry in self.character_story_sections().items():
            if entry.get("family") == "COSTUME" and entry.get("charaId") == target:
                out.append(sid)
        return sorted(out, key=lambda sid: (self.section(sid) or {}).get("index") or 0)

    def previous_character_episode(self, section_id):
        """同角色同 genericId 的上一话（characterSectionOpen 的隐式前节）。"""
        node = self.section(section_id) or {}
        entry = self.character_story(section_id)
        if not entry or entry.get("family") != "CHARA":
            return None
        index = node.get("index")
        if index is None or index <= 1:
            return None
        for sid in self.character_episodes(entry.get("charaId")):
            other = self.section(sid) or {}
            if other.get("index") == index - 1:
                return sid
        return None

    # ------------------------------------------------------ 第三部（历史篇）
    def puella_rule(self, section_id):
        node = self.section(section_id) or {}
        return node.get("puella")

    def puella_chapter(self, chapter_id):
        node = self.chapter(chapter_id) or {}
        return node.get("puella")

    def puella_chapters(self):
        return sorted(int(k) for k, node in self.chapters.items() if node.get("puella"))

    # ------------------------------------------------------------ 活动族
    def activity(self, section_id):
        node = self.section(section_id) or {}
        return node.get("activity")

    def activity_sections(self, family=None):
        out = {}
        for key, node in self.sections.items():
            value = node.get("activity")
            if not value:
                continue
            if family and family not in value.get("families", []):
                continue
            out[int(key)] = value
        return out

    def activity_families(self):
        fams = set()
        for node in self.sections.values():
            value = node.get("activity")
            if value:
                fams.update(value.get("families") or [])
        return sorted(fams)

    def all_of_quests(self, section_id):
        """活动族门控：该节要求全通的战斗（AND）。"""
        value = self.activity(section_id) or {}
        table = value.get("allOfQuests") or {}
        return _ids(table.get(str(int(section_id))))

    def buildable_sections(self):
        """所有能确定建行来源的小节。

        来源分五类：主线的 unlock 传播 / 章级门控 / 角色衣装剧情 / 第三部 /
        活动族。运行时补丁与设施也收录——它们由固定规则直接给行。
        """
        out = set()
        for key, node in self.sections.items():
            sid = int(key)
            src = node.get("unlockedBy") or {}
            if (src.get("seed") or src.get("sections") or src.get("allOfSections")
                    or src.get("chapter") is not None or src.get("characterStory")):
                out.add(sid)
                continue
            if node.get("puella") or node.get("activity") or node.get("costumeIndexOnly"):
                out.add(sid)
        return out

    def dependents_of_section(self, section_id):
        """正向一对多：该节解锁的全部目标（分类型）。"""
        return {
            "sections": self.unlock_sections(section_id),
            "quests": self.unlock_quests(section_id),
            "chapters": self.unlock_chapters(section_id),
        }

    def upstream_of_section(self, section_id):
        """反向一对多：全部可能解锁该节的来源（分类型）。"""
        return self.section_sources(section_id)

    # ------------------------------------------------------------ 通用遍历
    def outgoing(self, node):
        """node 形如 ("section", 205501)。返回 [(kind, id), ...]。"""
        kind, ident = node
        if kind == "chapter":
            return []
        sources = self.dependents_of_section(ident)
        out = [("section", x) for x in sources["sections"]]
        out += [("quest", x) for x in sources["quests"]]
        out += [("chapter", x) for x in sources["chapters"]]
        return out

    def incoming(self, node):
        kind, ident = node
        if kind == "section":
            src = self.section_sources(ident)
            out = [("section", x) for x in src["sections"]]
            out += [("section", x) for x in src["allOfSections"]]
            if src["chapter"] is not None:
                out.append(("chapter", src["chapter"]))
            return out
        if kind == "quest":
            return [("section", x) for x in self.quest_sources(ident)]
        if kind == "chapter":
            src = self.chapter_sources(ident)
            out = [("section", x) for x in src["sections"]]
            out += [("chapter", x) for x in src["chapters"]]
            return out
        return []


_DEFAULT = None


def graph():
    """全局单例。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = DepGraph()
    return _DEFAULT
