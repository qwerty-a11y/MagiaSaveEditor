"""推论层：章节关系图 + 从事实推导状态。

章节之间的依赖**直接查表**（见 chapterdeps.py），不做任何推导。
数据包里查不到显式的章节解锁边（chapter 表没有 openCondition*，
sectionRules.unlockChapters 是 0 条），所以那张表是按游戏内实际顺序写死的。

这一层只读事实、不写事实。章节 userChapterList 是游戏存档里真实存在的表，
但它只是推论的落盘形式——内容永远由 sync 按事实唯一决定。
"""

from . import chapterdeps


class ChapterGraph:
    """章节 ↔ 小节的静态关系（来自 unlocks.json）+ 依赖关系（来自 chapterdeps）。"""

    def __init__(self, unlocks):
        data = unlocks or {}
        self.chapters = data.get("chapters") or {}
        self.by_section = data.get("bySection") or {}

    # ---- 静态关系（查表）
    def sections_of(self, chapter_id):
        meta = self.chapters.get(str(chapter_id)) or {}
        return [int(x) for x in meta.get("sections") or []]

    def quests_of_section(self, section_id):
        entry = self.by_section.get(str(section_id)) or {}
        return [int(x) for x in entry.get("requiredQuestIds") or []]

    def parents_of(self, chapter_id):
        return chapterdeps.parents_of(chapter_id)

    def followers_of(self, chapter_id):
        return chapterdeps.children_of(chapter_id)

    def descendants_of(self, chapter_id):
        return chapterdeps.descendants_of(chapter_id)

    def ancestors_of(self, chapter_id):
        return set(chapterdeps.ancestors_of(chapter_id))

    def completion_order(self, chapter_id):
        return chapterdeps.completion_order(chapter_id)

    def rollback_order(self, chapter_id):
        return chapterdeps.rollback_order(chapter_id)

    # ---- 推论（纯函数）
    def is_complete(self, chapter_id, cleared_ids):
        """章节是否全通。cleared_ids 是「已通关小节 id」集合。"""
        sections = self.sections_of(chapter_id)
        if not sections:
            return None
        return all(sid in cleared_ids for sid in sections)

    def completion_map(self, cleared_ids):
        out = {}
        for key in self.chapters:
            done = self.is_complete(int(key), cleared_ids)
            if done is not None:
                out[int(key)] = done
        return out

    def wanted_entrances(self, completion_map):
        """按完成情况推出「当前应当可玩」的入口小节集合。"""
        wanted = set()
        for chapter_id, done in completion_map.items():
            if not done:
                continue
            for nxt in self.followers_of(chapter_id):
                sections = self.sections_of(nxt)
                if sections:
                    wanted.add(sections[0])
        return wanted
