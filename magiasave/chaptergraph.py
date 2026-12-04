"""推论层：章节关系图 + 从事实推导状态。

这一层**只读事实、不写事实**。章节 `userChapterList` 是游戏存档里真实存在的表，
但它只是推论的落盘形式——内容永远由 `sync` 按事实唯一决定，不接受外部直接赋值。

没有状态缓存在这里：`is_complete` / `open_entrances` 每次按事实现算，
所以不存在「推论与事实不同步」这种状态。
"""


class ChapterGraph:
    """章节 ↔ 小节的静态关系（来自 unlocks.json，只读）。"""

    def __init__(self, unlocks):
        data = unlocks or {}
        self.chapters = data.get("chapters") or {}
        self.prerequisites = data.get("chapterPrerequisites") or {}
        self.by_section = data.get("bySection") or {}
        self._followers = None
        self._descendants = {}
        self._ancestors = {}
        self._order = {}
        self._sequence = None

    # ---- 静态关系
    def sections_of(self, chapter_id):
        meta = self.chapters.get(str(chapter_id)) or {}
        return [int(x) for x in meta.get("sections") or []]

    def quests_of_section(self, section_id):
        """某一节下的小节任务 id（来自 unlocks.json 的 bySection）。"""
        entry = self.by_section.get(str(section_id)) or {}
        return [int(x) for x in entry.get("requiredQuestIds") or []]

    def parents_of(self, chapter_id):
        """前置章：优先用数据里的显式关系；没有时按「同部同类型的上一章」兜底。

        兜底这层是必要的：支线第 4 章以后在 unlocks.json 里没有 unlockChapters
        记录，不补就整章通关推不出下一章、整章回退也递归不到后续章。
        只在章号唯一且相邻时才接，避免把「同 partNo 里重新计数的另一支」
        错接到主线后面。
        """
        explicit = [int(x) for x in self.prerequisites.get(str(chapter_id)) or []]
        if explicit:
            return explicit
        return self._sequence_parent(chapter_id)

    def _sequence_key(self):
        """(partNo, questType, chapterNo) → 章 id，只保留章号唯一的组合。"""
        if self._sequence is not None:
            return self._sequence
        buckets = {}
        for key, meta in self.chapters.items():
            part = meta.get("partNo")
            number = meta.get("chapterNo")
            kind = meta.get("questType")
            if part is None or not number:
                continue
            buckets.setdefault((part, kind, int(number)), []).append(int(key))
        self._sequence = {k: v[0] for k, v in buckets.items() if len(v) == 1}
        return self._sequence

    def _sequence_parent(self, chapter_id):
        meta = self.chapters.get(str(chapter_id)) or {}
        part = meta.get("partNo")
        number = meta.get("chapterNo")
        kind = meta.get("questType")
        if part is None or not number:
            return []
        table = self._sequence_key()
        previous = table.get((part, kind, int(number) - 1))
        if previous is None or previous == int(chapter_id):
            return []
        return [previous]

    def followers_of(self, chapter_id):
        """直接后继章。用 parents_of 反查，这样显式关系与序列兜底都能被反向索引。"""
        if self._followers is None:
            table = {}
            for key in self.chapters:
                child = int(key)
                for parent in self.parents_of(child):
                    table.setdefault(int(parent), set()).add(child)
            self._followers = {k: sorted(v) for k, v in table.items()}
        return list(self._followers.get(int(chapter_id), []))

    def descendants_of(self, chapter_id):
        root = int(chapter_id)
        if root in self._descendants:
            return set(self._descendants[root])
        seen, stack = set(), [root]
        while stack:
            current = stack.pop()
            for nxt in self.followers_of(current):
                if nxt in seen or nxt == root or str(nxt) not in self.chapters:
                    continue
                seen.add(nxt)
                stack.append(nxt)
        self._descendants[root] = seen
        return set(seen)

    def ancestors_of(self, chapter_id):
        root = int(chapter_id)
        if root in self._ancestors:
            return set(self._ancestors[root])
        seen, stack = set(), [root]
        while stack:
            current = stack.pop()
            for parent in self.parents_of(current):
                if parent in seen or parent == root or str(parent) not in self.chapters:
                    continue
                seen.add(parent)
                stack.append(parent)
        self._ancestors[root] = seen
        return set(seen)

    def _depth(self, chapter_id, group):
        level = 0
        cursor = int(chapter_id)
        for _ in range(200):
            parents = [p for p in self.parents_of(cursor) if p in group]
            if not parents:
                break
            cursor = parents[0]
            level += 1
        return level

    def completion_order(self, chapter_id):
        """通关处理顺序：前置章在前。"""
        root = int(chapter_id)
        cached = self._order.get(root)
        if cached is None:
            group = self.ancestors_of(root) | {root}
            cached = sorted(group, key=lambda cid: (self._depth(cid, group), cid))
            self._order[root] = cached
        return list(cached)

    def rollback_order(self, chapter_id):
        """回退处理顺序：本章在前，越靠后的后继越先退。"""
        root = int(chapter_id)
        group = self.descendants_of(root) | {root}
        return list(reversed(sorted(group, key=lambda cid: (self._depth(cid, group), cid))))

    # ---- 推论（纯函数，不吃状态）
    def is_complete(self, chapter_id, cleared_ids):
        """章节是否全通。cleared_ids 是「已通关小节 id」集合。"""
        sections = self.sections_of(chapter_id)
        if not sections:
            return None
        return all(sid in cleared_ids for sid in sections)

    def completion_map(self, cleared_ids):
        """{chapterId: 是否全通}，跳过没有小节的章节。"""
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
