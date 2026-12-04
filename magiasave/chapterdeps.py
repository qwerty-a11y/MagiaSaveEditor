"""章节依赖表（写死，不推导）。

来源
----
MCATBIN1 的 tables.chapter 只有展示字段（chapterId / partNo / chapterNo /
questType / title…），**没有任何解锁条件字段**：chapter 表里没有
openCondition*，sectionRules.unlockChapters 在 1.7.4 数据包里是 0 条。
也就是说「哪一章解锁哪一章」游戏客户端是按 (partNo, questType, chapterNo)
排序顺序放行的，数据文件里查不到显式边。

所以不写推导逻辑，直接写死这张表。依据是上表排序后的实际顺序：

  第一部主线  11 → 12 → 13 → … → 20
  第一部支线  52 → 53 → … → 60      （52 由主线 12 开启，53 由主线 13 开启）
  第二部主线  21 → 22 → … → 33      （21 由第一部主线 11 开启）
  第二部支线  71 → 72 → … → 81      （71 由第二部主线 22 开启）
  第三部      34 → 35 → … → 41      现代神滨篇 → Pillar of Tomorrow
             42 独立               Scene0（与 34 同为 part=3 的「章 1」，不接链）

表里只写「子章 → 父章」。父章全通才开子章第一话；子章回退时连带全部后代退。
"""

# 子章 → 直接前置章
PARENTS = {
    # 第一部主线 11..20
    12: 11,
    13: 12,
    14: 13,
    15: 14,
    16: 15,
    17: 16,
    18: 17,
    19: 18,
    20: 19,

    # 第一部支线 52..60
    # 52 / 53 是两条从主线分出来的入口，之后自成一链
    52: 12,
    53: 13,
    54: 53,
    55: 54,
    56: 55,
    57: 56,
    58: 57,
    59: 58,
    60: 59,

    # 第二部主线：序章 21 由第一部主线最后的 11 开启
    # （游戏里第二部序章要求通关第一部，这里挂到第一部起点章）
    21: 11,
    22: 21,
    23: 22,
    24: 23,
    25: 24,
    26: 25,
    27: 26,
    28: 27,
    29: 28,
    30: 29,
    31: 30,
    32: 31,
    33: 32,

    # 第二部支线 71..81：71 由第二部主线第 1 章开启
    71: 22,
    72: 71,
    73: 72,
    74: 73,
    75: 74,
    76: 75,
    77: 76,
    78: 77,
    79: 78,
    80: 79,
    81: 80,

    # 第三部：现代神滨篇 34..41
    35: 34,
    36: 35,
    37: 36,
    38: 37,
    39: 38,
    40: 39,
    41: 40,
    # 42 (Scene0) 无前置：与 34 同为 part=3 的章 1，属于独立入口
}


def parents_of(chapter_id):
    """直接前置章（0 个或 1 个）。"""
    parent = PARENTS.get(int(chapter_id))
    return [parent] if parent is not None else []


def children_of(chapter_id):
    """直接后继章。"""
    target = int(chapter_id)
    return sorted(child for child, parent in PARENTS.items() if parent == target)


def ancestors_of(chapter_id):
    """全部前置章（递归，由近到远）。"""
    out = []
    cursor = int(chapter_id)
    seen = {cursor}
    while True:
        parent = PARENTS.get(cursor)
        if parent is None or parent in seen:
            break
        out.append(parent)
        seen.add(parent)
        cursor = parent
    return out


def descendants_of(chapter_id):
    """全部后继章（递归）。"""
    target = int(chapter_id)
    out = set()
    stack = [target]
    while stack:
        current = stack.pop()
        for child in children_of(current):
            if child in out:
                continue
            out.add(child)
            stack.append(child)
    return out


def completion_order(chapter_id):
    """整章通关的处理顺序：最远的前置章在前，本章最后。"""
    return list(reversed(ancestors_of(chapter_id))) + [int(chapter_id)]


def rollback_order(chapter_id):
    """整章回退的处理顺序：本章在前，越靠后的后代越先退。"""
    target = int(chapter_id)
    depth = {}
    for cid in descendants_of(target) | {target}:
        depth[cid] = len(ancestors_of(cid))
    return sorted(descendants_of(target) | {target},
                  key=lambda cid: (-depth.get(cid, 0), cid))
