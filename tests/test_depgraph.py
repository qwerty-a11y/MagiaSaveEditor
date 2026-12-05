"""唯一依赖图（data/depgraph.json）的回归测试。

硬约束：
  1. 每个小节都有建行来源——没有孤儿的 silent gap；
  2. 每条边正反两侧都能查到——一对多双向必须闭合；
  3. 章级门控是 AND 语义，且必须无环；
  4. 章通关判据只能来自 completedChapter，不能靠编号推；
  5. 图里不含任何写死的依赖——chapterdeps / chaptergraph 都必须查表。
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import chapterdeps  # noqa: E402
from magiasave.chaptergraph import ChapterGraph  # noqa: E402
from magiasave.depgraph import graph  # noqa: E402

SAMPLE = os.environ.get("MAGIA_SAMPLE", r"H:/magia_server/magia-save-chino2+-1795607830171.zip")


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def main():
    g = graph()

    # ---------------------------------------------------------------- 规模
    check("图里有 52 章", len(g.chapters) == 52, str(len(g.chapters)))
    check("图里有 2398 小节", len(g.sections) == 2398, str(len(g.sections)))
    check("图里有 10024 战斗", len(g.quests) == 10024, str(len(g.quests)))

    # ------------------------------------------------------------ 无孤儿
    orphans = g.orphans()
    check("没有无入边的章", not orphans["chapters"], str(orphans["chapters"]))
    check("没有无入边的小节", not orphans["sections"], str(orphans["sections"][:5]))

    buildable = g.buildable_sections()
    missing = sorted(set(g.section_ids()) - buildable)
    check("除索引节/运行时补丁/设施/强化/Scene0 外全部可建行", not missing, str(missing[:8]))

    # 索引里有、section 表里没的节：游戏不可能建行，属于数据缺口，单列出来。
    index_only = g.index_only_sections()
    check("索引缺口全部不在 section 表里",
          all(g.section(sid) is None for sid in index_only),
          str([sid for sid in index_only if g.section(sid) is not None][:5]))
    check("索引缺口不参与建行", not set(index_only) & set(g.buildable_sections()),
          str(sorted(set(index_only) & set(g.buildable_sections()))[:5]))

    # -------------------------------------------------------- 双向闭合
    broken = []
    for sid in g.section_ids():
        for target in g.unlock_sections(sid):
            if sid not in g.section_sources(target)["sections"]:
                broken.append(("section", sid, target))
        for target in g.unlock_quests(sid):
            if sid not in g.quest_sources(target):
                broken.append(("quest", sid, target))
        for target in g.unlock_chapters(sid):
            if sid not in g.chapter_sources(target)["sections"]:
                broken.append(("chapter", sid, target))
    check("小节→小节/战斗/章 的边全部有反向", not broken, str(broken[:5]))

    broken = []
    for cid in g.chapter_ids():
        for parent in g.parent_chapters(cid):
            if cid not in g.child_chapters(parent):
                broken.append((parent, cid))
    check("章→章 的边全部有反向", not broken, str(broken[:5]))

    broken = []
    for qid in g.quest_ids():
        sid = g.section_of_quest(qid)
        if sid is None:
            broken.append(("no-section", qid))
        elif qid not in g.quests_of_section(sid):
            broken.append(("not-listed", qid, sid))
    check("战斗→小节 的边全部有反向", not broken, str(broken[:5]))

    # ---------------------------------------------------- 章级门控无环
    # 只有「回到当前路径上」才算环；菱形依赖（53 同时要 52 和 13，52 也要 12）
    # 不是环——它只是多条前置路径汇聚。
    cyclic = []
    settled = set()

    def walk(node, stack):
        for parent in g.parent_chapters(node):
            if parent in stack:
                cyclic.append((node, parent))
                continue
            if parent in settled:
                continue
            walk(parent, stack | {parent})
        settled.add(node)

    for cid in g.chapter_ids():
        walk(cid, {cid})
    check("章级门控无环", not cyclic, str(sorted(set(cyclic))[:5]))

    # 多前置章必须真的多位前置（sideStory 的 AND 语义）
    multi = {cid: g.parent_chapters(cid) for cid in g.chapter_ids()
             if len(g.parent_chapters(cid)) > 1}
    check("存在多前置章（AND 门控）", len(multi) >= 19, str(len(multi)))
    check("53 章是 13 且 52 的双门控", sorted(g.parent_chapters(53)) == [13, 52],
          str(g.parent_chapters(53)))

    # -------------------------------------------------------- 通关判据
    bad = []
    for cid in g.chapter_ids():
        required = g.required_sections(cid)
        if not required:
            continue
        sections = g.sections_of(cid)
        if not set(required) <= set(sections):
            bad.append((cid, sorted(set(required) - set(sections))))
    check("章通关判据全部在自己的小节里", not bad, str(bad[:5]))

    bad = []
    for cid in g.chapter_ids():
        trigger = g.completed_by(cid)
        if trigger is None:
            continue
        if trigger not in g.required_sections(cid):
            bad.append((cid, trigger))
    check("章通关触发节在判据内", not bad, str(bad[:5]))

    # -------------------------------------------------- 六套机制都覆盖到
    side_gates = [cid for cid in g.chapter_ids()
                  if (g.chapter(cid).get("gate") or {}).get("source") == "sideStory"]
    check("sideStory 章级门控 20 条", len(side_gates) == 20, str(len(side_gates)))
    pillar_gates = [cid for cid in g.chapter_ids()
                    if (g.chapter(cid).get("gate") or {}).get("source") == "puellaPillar"]
    check("puellaPillar 章级门控 1 条（41 章）", pillar_gates == [41], str(pillar_gates))
    # 994 = characterStories.sections(911) + costumeStories.sections(24)
    #       + ownedCostumes 里在 section 表存在的 63 节（两批衣装不重叠）
    check("角色/衣装剧情 994 节", g.counts.get("characterStorySections") == 994,
          str(g.counts.get("characterStorySections")))
    # 还有 26 个索引项在 section 表里根本不存在——数据缺口，单列不建行
    check("索引缺口 26 个（section 表里不存在）", g.counts.get("costumeIndexOnly") == 26,
          str(g.counts.get("costumeIndexOnly")))
    check("第三部 7 章", g.counts.get("puellaChapters") == 7,
          str(g.counts.get("puellaChapters")))
    check("第三部门控 6 条", g.counts.get("puellaModernRules") == 6,
          str(g.counts.get("puellaModernRules")))
    check("活动族小节 1129 个", g.counts.get("activitySections") == 1129,
          str(g.counts.get("activitySections")))

    families = set(g.activity_families())
    for family in ("BRANCH", "DAILYTOWER", "EVENT_TOWER", "EVENT_WITCH", "EXTERMINATION",
                   "GROUPBATTLE", "MUSEUM", "SIDE_STORY", "EVENT_TRAINING", "SCENE0"):
        check("活动族 %s 已收录" % family, family in families, str(sorted(families)))

    # ---------------------------------------------------- 205501 的真相
    src = g.section_sources(205501)
    check("205501 没有 sectionRules 入边", not src["sections"], str(src["sections"]))
    check("205501 由 55 章门控建行", src["chapter"] == 55, str(src["chapter"]))
    check("55 章门控是 15 与 54", sorted(g.parent_chapters(55)) == [15, 54],
          str(g.parent_chapters(55)))
    check("205501 是 55 章入口", g.entry_section(55) == 205501, str(g.entry_section(55)))
    check("205501 解锁 205502", g.unlock_sections(205501) == [205502],
          str(g.unlock_sections(205501)))

    # ------------------------------------------------------ 种子章不入推导
    seeds = g.seed_chapters()
    check("种子章是 11 与 34..40", seeds == [11, 34, 35, 36, 37, 38, 39, 40], str(seeds))
    bad = [cid for cid in seeds if g.parent_chapters(cid)]
    check("种子章没有前置章", not bad, str(bad))

    # ---------------------------------------------------- 不再有写死的表
    import inspect
    source = inspect.getsource(chapterdeps)
    check("chapterdeps 里没有 PARENTS 字面量",
          "12: 11" not in source and "55: 54" not in source, "仍有写死的边")
    check("chapterdeps 从 depgraph 读",
          "depgraph" in source, "没有引用 depgraph")

    source = inspect.getsource(ChapterGraph)
    check("chaptergraph 里没有写死的章号表",
          "12: 11" not in source, "仍有写死的边")

    # ------------------------------------------------------------ 一致性
    graph_q = ChapterGraph()
    bad = []
    for cid in g.chapter_ids():
        if graph_q.sections_of(cid) != g.sections_of(cid):
            bad.append(cid)
    check("ChapterGraph.sections_of 与 DepGraph 一致", not bad, str(bad[:5]))

    bad = []
    for cid in g.chapter_ids():
        if sorted(graph_q.parents_of(cid)) != sorted(g.parent_chapters(cid)):
            bad.append(cid)
    check("ChapterGraph.parents_of 与 DepGraph 一致", not bad, str(bad[:5]))

    # 角色剧情门控链：第 2 话必须有第 1 话做前节
    bad = []
    for sid, entry in g.character_story_sections().items():
        if entry.get("family") != "CHARA":
            continue
        node = g.section(sid) or {}
        if node.get("index") == 2 and g.previous_character_episode(sid) is None:
            bad.append(sid)
    check("角色剧情第 2 话都有前节", not bad, str(bad[:5]))

    # doppelTrial 必须挂在第 4 话
    bad = []
    for sid, entry in g.character_story_sections().items():
        if entry.get("doppelTrial") and (g.section(sid) or {}).get("index") != 4:
            bad.append(sid)
    check("doppelTrial 只挂第 4 话", not bad, str(bad[:5]))

    print()
    print("依赖图测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
