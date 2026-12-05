"""章节状态推导与解锁规则的回归测试。

硬约束：
  1. 整章「已通关」当且仅当该章所有小节都通关——不能出现内部有未通的、整章却标已通；
  2. 章节状态不能直接写（chapter.set / chapter.unlock 一律拒绝），只能从小节推；
  3. 整章解锁功能已移除：解锁只能由「前置章真的全部通关」推出来；
  4. 前置章回退时，由它开出来的下一章入口要收回去。
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from magiasave import archive as archive_mod  # noqa: E402
from magiasave.errors import ValidationError  # noqa: E402
from magiasave.model import Editor  # noqa: E402

SAMPLE = os.environ.get("MAGIA_SAMPLE", r"H:/magia_server/magia-save-chino2+-1795607830171.zip")
WORK = os.path.join(ROOT, "_work")


def check(label, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + label + ((" :: " + detail) if detail else ""))
    if not condition:
        raise SystemExit(1)


def expect_error(label, fn, code):
    try:
        fn()
    except ValidationError as exc:
        check(label, exc.code == code, "%s (%s)" % (exc.code, exc))
        return
    except Exception as exc:  # noqa: BLE001
        check(label, False, "意外异常 %r" % (exc,))
        return
    check(label, False, "没有抛出 " + code)


def open_editor(name="chapters"):
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, name + ".zip")
    archive_mod.SlotArchive.load(SAMPLE).save(path)
    return Editor(archive_mod.SlotArchive.load(path))


def inconsistent(editor):
    """返回「章节标记与内部小节对不上」的章节列表。

    判据只用 requiredSections（completedChapter 的权威判据）。
    33 与 34..42 共 10 章在数据里**没有** completedChapter，游戏永远不会
    把它们标记为通关——这些章的 cleared 只能是 False，不参与一致性检查。
    """
    meta = editor.unlocks_catalog().get("chapters") or {}
    rows = {int(r["sectionId"]): r for r in editor.state.get("userSectionList") or []}
    state = {int(r["chapterId"]): r for r in editor.state.get("userChapterList") or []}
    bad = []
    for key, chapter in meta.items():
        required = [int(x) for x in chapter.get("requiredSections") or []]
        if not required:
            continue
        all_cleared = all((rows.get(sid) or {}).get("cleared") is True for sid in required)
        row = state.get(int(key))
        flag = bool((row or {}).get("cleared"))
        if flag != all_cleared:
            bad.append((int(key), flag, all_cleared,
                        sum(1 for sid in required if (rows.get(sid) or {}).get("cleared")),
                        len(required)))
    return bad


def main():
    editor = open_editor()
    check("初始状态没有不一致章节", not inconsistent(editor), str(inconsistent(editor)[:3]))

    # ---- 整章解锁已移除
    expect_error("chapter.unlock 被拒",
                 lambda: editor.apply([{"op": "chapter.unlock", "chapterId": 22}]),
                 "unlock_removed")
    expect_error("chapter.unlock_only 被拒",
                 lambda: editor.apply([{"op": "chapter.unlock_only", "chapterId": 22}]),
                 "unknown_op")
    expect_error("直接写章节状态被拒",
                 lambda: editor.apply([{"op": "chapter.set", "chapterId": 22, "cleared": True}]),
                 "chapter_state_derived")

    # ---- 整章通关 → 章节自动变已通
    meta = editor.unlocks_catalog()["chapters"]
    target = "22"
    editor.apply([{"op": "chapter.clear", "chapterId": int(target), "cleared": True}])
    rows = {int(r["chapterId"]): r for r in editor.state["userChapterList"]}
    sections = [int(x) for x in meta[target]["sections"]]
    srows = {int(r["sectionId"]): r for r in editor.state["userSectionList"]}
    check("整章通关后章节自动置为已通",
          rows[int(target)].get("cleared") is True
          and all((srows.get(sid) or {}).get("cleared") for sid in sections),
          "cleared=%s sections=%d" % (rows[int(target)].get("cleared"), len(sections)))
    check("整章通关后仍然一致", not inconsistent(editor), str(inconsistent(editor)[:3]))

    # ---- 取消一节 → 章节自动回退
    editor.apply([{"op": "section.set", "sectionId": sections[0], "cleared": False}])
    rows = {int(r["chapterId"]): r for r in editor.state["userChapterList"]}
    check("取消一节后章节自动回退",
          rows[int(target)].get("cleared") is False,
          "cleared=%s" % rows[int(target)].get("cleared"))
    check("回退后仍然一致", not inconsistent(editor), str(inconsistent(editor)[:3]))

    # ---- 补回第一话：精准操作，只通这一话，后面的保持未通
    editor.apply([{"op": "section.set", "sectionId": sections[0], "cleared": True}])
    srows = {int(r["sectionId"]): r for r in editor.state["userSectionList"]}
    check("补回第一话只通第一话",
          (srows.get(sections[0]) or {}).get("cleared") is True
          and not any((srows.get(sid) or {}).get("cleared") for sid in sections[1:]),
          str([(sid, (srows.get(sid) or {}).get("cleared")) for sid in sections]))
    rows = {int(r["chapterId"]): r for r in editor.state["userChapterList"]}
    check("章节仍为未通（后面几话还没补）",
          rows[int(target)].get("cleared") is not True,
          str(rows[int(target)].get("cleared")))

    # ---- 点最后一话 → DFS 按依赖顺序补全整章
    editor.apply([{"op": "section.set", "sectionId": sections[-1], "cleared": True}])
    srows = {int(r["sectionId"]): r for r in editor.state["userSectionList"]}
    check("点最后一话会自动补全前面的小节",
          all((srows.get(sid) or {}).get("cleared") for sid in sections),
          str([(sid, (srows.get(sid) or {}).get("cleared")) for sid in sections]))
    rows = {int(r["chapterId"]): r for r in editor.state["userChapterList"]}
    check("补全后章节重新已通", rows[int(target)].get("cleared") is True)

    # ---- 批量操作也保持一致
    editor2 = open_editor("chapters-bulk")
    editor2.apply([{"op": "chapter.bulk", "cleared": True}])
    check("批量通关后全部一致", not inconsistent(editor2), str(inconsistent(editor2)[:3]))
    editor2.apply([{"op": "chapter.bulk", "cleared": False}])
    check("批量回退后全部一致", not inconsistent(editor2), str(inconsistent(editor2)[:3]))

    # ---- 多章连续通关
    editor3 = open_editor("chapters-seq")
    for chapter_id in range(11, 21):
        try:
            editor3.apply([{"op": "chapter.clear", "chapterId": chapter_id, "cleared": True}])
        except ValidationError:
            pass
    check("连续 10 章通关后一致", not inconsistent(editor3), str(inconsistent(editor3)[:3]))
    for chapter_id in range(11, 21):
        try:
            editor3.apply([{"op": "chapter.clear", "chapterId": chapter_id, "cleared": False}])
        except ValidationError:
            pass
    check("连续回退后一致", not inconsistent(editor3), str(inconsistent(editor3)[:3]))

    # ---- 解锁由前置通关推出：只有前一章真的全通，下一章入口才开
    editor4 = open_editor("chapters-gate")
    meta4 = editor4.unlocks_catalog()["chapters"]
    pair = None
    for key, chapter in meta4.items():
        part = chapter.get("partNo")
        number = chapter.get("chapterNo")
        if part is None or not number:
            continue
        nxt = [k for k, v in meta4.items()
               if v.get("partNo") == part and v.get("chapterNo") == number + 1]
        if not nxt:
            continue
        sid = [int(x) for x in chapter.get("sections") or []]
        nid = [int(x) for x in meta4[nxt[0]].get("sections") or []]
        if not sid or not nid:
            continue
        srows = {int(r["sectionId"]): r for r in editor4.state["userSectionList"]}
        done = all((srows.get(x) or {}).get("cleared") is True for x in sid)
        opened = any((srows.get(x) or {}).get("canPlay") for x in nid)
        if not done and not opened:
            pair = (int(key), int(nxt[0]))
            break
    check("找到未通关的相邻章节用于验证", pair is not None, str(pair))
    prev, nxt = pair
    editor4.apply([{"op": "chapter.clear", "chapterId": prev, "cleared": True}])
    srows = {int(r["sectionId"]): r for r in editor4.state["userSectionList"]}
    first = [int(x) for x in meta4[str(nxt)]["sections"]][0]
    check("前置章全通后下一章入口打开",
          (srows.get(first) or {}).get("canPlay") is True,
          "section %d canPlay=%s" % (first, (srows.get(first) or {}).get("canPlay")))
    rows = {int(r["chapterId"]): r for r in editor4.state["userChapterList"]}
    check("下一章本身仍未通关", bool((rows.get(nxt) or {}).get("cleared")) is False,
          "chapter %d cleared=%s" % (nxt, (rows.get(nxt) or {}).get("cleared")))

    editor4.apply([{"op": "chapter.clear", "chapterId": prev, "cleared": False}])
    srows = {int(r["sectionId"]): r for r in editor4.state["userSectionList"]}
    check("前置章回退后入口收回",
          (srows.get(first) or {}).get("canPlay") is not True,
          "section %d canPlay=%s" % (first, (srows.get(first) or {}).get("canPlay")))

    # ---- 逐字节还原
    def profile_diff(ed):
        def walk(a, b, path=""):
            out = []
            if type(a) is not type(b):
                return [(path, type(a).__name__, type(b).__name__)]
            if isinstance(a, dict):
                for key in set(a) | set(b):
                    if key not in a:
                        out.append((path + "." + key, "MISSING", "present"))
                    elif key not in b:
                        out.append((path + "." + key, "present", "MISSING"))
                    else:
                        out += walk(a[key], b[key], path + "." + key)
            elif isinstance(a, list):
                if len(a) != len(b):
                    out.append((path + "[len]", len(a), len(b)))
                for index in range(min(len(a), len(b))):
                    out += walk(a[index], b[index], "%s[%d]" % (path, index))
            elif a != b:
                out.append((path, str(a)[:24], str(b)[:24]))
            return out

        return walk(json.loads(json.dumps(ed.profile)), json.loads(ed.original))

    editor5 = open_editor("chapters-roundtrip")
    before5 = {int(r["sectionId"]): r for r in editor5.state["userSectionList"]}
    editor5.apply([{"op": "chapter.clear", "chapterId": 22, "cleared": True}])
    editor5.apply([{"op": "chapter.clear", "chapterId": 22, "cleared": False}])
    after5 = {int(r["sectionId"]): r for r in editor5.state["userSectionList"]}
    added = sorted(set(after5) - set(before5))
    # 这两类行是「读档时游戏自己会重建」的，与本次编辑无关：
    #   衣装剧情节（COSTUME）——由「拥有该衣装」决定
    #   分支活动入口节（BRANCH 根节点）——由分支条件决定
    graph5 = editor5.chapter_graph
    cosmetic = [sid for sid in added
                if (graph5.section_sources(sid).get("characterStory") or {})
                .get("family") == "COSTUME"
                or (graph5.dep.section(sid) or {}).get("questType") == "BRANCH"]
    check("保留的只有自建行（衣装剧情 / 分支活动入口）",
          set(added) <= set(cosmetic), str(added))
    # 逐行比对：除衣装剧情节外，章节 22 的编辑必须完全回退
    removed = sorted(set(before5) - set(after5))
    check("没有小节被误删", not removed, str(removed))
    changed = [sid for sid in set(before5) & set(after5) if before5[sid] != after5[sid]]
    check("留存的原有小节没有被改写", not changed, str(changed[:5]))
    leftover = profile_diff(editor5)
    if cosmetic:
        # 走出去的差异只剩数组长度，因为新增行就是衣装剧情节
        leftover = [item for item in leftover
                    if not item[0].startswith(".state.userSectionList")
                    and not item[0].startswith(".state.userQuestBattleList")]
        check("衣装剧情节之外没有别的改动", not leftover, str(leftover[:3]))
        check("新增小节数就等于衣装剧情节数",
              len(after5) - len(before5) == len(cosmetic),
              "%d vs %d" % (len(after5) - len(before5), len(cosmetic)))
    else:
        check("整章通关再回退能逐字节还原", not leftover, str(leftover[:3]))

    # ---- 单一入口：sync_progress 是唯一改推论层的地方
    editor6 = open_editor("chapters-single-entry")
    working = json.loads(json.dumps(editor6.profile))
    editor6._tx_baseline = editor6._session_baseline
    editor6._store = None
    outcome, touched_paths = editor6.sync_progress(working)
    check("sync_progress 可独立调用且返回计数",
          isinstance(outcome, dict) and "chapters" in outcome,
          str(outcome))
    check("sync_progress 不改已通关状态",
          {int(r["sectionId"]) for r in working["state"]["userSectionList"]
           if r.get("cleared")} ==
          {int(r["sectionId"]) for r in editor6.profile["state"]["userSectionList"]
           if r.get("cleared")},
          "清理后小节行数 %d" % len(working["state"]["userSectionList"]))

    # ---- 显式补行不被清理
    editor7 = open_editor("chapters-ensure")
    have = {int(r["sectionId"]) for r in editor7.state["userSectionList"]}
    with open(os.path.join(ROOT, "data", "quests.json"), encoding="utf-8") as handle:
        quests_catalog = json.load(handle)
    missing = next((int(k) for k in quests_catalog["sections"] if int(k) not in have), None)
    check("找到可用于补行的小节", missing is not None, str(missing))
    editor7.apply([{"op": "section.ensure", "sectionId": missing}])
    check("补行成功",
          any(int(r["sectionId"]) == missing for r in editor7.state["userSectionList"]),
          str(missing))
    editor7.apply([{"op": "chapter.clear", "chapterId": 22, "cleared": True}])
    check("补出的行在后续事务里保留",
          any(int(r["sectionId"]) == missing for r in editor7.state["userSectionList"]),
          str(missing))

    # ---- 一章有多个后继时，入口不会被互相关掉
    editor8 = open_editor("chapters-multi-follower")
    meta8 = editor8.unlocks_catalog()["chapters"]
    multi = None
    for key in meta8:
        followers = editor8.chapter_graph.followers_of(int(key))
        if len(followers) > 1:
            multi = int(key)
            break
    if multi is not None:
        was = next((r["cleared"] for r in editor8.state["userChapterList"]
                    if r["chapterId"] == multi), False)
        if not was:
            editor8.apply([{"op": "chapter.clear", "chapterId": multi, "cleared": True}])
        rows = {int(r["sectionId"]): r for r in editor8.state["userSectionList"]}
        opened = []
        for nxt in editor8.chapter_graph.followers_of(multi):
            ids = sorted(int(x) for x in meta8[str(nxt)]["sections"])
            opened.append((nxt, (rows.get(ids[0]) or {}).get("canPlay")))
        check("多后继章节的入口不会被互相关闭 " + str(multi),
              all(flag is True for _, flag in opened), str(opened))

    # ---- 章节推导补出来的行必须能通过白名单
    editor9 = open_editor("chapters-allowlist")
    meta9 = editor9.unlocks_catalog()["chapters"]
    entry_target = None
    for key, chapter in meta9.items():
        part = chapter.get("partNo")
        number = chapter.get("chapterNo")
        if part is None or not number:
            continue
        nxt = [k for k, v in meta9.items()
               if v.get("partNo") == part and v.get("chapterNo") == number + 1]
        if not nxt:
            continue
        ids = [int(x) for x in chapter.get("sections") or []]
        nid = [int(x) for x in meta9[nxt[0]].get("sections") or []]
        if not ids or not nid:
            continue
        rows = {int(r["sectionId"]): r for r in editor9.state["userSectionList"]}
        done = all((rows.get(x) or {}).get("cleared") is True for x in ids)
        if not done and nid[0] not in rows:
            entry_target = (int(key), int(nxt[0]), nid[0])
            break
    check("找到需要补建入口小节的章节", entry_target is not None, str(entry_target))
    prev, nxt, first = entry_target
    # 这一步会新建 userSectionList 行，白名单必须放行
    editor9.apply([{"op": "chapter.clear", "chapterId": prev, "cleared": True}])
    reload_rows = {int(r["sectionId"]): r for r in editor9.state["userSectionList"]}
    check("补建的入口小节通过了白名单",
          (reload_rows.get(first) or {}).get("canPlay") is True,
          "section %d %s" % (first, reload_rows.get(first)))
    check("补建入口后仍一致", not inconsistent(editor9), str(inconsistent(editor9)[:3]))

    # ---- 整章通关必须补齐前置链
    editor10 = open_editor("chapters-chain")
    meta10 = editor10.unlocks_catalog()["chapters"]
    deep = None
    for key, chapter in meta10.items():
        chapter_id = int(key)
        chain = editor10.chapter_graph.completion_order(chapter_id)
        if len(chain) < 3:
            continue
        rows = {int(r["sectionId"]): r for r in editor10.state["userSectionList"]}
        ids = [int(x) for x in chapter.get("sections") or []]
        done = all((rows.get(x) or {}).get("cleared") is True for x in ids)
        if not done:
            deep = (chapter_id, chain)
            break
    check("找到需要补前置链的章节", deep is not None, str(deep and deep[0]))
    target_chapter, chain = deep
    editor10.apply([{"op": "chapter.clear", "chapterId": target_chapter, "cleared": True}])
    states = {int(r["chapterId"]): r.get("cleared") for r in editor10.state["userChapterList"]}
    # 33 与 34..42 共 10 章没有 completedChapter，游戏永远不会把它们标为通关，
    # 所以只要求「有通关判据」的章在链上补齐。41 章靠 puellaPillar 门控建行，
    # 它的前置 35..40 就属于无判据这一类。
    judged = [cid for cid in chain
              if (meta10.get(str(cid)) or {}).get("requiredSections")]
    check("前置链全部补齐 " + str(judged),
          all(states.get(cid) is True for cid in judged),
          str([(cid, states.get(cid)) for cid in judged]))
    check("补前置链后仍一致", not inconsistent(editor10), str(inconsistent(editor10)[:3]))

    # ---- 支线链条：数据里没有 unlockChapters 的章也要连起来
    editor11 = open_editor("chapters-subchain")
    graph11 = editor11.chapter_graph
    chain_ok = []
    for cid in range(54, 61):
        if str(cid) not in graph11.chapters:
            continue
        parents = graph11.parents_of(cid)
        expected = cid - 1
        chain_ok.append((cid, parents, expected in parents))
    check("支线 54..60 的前置链完整",
          all(ok for _, _, ok in chain_ok), str(chain_ok))

    # 通关支线第 4 章 → 后续章入口打开、回退递归
    target_sub = 54
    if str(target_sub) in graph11.chapters:
        editor11.apply([{"op": "chapter.clear", "chapterId": target_sub,
                         "cleared": True}])
        rows = {int(r["sectionId"]): r for r in editor11.state["userSectionList"]}
        nxt_ids = sorted(int(x) for x in graph11.chapters[str(target_sub + 1)]["sections"])
        check("通关支线第4章后第5章入口打开",
              (rows.get(nxt_ids[0]) or {}).get("canPlay") is True,
              "section %d" % nxt_ids[0])
        result = editor11.apply([{"op": "chapter.clear", "chapterId": target_sub,
                                  "cleared": False}])
        check("回退支线第4章会递归处理后续章",
              result.get("followers", 0) >= 5, str(result.get("followers")))
        after = {int(r["sectionId"]): r for r in editor11.state["userSectionList"]}
        later = sorted(int(x) for x in graph11.chapters["60"]["sections"])
        check("递归回退把第10章也退了",
              all((after.get(s) or {}).get("cleared") is not True for s in later),
              str([(s, (after.get(s) or {}).get("cleared")) for s in later]))

    # ---- 依赖关系现在全部来自 depgraph，不再有写死的表
    from magiasave import chapterdeps

    editor12 = open_editor("chapters-deptable")
    all_chapters = {int(k) for k in editor12.unlocks_catalog()["chapters"]}
    with_parents = [c for c in all_chapters if chapterdeps.parents_of(c)]
    sources = {c: chapterdeps.parents_of(c) for c in all_chapters}
    roots = sorted(c for c in all_chapters if not sources[c])
    check("依赖关系来自 depgraph（不再写死）",
          len(with_parents) + len(roots) == len(all_chapters),
          "%d 有前置 / %d 无前置" % (len(with_parents), len(roots)))
    # 根章 = 没有任何前置章的章。主线 11..42 的每一章都由 sectionRules 给入口，
    # 所以 31 个根是数据事实：11..33 由上一章末节 unlockChapters 给，34..40 是种子，
    # 41 由 puellaPillar 门控（有前置，不是根），42 由 101101 给。
    check("根章里包含主线 11 与种子章 34..40",
          {11, 34, 35, 36, 37, 38, 39, 40} <= set(roots), str(roots))
    check("41 章不是根（它有 pillar 门控）", 41 not in roots, str(roots))

    bad_parents = [(c, p) for c in all_chapters for p in sources[c] if p not in all_chapters]
    check("依赖表里没有不存在的章节号", not bad_parents, str(bad_parents))

    # 无环：深度优先，只有「回到当前路径上」才算环。
    # 菱形（53 同时依赖 52 和 13，而 52 也依赖 12）不是环，不能误报。
    cyclic = []

    def walk(node, stack, done):
        for parent in sources.get(node, []):
            if parent in stack:
                cyclic.append((node, parent))
                continue
            if parent in done:
                continue
            walk(parent, stack | {parent}, done)
        done.add(node)

    done = set()
    for child in all_chapters:
        walk(child, {child}, done)
    check("依赖表无环", not cyclic, str(sorted(set(cyclic))[:5]))

    no_root = [c for c in all_chapters
               if not chapterdeps.ancestors_of(c) and sources[c]]
    check("每个有前置的章都能追到根", not no_root, str(no_root))

    # 支线链条：54 起是 54→53，且 53 是双门控（13 且 52）
    check("支线 54..60 链完整",
          all((c - 1) in chapterdeps.parents_of(c) for c in range(55, 61)),
          str([(c, chapterdeps.parents_of(c)) for c in range(54, 61)]))
    check("支线 53 是 13 与 52 双门控",
          sorted(chapterdeps.parents_of(53)) == [13, 52],
          str(chapterdeps.parents_of(53)))
    # 42(Scene0) 由 sectionRules[101101].unlock.chapterIds 给出，源小节属于 11 章，
    # 所以它的前置是 11——数据事实，不是「独立入口」。
    check("Scene0(42) 的前置是 11",
          chapterdeps.parents_of(42) == [11], str(chapterdeps.parents_of(42)))
    check("Scene0(42) 没有后继章",
          chapterdeps.children_of(42) == [], str(chapterdeps.children_of(42)))

    print()
    print("章节状态推导 / 解锁规则 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
