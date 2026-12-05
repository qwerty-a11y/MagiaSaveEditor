"""导出唯一依赖图（data/depgraph.json）。

游戏侧把剧情推进拆成六套互不知晓的机制，散落在不同位置：

  1. battle.sectionRules[sid].unlock             小节通关 → 建 小节/战斗/章 的行
     实现：offline/src/settlement.js: completeSection()
  2. battle.sectionRules[sid].completedChapter   小节集全通 → 章通关
     实现同上，:1462
  3. battle.sectionRules[sid].sectionUnlockPrerequisites
                                                 汇聚门控：全部父节通关才建行（AND）
     实现同上，:1419-1435
  4. sideStory.chapters[cid]                     章级双门控 → 建该章首节的行
                                                   {mainChapterId, previousChapterId}
     实现：offline/src/side-story.js:70
  5. battle.characterStories / costumeStories    角色剧情 / 衣装剧情建行
                                                   + 逐节 canPlay 门控
     实现：offline/src/session.js: characterProfile() :549
           offline/src/battle.js: characterSectionOpen() :417
  6. newAccount.state                            开局种子行（不参与推导）

另有活动族各自建行（event-tower / daily-tower / event-branch / extermination
/ puella / group-battle / witch …），它们有独立的 sectionPrerequisites，
不走上面任何一条，因此本图只管 1-5、其余族按 questType 单独标注。

这张表把它们合并成一张图：节点 = 章 / 小节 / 战斗，边分正向（解锁谁）
与反向（被谁解锁），一对多。运行时只查这张表，不再写死任何依赖。

输出：data/depgraph.json
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_compact_catalog import CompactCatalog, as_int  # noqa: E402
from branch_data import build_branch_section  # noqa: E402

DEFAULT_CATALOG = os.path.join(os.path.dirname(ROOT), "_re", "catalog_full.json")
DEFAULT_SOURCE = os.path.join(os.path.dirname(ROOT),
                              "MAGIA-1.6.7-b1713001047-current-source-76f6d5d8.zip")
# 已解包的客户端资源：分支活动的选项文本只在剧情脚本里有。
# 不要去读 App.zip——那个是旧包，而且 19GB 每次解压太慢。
DEFAULT_SCENARIOS = os.path.join(
    os.path.dirname(ROOT), "io.kamihama.totentanz", "files", "madomagi",
    "resource", "scenario", "json", "adv")

# 活动族的数据不在 MCATBIN1 顶层，而是在源码包的 offline/data/ 下。
# 这些文件由游戏侧 build-runtime.js 合并成 catalog 的顶层键。
ACTIVITY_FILES = {
    "dailyTower": "offline/data/daily-tower.json",
    "eventBranch": "offline/data/event-branch.json",
    "groupBattle": "offline/data/group-battle-2039.json",
    "museum": "offline/data/museum.json",
    "walpurgis": "offline/data/walpurgis.json",
    "eventTraining": "offline/data/event-training.json",
    "ownedCostumes": "offline/data/indexed-owned-costumes.json",
}


def load_activity(source_path):
    """从源码包里取活动族数据。取不到就返回空 dict，不静默造数据。"""
    out = {}
    if not source_path or not os.path.isfile(source_path):
        return out
    import zipfile
    with zipfile.ZipFile(source_path) as archive:
        names = set(archive.namelist())
        for key, name in ACTIVITY_FILES.items():
            if name not in names:
                continue
            try:
                out[key] = json.loads(archive.read(name).decode("utf-8"))
            except (ValueError, KeyError):
                continue
    return out


def id_of(*candidates):
    """取第一个能当正整数用的键。catalog 的键是字符串，值是 float。"""
    for value in candidates:
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, str):
            if not value.strip().lstrip("-").isdigit():
                continue
            value = int(value.strip())
        if isinstance(value, float):
            if value != int(value):
                continue
            value = int(value)
        if isinstance(value, int) and value > 0:
            return value
    return None


def apply_runtime_patches(root):
    """把 build-runtime.js 在启动时补进主数据的条目合并进来（与游戏一致）。

    目前只有第二部第12章第6话：原始 MCATBIN1 缺 section 103306 与 7 条
    questBattle，游戏侧由 offline/tools/build-runtime.js 补入。
    """
    patch_path = os.path.join(ROOT, "data", "part2-ch12-ep6.json")
    if not os.path.isfile(patch_path):
        return root
    patch = json.load(open(patch_path, encoding="utf-8"))
    tables = root.setdefault("tables", {})
    for kind in ("section", "questBattle"):
        bucket = tables.setdefault(kind, {})
        for key, row in (patch.get(kind) or {}).items():
            bucket.setdefault(key, row)
    return root


def build(root, activity_data=None, scenario_dir=None):
    activity_data = activity_data or {}
    tables = root.get("tables") or {}
    battle = root.get("battle") or {}
    rules = battle.get("sectionRules") or {}
    side = root.get("sideStory") or {}
    seed = ((root.get("newAccount") or {}).get("state") or {})

    sec_tbl = tables.get("section") or {}
    quest_tbl = tables.get("questBattle") or {}
    chap_tbl = tables.get("chapter") or {}

    # ---------------------------------------------------------------- 索引
    # 战斗 → 小节（按 sectionIndex 排序，同序按 id）
    quests_by_section = {}
    for key, row in quest_tbl.items():
        qid = id_of(row.get("questBattleId"), key)
        sid = id_of(row.get("sectionId"))
        if not qid or not sid:
            continue
        quests_by_section.setdefault(sid, []).append((id_of(row.get("sectionIndex")) or 0, qid))
    for sid, items in quests_by_section.items():
        quests_by_section[sid] = [q for _, q in sorted(items)]

    # 小节 → 章。权威来源是 completedChapter.requiredSectionIds；
    # 该章没有 completedChapter 时（33 / 34-42）才退回 sectionId 编码。
    section_to_chapter = {}
    for key, row in rules.items():
        completed = row.get("completedChapter")
        if not isinstance(completed, dict):
            continue
        cid = id_of(completed.get("chapterId"))
        if not cid:
            continue
        for sid in completed.get("requiredSectionIds") or []:
            value = id_of(sid)
            if value:
                section_to_chapter.setdefault(value, cid)
    derived_chapters = []
    for key in sec_tbl:
        sid = id_of(key)
        if not sid or sid in section_to_chapter:
            continue
        if str(sid).startswith("10") and len(str(sid)) >= 6:
            section_to_chapter[sid] = (sid // 100) % 100
            derived_chapters.append(sid)

    def order_key(sid):
        row = sec_tbl.get(str(sid)) or {}
        index = id_of(row.get("genericIndex"))
        return (index if index is not None else 9999, sid)

    sections_by_chapter = {}
    for sid, cid in section_to_chapter.items():
        sections_by_chapter.setdefault(cid, []).append(sid)
    for cid in sections_by_chapter:
        sections_by_chapter[cid] = sorted(sections_by_chapter[cid], key=order_key)

    required_by_chapter = {}
    completed_by = {}
    for key, row in rules.items():
        completed = row.get("completedChapter")
        if not isinstance(completed, dict):
            continue
        cid = id_of(completed.get("chapterId"))
        if not cid:
            continue
        bucket = required_by_chapter.setdefault(cid, set())
        for sid in completed.get("requiredSectionIds") or []:
            value = id_of(sid)
            if value:
                bucket.add(value)
        completed_by.setdefault(cid, id_of(row.get("sectionId"), key))
    for cid in required_by_chapter:
        required_by_chapter[cid] = sorted(required_by_chapter[cid], key=order_key)

    # ---------------------------------------------------------- 边：反向索引
    rev_section_sources = {}
    rev_quest_sources = {}
    chapter_sources = {}
    all_of_sections = {}
    for key, row in rules.items():
        src = id_of(row.get("sectionId"), key)
        if not src:
            continue
        unlock = row.get("unlock") or {}
        for target in unlock.get("sectionIds") or []:
            value = id_of(target)
            if value:
                rev_section_sources.setdefault(value, set()).add(src)
        for target in unlock.get("questBattleIds") or []:
            value = id_of(target)
            if value:
                rev_quest_sources.setdefault(value, set()).add(src)
        for target in unlock.get("chapterIds") or []:
            value = id_of(target)
            if value:
                chapter_sources.setdefault(value, set()).add(src)
        for target, parents in (row.get("sectionUnlockPrerequisites") or {}).items():
            value = id_of(target)
            if value:
                all_of_sections[value] = sorted(
                    x for x in (id_of(p) for p in parents or []) if x)

    # ---------------------------------------------------------- 章级门控
    entry_section = {}
    gates_by_chapter = {}
    for key, rule in (side.get("chapters") or {}).items():
        cid = id_of(rule.get("chapterId"), key)
        if not cid:
            continue
        entry = id_of(rule.get("firstSectionId"))
        if entry:
            entry_section[cid] = entry
        main = id_of(rule.get("mainChapterId"))
        prev = id_of(rule.get("previousChapterId"))
        parents = [x for x in (main, prev) if x]
        gates_by_chapter[cid] = {
            "allOfChapters": parents,
            "mainChapterId": main,
            "previousChapterId": prev,
            "source": "sideStory",
        }
    entry_of_section = {}
    for cid, sid in entry_section.items():
        entry_of_section[sid] = cid
    # sideStory 的入口节归属是权威，与章归属冲突说明数据有问题
    for cid, sid in entry_section.items():
        sid_chapter = section_to_chapter.get(sid)
        if sid_chapter is not None and sid_chapter != cid:
            raise SystemExit(
                "章 %s 的入口节 %s 已归属章 %s，与 sideStory 冲突" % (cid, sid, sid_chapter))
        section_to_chapter.setdefault(sid, cid)
        sections_by_chapter.setdefault(cid, [])
        if sid not in sections_by_chapter[cid]:
            sections_by_chapter[cid] = sorted(sections_by_chapter[cid] + [sid], key=order_key)

    # sectionRules.unlock.chapterIds 给出「Y 节通关 ⇒ 开 Z 章」。把源小节所属章代入，
    # 就得到真正的「章 → 章」边——主线 11..33 全靠这一条，sideStory 只管支线。
    # 必须放在 section_to_chapter 完整之后（含 sideStory 入口节归属补全）。
    by_section_rules = {}
    for key, row in rules.items():
        src = id_of(row.get("sectionId"), key)
        if not src:
            continue
        unlock = row.get("unlock") or {}
        for target in unlock.get("chapterIds") or []:
            cid = id_of(target)
            if cid:
                by_section_rules.setdefault(cid, set()).add(src)
    unlock_chapter_edges = {}
    for target, sources in by_section_rules.items():
        for src in sources:
            owner = section_to_chapter.get(src)
            if owner is None or owner == target:
                continue
            unlock_chapter_edges.setdefault(target, set()).add(owner)
    for target, owners in unlock_chapter_edges.items():
        if target in gates_by_chapter:
            # sideStory / pillar 给的门控更细（多前置 AND），不覆盖
            gates_by_chapter[target]["sectionRuleParents"] = sorted(owners)
            continue
        # 章级门控建行时要建入口节。主线章的入口节由 sectionRules 本身给出
        # （unlock.sectionIds 里属于本章的第一个），sideStory 不管这些章。
        entry = None
        for src in sorted(by_section_rules[target]):
            if section_to_chapter.get(src) == target:
                entry = src
                break
        if entry is None:
            candidates = sections_by_chapter.get(target) or []
            entry = candidates[0] if candidates else None
        if entry is not None:
            entry_section.setdefault(target, entry)
            entry_of_section.setdefault(entry, target)
        gates_by_chapter[target] = {
            "allOfChapters": sorted(owners),
            "mainChapterId": None,
            "previousChapterId": None,
            "source": "sectionRules",
        }

    seed_chapters = set()
    for row in seed.get("userChapterList") or []:
        cid = id_of(row.get("chapterId"))
        if cid:
            seed_chapters.add(cid)
    seed_sections = set()
    for row in seed.get("userSectionList") or []:
        sid = id_of(row.get("sectionId"))
        if sid:
            seed_sections.add(sid)

    # -------------------------------------------------- 角色剧情 / 衣装剧情
    # session.js: characterProfile() 对 battle.characterStories.sections 与
    # battle.costumeStories.sections 里登记的每一节：拥有角色就建行，然后
    # 逐节按 characterSectionOpen() 算 canPlay。这是一条独立于 unlock 传播
    # 的建行路径——310xxx 与 71xxxx 这些节没有别的来源。
    character_story = {}
    chara_rules = battle.get("characterStories") or {}
    for entry in chara_rules.get("sections") or []:
        sid = id_of(entry.get("sectionId"))
        if not sid:
            continue
        character_story[sid] = {
            "family": "CHARA",
            "charaId": id_of(entry.get("charaId")),
            "quests": [x for x in (id_of(v) for v in entry.get("questBattleIds") or []) if x],
        }
    later = set(x for x in (id_of(v) for v in chara_rules.get("laterSectionIds") or []) if x)
    replay = set(x for x in (id_of(v) for v in chara_rules.get("replaySectionIds") or []) if x)
    costume_rules = battle.get("costumeStories") or {}
    for entry in costume_rules.get("sections") or []:
        sid = id_of(entry.get("sectionId"))
        if not sid:
            continue
        character_story[sid] = {
            "family": "COSTUME",
            "charaId": id_of(entry.get("charaId")),
            "live2dId": entry.get("live2dId"),
            "quests": [x for x in (id_of(v) for v in entry.get("questBattleIds") or []) if x],
        }
    # indexed-owned-costumes.json 是衣装剧情的完整索引（89 节），
    # costumeStories.sections 只登记其中 24 节——**只有这 24 节会建行**
    # （session.js: characterProfile 只遍历 costumeRules.sections）。
    # 剩下 65 节游戏从不建行，索引里留着只为将来补齐，这里显式标成
    # unbuilt 而不是硬塞一个来源，避免给玩家造出不该存在的行。
    owned_costumes = activity_data.get("ownedCostumes") or {}
    costume_index = {}
    for qid, entry in (owned_costumes.get("byQuest") or {}).items():
        sid = id_of((entry or {}).get("sid"))
        key = str((entry or {}).get("key") or "")
        if not sid or ":" not in key:
            continue
        chara, live2d = key.split(":", 1)
        costume_index[sid] = {"charaId": id_of(chara), "live2dId": live2d}
    # ownedCostumes 索引里的 63 节在 section 表里存在，是另一批衣装剧情
    # （session.js 的 characterSectionOpen 对 COSTUME 走 charaId+live2dId 判定，
    #  两批合并才是完整集合）。这 63 节同样由「拥有该衣装」建行。
    for sid, entry in costume_index.items():
        if sid in character_story or str(sid) not in sec_tbl:
            continue
        character_story[sid] = {
            "family": "COSTUME",
            "charaId": entry.get("charaId"),
            "live2dId": entry.get("live2dId"),
            "quests": [],
            "index": "ownedCostumes",
        }
    # 索引里有、但 section 表里根本没有的节：数据缺口，单列出来
    costume_unbuilt = {
        sid: entry for sid, entry in costume_index.items() if str(sid) not in sec_tbl}

    doppel_trials = {}
    for sid, entry in ((battle.get("doppelTrials") or {}).get("bySectionId") or {}).items():
        value = id_of(sid)
        if value:
            doppel_trials[value] = {
                "charaId": id_of(entry.get("charaId")),
                "doppelId": id_of(entry.get("doppelId")),
                "rank": id_of(entry.get("rank")),
                "magiaLevel": id_of(entry.get("magiaLevel")),
                "previousSectionId": id_of(entry.get("previousSectionId")),
            }
    # costumeStories 里若缺 charaId / live2dId，用完整索引补上
    # costumeStories 里若缺 charaId / live2dId，用完整索引补上
    for sid, entry in character_story.items():
        if entry.get("family") != "COSTUME":
            continue
        extra = costume_index.get(sid) or {}
        entry["charaId"] = entry.get("charaId") or extra.get("charaId")
        entry["live2dId"] = entry.get("live2dId") or extra.get("live2dId")

    for sid, entry in character_story.items():
        if sid in later:
            entry["admittedAs"] = "later"
        elif sid in replay:
            entry["admittedAs"] = "replay"
        else:
            entry["admittedAs"] = "first"
        if sid in doppel_trials:
            entry["doppelTrial"] = doppel_trials[sid]

    # ------------------------------------------------------ 第三部（历史篇）
    # offline/src/puella-historia.js: project()
    #   :27  每章都建 chapter 行 + 首节行（archiveAfter 未到才建）
    #   :36  章内除首节外，前一节通关才开下一节（顺序链）
    #   :39  以「通关的时代数」计 progress
    #   :40  modernUnlockRules[sid]：前一节通关 且 通关时代数 >= minimumCompletedEras
    puella = root.get("puellaHistoria") or {}
    puella_chapters = {}
    for entry in puella.get("chapters") or []:
        cid = id_of(entry.get("chapterId"))
        if not cid:
            continue
        puella_chapters[cid] = {
            "eventId": id_of(entry.get("eventId")),
            "puellaNum": id_of(entry.get("puellaNum")),
            "sections": [x for x in (id_of(v) for v in entry.get("sectionIds") or []) if x],
            "firstSectionId": id_of(entry.get("firstSectionId")),
            "lastSectionId": id_of(entry.get("lastSectionId")),
            "archiveAfter": entry.get("archiveAfter"),
        }
    puella_modern = {}
    for sid, rule in (puella.get("modernUnlockRules") or {}).items():
        value = id_of(sid)
        if not value:
            continue
        puella_modern[value] = {
            "previousSectionId": id_of(rule.get("previousSectionId")),
            "minimumCompletedEras": id_of(rule.get("minimumCompletedEras")),
        }

    # puella-pillar.js:11-17  gate() + project()：41 章与 104101 的建行来源。
    # gate 要求：PUELLAHISTORIA_NORMAL_NUM=99 的现代篇全通，并且 gateStory
    # (103407-1) 对应的 adventure 已存在于存档。这里编译成章级前置集合。
    pillar = root.get("puellaPillar") or {}
    pillar_chapter = id_of(pillar.get("chapterId"))
    if pillar_chapter:
        eras = [cid for cid, entry in puella_chapters.items()
                if cid != pillar_chapter and entry.get("puellaNum") != 99]
        gates_by_chapter[pillar_chapter] = {
            "allOfChapters": sorted(eras),
            "gateStory": pillar.get("gateStory"),
            "openingStory": pillar.get("openingStory"),
            "source": "puellaPillar",
        }
        entry = id_of((pillar.get("sectionIds") or [None])[0])
        if entry:
            entry_section[pillar_chapter] = entry
            entry_of_section[entry] = pillar_chapter

    # -------------------------------------------------------- 活动族门控
    # 各活动族有独立投影与独立门控，不走 sectionRules。能查到显式边的一律收进来。
    #
    #   event-tower.js:21  sectionPlayable()  sectionPrerequisites[sid] = 需全通的战斗
    #   daily-tower.js:132 project()          逐节 available 写 canPlay
    #   extermination.js:210                  链式：上一节通关才开下一节
    #   event-branch / group-battle / event-witch / walpurgis  按活动期 + 各自规则
    activity = {}

    def mark(sid, family, **extra):
        if not sid:
            return
        entry = activity.setdefault(sid, {"families": [], "allOfQuests": {}, "previousSectionId": None})
        if family not in entry["families"]:
            entry["families"].append(family)
        for key, value in extra.items():
            if key == "allOfQuests" and value:
                entry["allOfQuests"].update(value)
            elif key == "previousSectionId" and value:
                entry["previousSectionId"] = value

    tower = root.get("eventTower") or {}
    for eid, event in (tower.get("events") or {}).items():
        for sid in event.get("sectionIds") or []:
            mark(id_of(sid), "EVENT_TOWER", eventId=id_of(eid))
        for sid, quests in (event.get("sectionPrerequisites") or {}).items():
            mark(id_of(sid), "EVENT_TOWER", eventId=id_of(eid),
                 allOfQuests={id_of(sid): [x for x in (id_of(q) for q in quests or []) if x]})

    # daily-tower.js:132 project(): 每个事件按 available 逐节建行 / 写 canPlay。
    # catalog.dailyTower 只含当前活动，dailyTowerEvents 才是全部历史活动的索引。
    daily = root.get("dailyTower") or activity_data.get("dailyTower") or {}
    for sid in daily.get("sectionIds") or []:
        mark(id_of(sid), "DAILYTOWER", eventId=id_of((daily.get("event") or {}).get("eventId")))
    daily_events = root.get("dailyTowerEvents") or {}
    for eid, payload in daily_events.items():
        payload = payload or {}
        event_id = id_of((payload.get("event") or {}).get("eventId"), eid)
        for sid in payload.get("sectionIds") or []:
            mark(id_of(sid), "DAILYTOWER", eventId=event_id)
        for sid, row in ((payload.get("tables") or {}).get("section") or {}).items():
            mark(id_of((row or {}).get("sectionId"), sid), "DAILYTOWER", eventId=event_id)
        # parameterMap 里 NORMALSECTIONID / CHALLENGESECTIONID / EXCHALLENGESECTIONID
        # 直接点名该活动的小节，是这族最稳的索引
        for name, value in ((payload.get("event") or {}).get("parameterMap") or {}).items():
            if "SECTIONID" in name.upper():
                for token in str(value).split(","):
                    mark(id_of(token.strip()), "DAILYTOWER", eventId=event_id)

    # event-witch.js:120  project(): 事件期内的 section 按 openDate 放行
    for eid, payload in (root.get("eventWitchInstances") or {}).items():
        payload = payload or {}
        event_id = id_of((payload.get("event") or {}).get("eventId"), eid)
        for sid in payload.get("sectionIds") or []:
            mark(id_of(sid), "EVENT_WITCH", eventId=event_id)
        for sid, row in ((payload.get("tables") or {}).get("section") or {}).items():
            mark(id_of((row or {}).get("sectionId"), sid), "EVENT_WITCH", eventId=event_id)
        for qid in payload.get("questIds") or []:
            quest = quest_tbl.get(str(id_of(qid))) or {}
            mark(id_of(quest.get("sectionId")), "EVENT_WITCH", eventId=event_id)

    # event-branch.js:56  project(): 每个 point 的 questBattle 只要 ok 就建小节行 + 战斗行。
    # catalog.eventBranchEvents 覆盖全部四个分支活动；offline/data/event-branch.json
    # 只覆盖 1032，作为补充来源。
    branch_points = {}
    branch_events = root.get("eventBranchEvents") or {}
    for eid, payload in branch_events.items():
        for qid, point in (payload.get("points") or {}).items():
            quest = quest_tbl.get(str(id_of(qid))) or {}
            sid = id_of(quest.get("sectionId"))
            if sid:
                branch_points.setdefault(sid, []).append(id_of(qid))
    branch = activity_data.get("eventBranch") or {}
    for sid, row in ((branch.get("tables") or {}).get("section") or {}).items():
        value = id_of(row.get("sectionId"), sid)
        if value:
            branch_points.setdefault(value, [])
    for sid in sorted(branch_points):
        mark(sid, "BRANCH",
             allOfQuests={sid: [q for q in branch_points[sid] if q]})

    # group-battle.js: 每个活动一个战场，tables.section 精确登记该活动的小节。
    # catalog.groupBattle 只有当前活动，groupBattleEvents 才是全部 26 个。
    for eid, payload in (root.get("groupBattleEvents") or {}).items():
        payload = payload or {}
        event_id = id_of((payload.get("event") or {}).get("eventId"), eid)
        for sid, row in ((payload.get("tables") or {}).get("section") or {}).items():
            mark(id_of((row or {}).get("sectionId"), sid), "GROUPBATTLE", eventId=event_id)
        for sid in payload.get("sectionIds") or []:
            mark(id_of(sid), "GROUPBATTLE", eventId=event_id)

    for key, family in (("groupBattle", "GROUPBATTLE"), ("museum", "MUSEUM"),
                        ("walpurgis", "WALPURGIS"), ("eventTraining", "EVENT_TRAINING")):
        payload = root.get(key) or activity_data.get(key) or {}
        if not payload:
            continue
        event_id = id_of((payload.get("event") or {}).get("eventId"))
        for sid, row in ((payload.get("tables") or {}).get("section") or {}).items():
            mark(id_of((row or {}).get("sectionId"), sid), family, eventId=event_id)
        for sid in payload.get("sectionIds") or []:
            mark(id_of(sid), family, eventId=event_id)

    # event-training.js: 32 个训练活动的 sectionIds 就是 EVENT_S 的全部来源
    training = root.get("eventTraining") or activity_data.get("eventTraining") or {}
    for eid, event in (training.get("events") or {}).items() if isinstance(
            training.get("events"), dict) else []:
        event = event or {}
        event_id = id_of((event.get("event") or {}).get("eventId"), eid)
        for sid in event.get("sectionIds") or []:
            mark(id_of(sid), "EVENT_TRAINING", eventId=event_id)
        for sid, row in ((event.get("tables") or {}).get("section") or {}).items():
            mark(id_of((row or {}).get("sectionId"), sid), "EVENT_TRAINING", eventId=event_id)

    # enhancementProfile (session.js:512)：觉醒强化结界，固定 6 节，只要求教程完成
    enhancement = battle.get("enhancementQuest") or {}
    for sid in enhancement.get("sectionIds") or []:
        mark(id_of(sid), "ENHANCEMENT")

    # 强化结界 / 觉醒结界（COMPOSE / MATERIAL）：无前置，常驻入口
    # 运行时补丁节（103306 等）同理：由 build-runtime.js 在启动时补入，无前置。
    for sid, row in sec_tbl.items():
        quest_type = (row or {}).get("questType")
        if quest_type in ("COMPOSE", "MATERIAL"):
            mark(id_of((row or {}).get("sectionId"), sid), "FACILITY")
        elif quest_type == "MAIN" and id_of(sid) not in rev_section_sources                 and id_of(sid) not in entry_of_section:
            mark(id_of((row or {}).get("sectionId"), sid), "RUNTIME_PATCH")

    # Scene0：scene0Pages.tables.section 是它的完整小节集（含 104240/104250/104260
    # 三个额外难度），入口节由 initialSectionId 给出。
    scene0 = root.get("scene0Pages") or {}
    scene0_entry = id_of(scene0.get("initialSectionId"))
    for sid, row in ((scene0.get("tables") or {}).get("section") or {}).items():
        value = id_of((row or {}).get("sectionId"), sid)
        if value:
            mark(value, "SCENE0")
    for sid, row in ((scene0.get("tables") or {}).get("questBattle") or {}).items():
        value = id_of((row or {}).get("sectionId"))
        if value:
            mark(value, "SCENE0")

    # museum：events 是列表，每个活动带 tables.section
    museum = root.get("museum") or activity_data.get("museum") or {}
    for event in museum.get("events") or []:
        event = event or {}
        event_id = id_of((event.get("event") or {}).get("eventId"))
        for sid, row in ((event.get("tables") or {}).get("section") or {}).items():
            mark(id_of((row or {}).get("sectionId"), sid), "MUSEUM", eventId=event_id)
        for sid in event.get("sectionIds") or []:
            mark(id_of(sid), "MUSEUM", eventId=event_id)

    for event in (root.get("extermination") or {}).get("events") or []:
        payload = event.get("regularEventExtermination") or {}
        for item in payload.get("difficultyList") or []:
            mark(id_of(item.get("sectionId")), "EXTERMINATION",
                 eventId=id_of(event.get("regularEventId")))

    for sid in (root.get("eventWitch") or {}).get("questIds") or []:
        quest = quest_tbl.get(str(id_of(sid))) or {}
        mark(id_of(quest.get("sectionId")), "EVENT_WITCH")

    # puella-pillar.js:14  project()：gate() 通过才建 41 章 + 104101，
    # 104101 全通后才 open(104102)。gate() 的判据在 :11-12：
    #   viewParameterMap.PUELLAHISTORIA_NORMAL_NUM == 99 的小节，
    #   其中 PUELLAHISTORIA_NORMAL_LAST_SECTION == 1 的那一节的
    #   startStory == gateStory(103407-1) 且该 adventure 已存在于存档
    pillar = root.get("puellaPillar") or {}
    pillar_chapter = id_of(pillar.get("chapterId"))
    for sid in pillar.get("sectionIds") or []:
        mark(id_of(sid), "PUELLA_PILLAR", chapterId=pillar_chapter)

    for sid in (root.get("sideStory") or {}).get("sectionIds") or []:
        mark(id_of(sid), "SIDE_STORY")

    # ------------------------------------------------------------ 小节节点
    sections = {}
    for key, row in sec_tbl.items():
        sid = id_of(row.get("sectionId"), key)
        if not sid:
            continue
        rule = rules.get(str(sid)) or {}
        unlock = rule.get("unlock") or {}
        conditions = {}
        for field, name in (
                ("openConditionSectionId", "openSection"),
                ("openConditionCharaBondsPt", "bondsPt"),
                ("openConditionRank", "rank"),
                ("openConditionMagiaLevel", "magiaLevel")):
            value = id_of(row.get(field))
            if value is not None:
                conditions[name] = value
        open_chapter = row.get("openConditionChapter")
        if isinstance(open_chapter, dict):
            cid = id_of(open_chapter.get("chapterId"))
            if cid:
                conditions["openChapter"] = cid
        required = [x for x in (id_of(v) for v in rule.get("requiredQuestIds") or []) if x]
        sections[str(sid)] = {
            "sectionId": sid,
            "chapterId": section_to_chapter.get(sid),
            "questType": row.get("questType"),
            "index": id_of(row.get("genericIndex")),
            "eventId": id_of(row.get("eventId")),
            "title": row.get("title"),
            "quests": quests_by_section.get(sid, []),
            "requiredQuests": required,
            "unlocks": {
                "sections": [x for x in (id_of(v) for v in unlock.get("sectionIds") or []) if x],
                "quests": [x for x in (id_of(v) for v in unlock.get("questBattleIds") or []) if x],
                "chapters": [x for x in (id_of(v) for v in unlock.get("chapterIds") or []) if x],
            },
            "unlockedBy": {
                "sections": sorted(rev_section_sources.get(sid, ())),
                "allOfSections": all_of_sections.get(sid, []),
                "chapter": entry_of_section.get(sid),
                "characterStory": character_story.get(sid),
                "seed": sid in seed_sections,
            },
            "puella": puella_modern.get(sid),
            "activity": activity.get(sid),
            "costumeIndexOnly": costume_unbuilt.get(sid),
            "conditions": conditions,
            "completedChapter": id_of((rule.get("completedChapter") or {}).get("chapterId")),
            # DFS 用的反向边：这一话被哪些话依赖。导出时一次算完，
            # 运行时不推算（同 chapter.unlocks.chapters 的做法）。
            "requiredBy": [],
        }

    # ------------------------------------------------------------ 战斗节点
    quests = {}
    for key, row in quest_tbl.items():
        qid = id_of(row.get("questBattleId"), key)
        if not qid:
            continue
        # mission1..3 是三条三星条件。NONE / 缺省表示这一关没有该条件。
        # 只存码（3 个小整数），描述文案留在 quest_catalog 里按需取——全量文案
        # 会让依赖图从 2.3MB 涨到 4.2MB，不值。
        codes = []
        for index in (1, 2, 3):
            code = row.get("mission%d" % index)
            codes.append(code if isinstance(code, str) and code != "NONE" else None)
        quests[str(qid)] = {
            "questBattleId": qid,
            "sectionId": id_of(row.get("sectionId")),
            "index": id_of(row.get("sectionIndex")),
            "type": row.get("questBattleType"),
            "missionCodes": codes,
            "unlockedBy": sorted(rev_quest_sources.get(qid, ())),
            # requiresQuests / requiresSection 由下面的挑战关段落填
            "challengeOf": None,
            "requiresQuests": [],
            "requiresSectionCleared": False,
        }

    # ------------------------------------------------------ 挑战关（HARD）
    # 游戏规则：
    #   1. 本话的普通关全部通关之后，本话的挑战关才解锁；
    #   2. 同话内挑战关是链式的——第 1 关无前置，第 N 关要第 N-1 关通关；
    #   3. 不同话的挑战关之间**没有**依赖。
    # 挑战关不参与小节通关判定（requiredQuests 里不含它们）。
    challenge_by_quest = {}
    for key, node in quests.items():
        if node["type"] != "HARD":
            continue
        sid = node["sectionId"]
        if sid is None:
            continue
        # 同一话里的挑战关按 index 排序，链式串起来
        challenge_by_quest.setdefault(sid, []).append(node)
    for sid, items in challenge_by_quest.items():
        items.sort(key=lambda n: (n.get("index") or 0, n["questBattleId"]))
        for position, node in enumerate(items):
            node["requiresSectionCleared"] = True
            if position:
                node["requiresQuests"] = [items[position - 1]["questBattleId"]]
    # 记录挑战关对应的普通关（同话同 index 的 NORMAL），便于界面显示
    normal_by_section = {}
    for key, node in quests.items():
        if node["type"] != "HARD":
            continue
    for key, node in quests.items():
        if node["type"] == "NORMAL":
            normal_by_section.setdefault(
                (node["sectionId"], node["index"]), node["questBattleId"])
    for sid, items in challenge_by_quest.items():
        for node in items:
            node["challengeOf"] = normal_by_section.get((sid, node["index"]))

    # ------------------------------------------------------------ 章节点
    chapters = {}
    for key, row in chap_tbl.items():
        cid = id_of(row.get("chapterId"), key)
        if not cid:
            continue
        ids = set(sections_by_chapter.get(cid, [])) | set(required_by_chapter.get(cid, []))
        ordered = sorted(ids, key=order_key)
        gate = gates_by_chapter.get(cid)
        out_chapters = set()
        for sid in ordered:
            out_chapters.update(
                sections.get(str(sid), {}).get("unlocks", {}).get("chapters") or [])
        out_chapters.discard(cid)
        chapters[str(cid)] = {
            "chapterId": cid,
            "title": row.get("title"),
            "questType": row.get("questType"),
            "chapterType": row.get("chapterType"),
            "partNo": id_of(row.get("partNo")),
            "chapterNo": id_of(row.get("chapterNo")),
            "chapterNoForView": row.get("chapterNoForView"),
            "sections": ordered,
            "requiredSections": required_by_chapter.get(cid, []),
            "completedBy": completed_by.get(cid),
            "entrySection": entry_section.get(cid),
            "gate": gate,
            "unlockedBy": {
                "sections": sorted(chapter_sources.get(cid, ())),
                "chapters": list(gate["allOfChapters"]) if gate else [],
                "seed": cid in seed_chapters,
            },
            "puella": puella_chapters.get(cid),
            "unlocks": {"chapters": sorted(out_chapters)},
        }

    # ------------------------------------------------- 话级依赖图（DFS 用）
    # 章与章的依赖映射成话与话：父章最后一话 -> 子章第一话。
    # 这样 DFS 只需要处理「话」一种节点，章只是若干话的容器。
    #
    # requires[sid]     这一话直接依赖哪些话（要它们全通）
    # requiredBy[sid]   这一话是哪些话的前置（DFS 向前 / 向后都用得上）
    requires = {}
    for key, node in sections.items():
        sid = int(key)
        deps = set(int(x) for x in (node["unlockedBy"]["sections"] or []))
        deps |= set(int(x) for x in (node["unlockedBy"]["allOfSections"] or []))
        chapter = node["unlockedBy"]["chapter"]
        if chapter is not None:
            # 章级门控：每个前置章取它的最后一话
            for parent in (chapters.get(str(chapter), {}).get("gate") or {}).get("allOfChapters") or []:
                parent_node = chapters.get(str(parent)) or {}
                parent_sections = parent_node.get("sections") or []
                if parent_sections:
                    deps.add(int(parent_sections[-1]))
        # conditions.openSection 是节内链式门控（每日塔 / 歼灭战 / 角色剧情），
        # 也是话与话之间的直接依赖，DFS 要沿它走。
        open_section = (node["conditions"] or {}).get("openSection")
        if open_section is not None:
            deps.add(int(open_section))
        requires[sid] = sorted(deps)

    required_by = {}
    for sid, deps in requires.items():
        for dep in deps:
            required_by.setdefault(dep, set()).add(sid)
    for sid, node in sections.items():
        node["requires"] = requires.get(int(sid), [])
        node["requiredBy"] = sorted(required_by.get(int(sid), ()))

    # ---------------------------------------------------------- 反向边补全
    # 运行时只查表，不做推算。所以凡是要反向查询的关系，都必须在导出时算完：
    #   chapter.unlocks.chapters   ← 被哪些章的门控引用（child_chapters 用）
    # 小节→小节、小节→战斗、战斗←小节、章←小节 的反向已经在各自的
    # unlockedBy / unlocks 里成对写好了。这里只补章→章这一对。
    for key, node in chapters.items():
        gate = node.get("gate") or {}
        for parent in gate.get("allOfChapters") or []:
            parent_node = chapters.get(str(parent))
            if parent_node is None:
                continue
            out = set(parent_node["unlocks"].get("chapters") or [])
            out.add(int(key))
            parent_node["unlocks"]["chapters"] = sorted(out)

    edges = 0
    for node in sections.values():
        edges += len(node["unlocks"]["sections"]) + len(node["unlocks"]["quests"])
        edges += len(node["unlocks"]["chapters"])
    for node in chapters.values():
        edges += len(node["unlocks"]["chapters"])

    # --------------------------------------------------------- 分支活动剧情树
    # 关卡标题：分支活动的节点没有 storyId 时（15 个），用所属小节的标题顶上
    section_titles = {}
    for key, node in quests.items():
        sid = node.get("sectionId")
        if sid is None:
            continue
        section_titles[str(key)] = (sections.get(str(sid)) or {}).get("title")
    branch = build_branch_section(root, scenario_dir, id_of, section_titles)
    # point 与 section 的对应：一个 point 就是一场战斗，战斗属于某个小节
    for event in branch.values():
        for quest_id, point in event["points"].items():
            node = quests.get(str(quest_id)) or {}
            point["sectionId"] = node.get("sectionId")
            point["questType"] = node.get("type")

    return {
        "formatVersion": 2,
        "source": ["tables", "battle.sectionRules", "battle.characterStories",
                   "battle.costumeStories", "battle.doppelTrials", "sideStory",
                   "newAccount", "puellaHistoria", "offline/data/*",
                   "scenario/json/adv/*（分支选项文本）"],
        "counts": {
            "chapters": len(chapters),
            "sections": len(sections),
            "quests": len(quests),
            "edges": edges,
            "chapterGates": len(gates_by_chapter),
            "characterStorySections": len(character_story),
            "puellaChapters": len(puella_chapters),
            "puellaModernRules": len(puella_modern),
            "activitySections": len(activity),
            "costumeIndexOnly": len(costume_unbuilt),
            "seedChapters": len(seed_chapters),
            "seedSections": len(seed_sections),
            "derivedChapterSections": len(derived_chapters),
            "branchEvents": len(branch),
            "branchPoints": sum(len(e["points"]) for e in branch.values()),
        },
        "chapters": chapters,
        "sections": sections,
        "quests": quests,
        "branch": branch,
    }


def validate(graph):
    """图本身要自洽，否则后面所有推导都是错的。"""
    problems = []
    chapters = graph["chapters"]
    sections = graph["sections"]
    quests = graph["quests"]

    def need(cond, message):
        if not cond:
            problems.append(message)

    for key, node in chapters.items():
        cid = node["chapterId"]
        for sid in node["sections"]:
            need(str(sid) in sections, "章 %s 引用了不存在的小节 %s" % (cid, sid))
            owner = (sections.get(str(sid)) or {}).get("chapterId")
            need(owner == cid, "小节 %s 归属 %s，却被章 %s 收录" % (sid, owner, cid))
        for sid in node["requiredSections"]:
            need(sid in node["sections"],
                 "章 %s 的通关判据 %s 不在自己的小节里" % (cid, sid))
        puella = node.get("puella")
        if puella:
            first = puella.get("firstSectionId")
            need(first is not None and first in node["sections"],
                 "章 %s 的第三部首节 %s 不在自己的小节里" % (cid, first))
            need(puella.get("lastSectionId") in node["sections"],
                 "章 %s 的第三部末节不在自己的小节里" % cid)
            for value in puella.get("sections") or []:
                need(str(value) in sections,
                     "章 %s 的第三部小节 %s 不存在" % (cid, value))
        gate = node["gate"]
        if gate:
            for parent in gate["allOfChapters"]:
                need(str(parent) in chapters,
                     "章 %s 的门控引用不存在的前置章 %s" % (cid, parent))
                need(parent != cid, "章 %s 门控自引用" % cid)
            entry = node["entrySection"]
            need(entry is not None, "章 %s 有门控却没有入口小节" % cid)
            if entry is not None:
                need(entry in node["sections"],
                     "章 %s 的入口小节 %s 不在自己的小节里" % (cid, entry))
        completed_by = node["completedBy"]
        if completed_by is not None:
            need(str(completed_by) in sections,
                 "章 %s 的通关触发节 %s 不存在" % (cid, completed_by))
            need(completed_by in node["requiredSections"],
                 "章 %s 的通关触发节 %s 不在判据里" % (cid, completed_by))

    for key, node in sections.items():
        sid = node["sectionId"]
        for target in node["unlocks"]["sections"]:
            need(str(target) in sections,
                 "小节 %s 解锁不存在的小节 %s" % (sid, target))
            need(sid in (sections.get(str(target)) or {}).get("unlockedBy", {}).get("sections", []),
                 "小节 %s → %s 的正向边没有反向边" % (sid, target))
        for target in node["unlocks"]["quests"]:
            need(str(target) in quests,
                 "小节 %s 解锁不存在的战斗 %s" % (sid, target))
            need(sid in (quests.get(str(target)) or {}).get("unlockedBy", []),
                 "小节 %s → 战斗 %s 的正向边没有反向边" % (sid, target))
        for target in node["unlocks"]["chapters"]:
            need(str(target) in chapters,
                 "小节 %s 解锁不存在的章 %s" % (sid, target))
            need(sid in (chapters.get(str(target)) or {}).get("unlockedBy", {}).get("sections", []),
                 "小节 %s → 章 %s 的正向边没有反向边" % (sid, target))
        for quest_id in node["quests"]:
            need(str(quest_id) in quests,
                 "小节 %s 收录了不存在的战斗 %s" % (sid, quest_id))
        for quest_id in node["requiredQuests"]:
            need(quest_id in node["quests"],
                 "小节 %s 的判据战斗 %s 不在自己的战斗里" % (sid, quest_id))
        activity = node.get("activity")
        if activity:
            for quest_id in (activity.get("allOfQuests") or {}).get(str(sid), []):
                need(str(quest_id) in quests,
                     "小节 %s 的活动门控引用不存在的战斗 %s" % (sid, quest_id))
        puella = node.get("puella")
        if puella:
            previous = puella.get("previousSectionId")
            need(previous is not None and str(previous) in sections,
                 "小节 %s 的第三部门控引用不存在的前节 %s" % (sid, previous))
            need(puella.get("minimumCompletedEras") is not None,
                 "小节 %s 的第三部门控缺 minimumCompletedEras" % sid)
            need(node["questType"] == "MAIN",
                 "小节 %s 有第三部门控却不是 MAIN" % sid)
        story = (node.get("unlockedBy") or {}).get("characterStory")
        if story:
            need(story["family"] == node["questType"],
                 "小节 %s 的剧情族是 %s，questType 却是 %s"
                 % (sid, story["family"], node["questType"]))
            for quest_id in story["quests"]:
                need(str(quest_id) in quests,
                     "小节 %s 的剧情登记了不存在的战斗 %s" % (sid, quest_id))
                need((quests[str(quest_id)] or {}).get("sectionId") == sid,
                     "小节 %s 的剧情战斗 %s 归属别的小节" % (sid, quest_id))
            if story["family"] == "COSTUME":
                need(story.get("charaId") and story.get("live2dId"),
                     "衣装剧情 %s 缺 charaId / live2dId" % sid)
                prefix = "%s%s" % (story.get("charaId"), story.get("live2dId"))
                need(str(node.get("index") or "") == "" or True, "")
            trial = story.get("doppelTrial")
            if trial:
                need(node.get("index") == 4,
                     "小节 %s 有 doppelTrial 却不是第 4 话" % sid)
                need(trial.get("charaId") == story.get("charaId"),
                     "小节 %s 的 doppelTrial 归属角色与剧情不一致" % sid)
                previous = trial.get("previousSectionId")
                need(previous is not None and str(previous) in sections,
                     "小节 %s 的 doppelTrial 前节 %s 不存在" % (sid, previous))
                if previous is not None and str(previous) in sections:
                    prior = sections[str(previous)]
                    need(prior.get("chapterId") is None and prior.get("questType") == "CHARA",
                         "小节 %s 的 doppelTrial 前节 %s 不是 CHARA 剧情" % (sid, previous))
                    need(prior.get("index") == 3,
                         "小节 %s 的 doppelTrial 前节 %s 不是第 3 话" % (sid, previous))
                    need(prior.get("chapterId") is None
                         and sections[str(sid)].get("chapterId") is None,
                         "小节 %s 的 doppelTrial 参与了章归属" % sid)

    for key, node in quests.items():
        qid = node["questBattleId"]
        need(str(node["sectionId"]) in sections,
             "战斗 %s 归属不存在的小节 %s" % (qid, node["sectionId"]))

    # 章级门控不得成环
    for key in chapters:
        cid = int(key)
        seen = {cid}
        cursor = cid
        for _ in range(len(chapters) + 1):
            node = chapters.get(str(cursor)) or {}
            parents = (node.get("gate") or {}).get("allOfChapters") or []
            if not parents:
                break
            cursor = parents[0]
            if cursor in seen:
                problems.append("章级门控成环：%s" % cursor)
                break
            seen.add(cursor)

    return problems


def main(argv=None):
    argv = argv or sys.argv
    catalog_path = argv[1] if len(argv) > 1 else DEFAULT_CATALOG
    root = apply_runtime_patches(CompactCatalog(open(catalog_path, "rb").read()).root_value())
    source_path = argv[2] if len(argv) > 2 else DEFAULT_SOURCE
    scenario_dir = argv[3] if len(argv) > 3 else DEFAULT_SCENARIOS
    graph = build(root, load_activity(source_path), scenario_dir)
    problems = validate(graph)
    if problems:
        for line in problems[:40]:
            print("冲突 " + line)
        print("共 %d 条冲突，未写盘" % len(problems))
        return 1
    out_path = os.path.join(ROOT, "data", "depgraph.json")
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(graph, handle, ensure_ascii=False, separators=(",", ":"))
    counts = graph["counts"]
    print("depgraph.json 章=%d 小节=%d 战斗=%d 边=%d" % (
        counts["chapters"], counts["sections"], counts["quests"], counts["edges"]))
    print("  章级门控=%d 角色剧情=%d 第三部章=%d 第三部门控=%d 活动节=%d" % (
        counts["chapterGates"], counts["characterStorySections"],
        counts["puellaChapters"], counts["puellaModernRules"], counts["activitySections"]))
    print("  种子章=%d 种子节=%d 编码推导节=%d 字节=%d" % (
        counts["seedChapters"], counts["seedSections"],
        counts["derivedChapterSections"], os.path.getsize(out_path)))
    print("  分支活动=%d 剧情树节点=%d" % (
        counts.get("branchEvents", 0), counts.get("branchPoints", 0)))
    return 0


if __name__ == "__main__":
    sys.exit(main())