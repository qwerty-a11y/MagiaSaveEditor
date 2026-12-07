"""推论层：章节关系图 + 从事实推导状态。

所有依赖**直接查 data/depgraph.json**（见 depgraph.py / chapterdeps.py），
不含任何推导或写死的表。合并进来的权威来源有六套机制 + 十一套活动族。

这一层只读事实、不写事实。章节 userChapterList 是游戏存档里真实存在的表，
但它只是推论的落盘形式——内容永远由 sync 按事实唯一决定。
"""

from . import chapterdeps
from .depgraph import graph as _graph


class ChapterGraph:
    """章 / 小节 / 战斗 的统一关系图。静态查表 + 纯函数推导。"""

    def __init__(self, unlocks=None, depgraph=None):
        # unlocks 参数保留只为兼容旧调用点；权威数据一律来自 depgraph。
        self.dep = depgraph if depgraph is not None else _graph()
        self.chapters = self._chapter_view()
        self.by_section = self._section_view()
        self.prerequisites = self._prerequisite_view()

    # ---------------------------------------------------------------- 视图
    def _chapter_view(self):
        """兼容旧接口 {chapterId: {...}}，字段名对齐原 unlocks.json。"""
        out = {}
        for key, node in self.dep.chapters.items():
            out[key] = {
                "chapterId": node["chapterId"],
                "title": node.get("title"),
                "questType": node.get("questType"),
                "partNo": node.get("partNo"),
                "chapterNo": node.get("chapterNo"),
                "chapterNoForView": node.get("chapterNoForView"),
                "sectionCount": len(node.get("sections") or []),
                "sections": list(node.get("sections") or []),
                "requiredSections": list(node.get("requiredSections") or []),
                "entrySection": node.get("entrySection"),
            }
        return out

    def _section_view(self):
        out = {}
        for key, node in self.dep.sections.items():
            out[key] = {
                "sectionId": node["sectionId"],
                "chapterId": node.get("chapterId"),
                "questType": node.get("questType"),
                "index": node.get("index"),
                "eventId": node.get("eventId"),
                "title": node.get("title"),
                "requiredQuestIds": list(node.get("requiredQuests") or []),
                "unlockSections": list((node.get("unlocks") or {}).get("sections") or []),
                "unlockQuests": list((node.get("unlocks") or {}).get("quests") or []),
                "unlockChapters": list((node.get("unlocks") or {}).get("chapters") or []),
                "unlockedBy": node.get("unlockedBy"),
                "conditions": node.get("conditions"),
                "puella": node.get("puella"),
                "activity": node.get("activity"),
            }
        return out

    def _prerequisite_view(self):
        """兼容旧接口 {target: [来源小节]}（只含 unlock.sectionIds 的单条边）。"""
        out = {}
        for key, node in self.dep.sections.items():
            src = (node.get("unlockedBy") or {}).get("sections") or []
            if src:
                out[key] = sorted(src)
        return out

    # ---- 静态关系（查表）
    def sections_of(self, chapter_id):
        return self.dep.sections_of(chapter_id)

    def required_sections(self, chapter_id):
        return self.dep.required_sections(chapter_id)

    def quests_of_section(self, section_id):
        """本节通关判据（requiredQuestIds，不含 HARD 挑战关）。"""
        return self.dep.required_quests(section_id)

    def required_quests(self, section_id):
        return self.dep.required_quests(section_id)

    def all_quests_of_section(self, section_id):
        """本节全部战斗（含 HARD 挑战关）。"""
        return self.dep.quests_of_section(section_id)

    def section_ids(self):
        return self.dep.section_ids()

    def branch_event(self, event_id):
        return self.dep.branch_event(event_id)

    def branch_event_ids(self):
        return self.dep.branch_event_ids()

    def branch_point(self, quest_id):
        return self.dep.branch_point(quest_id)

    def branch_of_quest(self, quest_id):
        return self.dep.branch_of_quest(quest_id)

    def branch_points(self, event_id):
        return self.dep.branch_points(event_id)

    def section_requires(self, section_id):
        """这一话直接依赖哪些话（话级 DFS 的边，导出时算好）。"""
        return self.dep.section_requires(section_id)

    def section_required_by(self, section_id):
        """这一话是哪些话的前置。"""
        return self.dep.section_required_by(section_id)

    def parents_of(self, chapter_id):
        return self.dep.parent_chapters(chapter_id)

    def followers_of(self, chapter_id):
        return self.dep.child_chapters(chapter_id)

    def descendants_of(self, chapter_id):
        return self.dep.descendants_of(chapter_id)

    def ancestors_of(self, chapter_id):
        return set(self.dep.ancestors_of(chapter_id))

    def completion_order(self, chapter_id):
        return self.dep.completion_order(chapter_id)

    def rollback_order(self, chapter_id):
        return self.dep.rollback_order(chapter_id)

    def entry_section(self, chapter_id):
        return self.dep.entry_section(chapter_id)

    def completed_by(self, chapter_id):
        return self.dep.completed_by(chapter_id)

    def chapter_of_section(self, section_id):
        return self.dep.chapter_of_section(section_id)

    def section_of_quest(self, quest_id):
        return self.dep.section_of_quest(quest_id)

    def mission_codes(self, quest_id):
        return self.dep.mission_codes(quest_id)

    def is_challenge(self, quest_id):
        return self.dep.is_challenge(quest_id)

    def challenge_of(self, quest_id):
        return self.dep.challenge_of(quest_id)

    def challenge_requires(self, quest_id):
        return self.dep.challenge_requires(quest_id)

    def challenge_needs_section(self, quest_id):
        return self.dep.challenge_needs_section(quest_id)

    def quests_of_section_all(self, section_id):
        return self.dep.quests_of_section(section_id)

    def retired_sections(self):
        """历史上有过分节但已不上架的节（活动期结束等）。"""
        return set()

    def section_sources(self, section_id):
        return self.dep.section_sources(section_id)

    def chapter_sources(self, chapter_id):
        return self.dep.chapter_sources(chapter_id)

    def section_conditions(self, section_id):
        return self.dep.section_conditions(section_id)

    def character_story(self, section_id):
        return self.dep.character_story(section_id)

    def character_episodes(self, chara_id):
        return self.dep.character_episodes(chara_id)

    def costume_episodes(self, chara_id):
        return self.dep.costume_episodes(chara_id)

    def previous_character_episode(self, section_id):
        return self.dep.previous_character_episode(section_id)

    def puella_rule(self, section_id):
        return self.dep.puella_rule(section_id)

    def puella_chapter(self, chapter_id):
        return self.dep.puella_chapter(chapter_id)

    def activity(self, section_id):
        return self.dep.activity(section_id)

    def all_of_quests(self, section_id):
        return self.dep.all_of_quests(section_id)

    def group_roots(self):
        """每个章节组的第一节（剧情起点）+ 种子入口。"""
        roots = set()
        for key in self.chapters:
            sections = self.sections_of(int(key))
            if sections:
                roots.add(sections[0])
        roots.update(self.dep.seed_sections())
        roots.add(101101)
        return roots

    # ---- 推论（纯函数）
    def is_complete(self, chapter_id, cleared_ids):
        """章节是否全通。判据是 requiredSections；没有判据的章返回 None。"""
        return self.dep.is_complete(chapter_id, cleared_ids)

    def completion_map(self, cleared_ids):
        return self.dep.completion_map(cleared_ids)

    def gate_open(self, chapter_id, completion_map):
        return self.dep.gate_open(chapter_id, completion_map)

    def wanted_entrances(self, completion_map):
        """当前应当可玩的入口小节集合。"""
        return self.dep.wanted_entrances(completion_map)
