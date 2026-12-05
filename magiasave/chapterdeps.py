"""章节依赖关系（查 data/depgraph.json，不写死）。

这张表曾经是手写的 52 条边，因为当时以为数据包里查不到章级解锁关系。
实际上有四个权威来源，都已由 tools/export_depgraph.py 抽进 depgraph.json：

  1. sideStory.chapters[cid].{mainChapterId, previousChapterId}
     20 条边，是支线 52-60 / 71-81 的唯一来源（章级 AND 门控）
  2. battle.sectionRules[sid].unlock.chapterIds
     22 条边，主线 11-33、42 以及支线入口 52/53/71-80
  3. battle.sectionRules[sid].completedChapter
     给出每章的 requiredSectionIds（章通关判据）
  4. newAccount.state.userChapterList
     8 个种子章（11、34-40），开局直接给行，不受任何解锁约束

本模块只是 depgraph.DepGraph 的薄封装，保持既有调用点不变。
"""

from .depgraph import graph as _graph


def _g():
    return _graph()


def parents_of(chapter_id):
    """直接前置章（0 个或多个）。全部通关才建该章入口行（AND）。"""
    return _g().parent_chapters(chapter_id)


def children_of(chapter_id):
    """直接后继章。"""
    return _g().child_chapters(chapter_id)


def ancestors_of(chapter_id):
    """全部前置章（递归，多父全走），近的在前。"""
    return _g().ancestors_of(chapter_id)


def descendants_of(chapter_id):
    """全部后继章（递归）。"""
    return _g().descendants_of(chapter_id)


def completion_order(chapter_id):
    """前置链 + 目标。多个前置章时按层从远到近。"""
    return _g().completion_order(chapter_id)


def rollback_order(chapter_id):
    """目标 + 全部后继章（深层优先）。"""
    return _g().rollback_order(chapter_id)


def roots():
    """没有任何入边的章。"""
    return _g().roots()


def parents_table():
    """兼容旧接口：{子章: 第一个前置章}。多前置的章只给第一个，判据请用 parents_of。"""
    out = {}
    for cid in _g().chapter_ids():
        parents = _g().parent_chapters(cid)
        if parents:
            out[cid] = parents[0]
    return out


def PARENTS():  # 旧名字，改成函数避免模块导入期就加载全图
    return parents_table()
