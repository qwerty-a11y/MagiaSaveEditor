#!/usr/bin/env python3
"""从 1.7.4 数据包逐域提取「活动 → 分组 → 小节 → 战斗」，连同游戏内显示名。

存档编辑器只需要 ID 就能改状态，但界面必须显示游戏里的名字，层级也必须跟游戏
一致，否则整页都是编号。各族的分组维度都是数据文件自带的字段，不做跨域拟合：

  daily-tower    section.parameter 分 剧情 / 挑战 / 高难度挑战 / 百祸挑战
                 quest 名取 native.scenario.titleExtend（"剧情 1" "挑战 3"）
  training       section.parameter 分 强化 / 事件 / 剧情 / 特级 / EX 挑战副本
                 quest 名取记录自带的 title（"强化副本 1"）
  group-battle   stageLists 的档位 + difficultyList 的 NORMAL/HARD/EXTRA
  branch         parts[].name 分 １部 / ２部，quest 名取 titleExtend（"1日目 1話"）
  tower          单节多关，按 sectionIndex 与 difficulty
  witch          localConfig 的 normal / sub / challenge 三组，战斗由 MCATBIN1 反查
  puella-pillar  quest 名取 titleExtend（"第8章 1話"）
  其余族         数据里没有名字，按序号

输出 data/event-catalog.json，结构：
  events[i] = {
    key, family, eventId, name, start, end, basis,
    groups:  [{key, label, note}]                       活动内的分组（顺序即游戏内顺序）
    sections:[{id, label, note, group}]                 剧情小节
    quests:  [{id, label, note, group, section, difficulty, boss, index}]
    adventures: [id]
  }
"""

import argparse
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 每日塔的四种小节类型：与战斗 titleExtend 前缀一一对应（1908/1020/390/154 全部吻合）
DAILY_TYPES = [
    ("DAILYTOWERTYPE=NORMAL", "剧情"),
    ("DAILYTOWERTYPE=CHALLENGE", "挑战"),
    ("DAILYTOWERTYPE=EXCHALLENGE", "高难度挑战"),
    ("DAILYTOWERTYPE=ENDLESSCHALLENGE", "百祸挑战"),
]
DAILY_LABELS = dict(DAILY_TYPES)

# 养成活动的五种副本
TRAINING_TYPES = [
    ("TRAININGTYPE=COMPOSE", "强化副本"),
    ("TRAININGTYPE=EPISODE", "事件副本"),
    ("TRAININGTYPE=STORY", "剧情副本"),
    ("TRAININGTYPE=EXTRA", "特级副本"),
    ("TRAININGTYPE=CHALLENGE", "EX 挑战副本"),
]
TRAINING_LABELS = dict(TRAINING_TYPES)


def load(archive, name):
    try:
        return json.loads(archive.read(name).decode("utf-8"))
    except KeyError:
        return None


def norm(date):
    if not isinstance(date, str):
        return None
    match = re.match(r"(\d{4})/(\d{2})/(\d{2})", date)
    return match.group(0) if match else None


def as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == int(value):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None


def text(value):
    return value if isinstance(value, str) and value.strip() else None





class Meta:
    """MCATBIN1 导出的小节 / 战斗元数据（data/quest-meta.json），用来补难度与反查归属。"""

    def __init__(self, payload):
        payload = payload or {}
        self.sections = payload.get("sections") or {}
        self.quests = payload.get("quests") or {}
        self.by_section = {}
        for qid, row in self.quests.items():
            sid = as_int((row or {}).get("sectionId"))
            if sid:
                self.by_section.setdefault(sid, []).append(as_int(qid))
        for ids in self.by_section.values():
            ids.sort()

    def section(self, section_id):
        return self.sections.get(str(section_id)) or {}

    def quest(self, quest_id):
        return self.quests.get(str(quest_id)) or {}

    def quests_of(self, section_id):
        return list(self.by_section.get(int(section_id), []))


class Collector:
    def __init__(self, meta):
        self.meta = meta
        self.events = {}

    def event(self, key, **fields):
        row = self.events.get(key)
        if row is None:
            row = {"key": key, "groups": [], "sections": [], "quests": [],
                   "challenges": [], "adventures": []}
            self.events[key] = row
        for field, value in fields.items():
            if field == "group" and value:
                label = value.get("label")
                if not any(g["label"] == label for g in row["groups"]):
                    row["groups"].append({"key": value.get("key") or label,
                                          "label": label,
                                          "note": value.get("note")})
            elif field == "adventures":
                for item in value or []:
                    if item and item not in row["adventures"]:
                        row["adventures"].append(item)
            elif value is not None:
                row[field] = value
        return row

    def section(self, key, section_id, label=None, group=None, note=None):
        row = self.event(key)
        section_id = as_int(section_id)
        if not section_id:
            return None
        for item in row["sections"]:
            if item["id"] == section_id:
                if label and not item.get("label"):
                    item["label"] = label
                if group and not item.get("group"):
                    item["group"] = group
                if note and not item.get("note"):
                    item["note"] = note
                return item
        item = {"id": section_id, "label": label, "note": note, "group": group}
        row["sections"].append(item)
        return item

    def challenge(self, key, challenge_id, label=None, group=None, note=None, quest=None,
                  target=None):
        row = self.event(key)
        challenge_id = as_int(challenge_id)
        if not challenge_id:
            return None
        for item in row["challenges"]:
            if item["id"] == challenge_id:
                if label and not item.get("label"):
                    item["label"] = label
                if group and not item.get("group"):
                    item["group"] = group
                if note and not item.get("note"):
                    item["note"] = note
                if quest and not item.get("quest"):
                    item["quest"] = quest
                if target and not item.get("target"):
                    item["target"] = as_int(target)
                return item
        item = {"id": challenge_id, "label": label, "note": note, "group": group,
                "quest": as_int(quest), "target": as_int(target)}
        row["challenges"].append(item)
        return item

    def quest(self, key, quest_id, label=None, group=None, note=None, section=None):
        row = self.event(key)
        quest_id = as_int(quest_id)
        if not quest_id:
            return None
        for item in row["quests"]:
            if item["id"] == quest_id:
                if label and not item.get("label"):
                    item["label"] = label
                if group and not item.get("group"):
                    item["group"] = group
                if note and not item.get("note"):
                    item["note"] = note
                if section and not item.get("section"):
                    item["section"] = as_int(section)
                return item
        meta = self.meta.quest(quest_id)
        item = {
            "id": quest_id,
            "label": label or meta.get("title"),
            "note": note,
            "group": group,
            "section": as_int(section) or meta.get("sectionId"),
            "index": meta.get("sectionIndex"),
            "difficulty": meta.get("difficulty"),
            "boss": bool(meta.get("boss")),
        }
        row["quests"].append(item)
        return item

    def finish(self):
        out = []
        for key, row in self.events.items():
            sections = sorted(row["sections"],
                              key=lambda s: (self._group_rank(row, s.get("group")),
                                             s["id"]))
            quests = sorted(row["quests"],
                            key=lambda q: (self._group_rank(row, q.get("group")),
                                           q.get("section") or 0,
                                           q.get("index") or 0, q["id"]))
            out.append({
                "key": key,
                "family": row.get("family"),
                "eventId": row.get("eventId"),
                "name": row.get("name"),
                "start": row.get("start"),
                "end": row.get("end"),
                "basis": row.get("basis"),
                "groups": [g for g in row["groups"]
                           if any(s.get("group") == g["label"] for s in sections)
                           or any(q.get("group") == g["label"] for q in quests)
                           or any(c.get("group") == g["label"]
                                  for c in row["challenges"])],
                "sections": sections,
                "quests": quests,
                "challenges": sorted(row["challenges"], key=lambda c: c["id"]),
                "adventures": row["adventures"],
                # 心魔战的战斗规则（其他族没有这个键）
                "battle": row.get("battle"),
                # 登录剧情的分话标题（adventureId -> 「第 N 话」）
                "storyTitles": row.get("storyTitles"),
            })
        out.sort(key=lambda r: (r["start"] or "9999", r["family"] or "",
                                r["eventId"] or 0))
        return out

    @staticmethod
    def _group_rank(row, label):
        for index, group in enumerate(row["groups"]):
            if group["label"] == label:
                return index
        return len(row["groups"])


def collect_branch(archive, col, meta):
    data = load(archive, "offline/data/event-branch.json")
    if not data:
        return
    quest_defs = data.get("quests") or {}
    for eid, ev in (data.get("events") or {}).items():
        event = ev.get("event") or {}
        event_id = as_int(event.get("eventId") or eid)
        if not event_id:
            continue
        key = "branch:%s" % event_id
        parts = {}
        for part in ev.get("parts") or []:
            number = as_int(part.get("eventPartNo"))
            if not number:
                continue
            name = text(part.get("name")) or ("第%s部" % number)
            charas = [text(n) for n in (part.get("charaIdNameMap") or {}).values()]
            parts[number] = {
                "key": "part%s" % number,
                "label": name,
                "note": " / ".join(x for x in charas if x) or None,
            }
        col.event(key, family="branch", eventId=event_id,
                  name=text(event.get("name")),
                  start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                  basis="event-branch.json")
        for number in sorted(parts):
            col.event(key, group=parts[number])
        seen_section = {}
        for qid, record in (ev.get("points") or {}).items():
            point = (record or {}).get("point") or {}
            quest_id = as_int(point.get("questBattleId") or qid)
            number = as_int(point.get("eventPartNo")) or 1
            group = parts.get(number, {}).get("label")
            quest_meta = meta.quest(quest_id)
            section_id = quest_meta.get("sectionId")
            scenario = ((quest_defs.get(qid) or {}).get("native") or {}).get("scenario") or {}
            label = text(scenario.get("titleExtend")) or text(point.get("title"))
            point_name = text(point.get("title"))
            note = None
            if point.get("pointX") is not None and point.get("pointY") is not None:
                note = "分支点 (%s,%s)" % (point.get("pointX"), point.get("pointY"))
                if point.get("branch"):
                    note += " · 分歧"
            if section_id is not None:
                # 小节自带的标题只有「1话」「2话」，会跨日子重复；战斗名「1日目 1話」
                # 才是唯一标识，所以小节标签直接用战斗名。
                if section_id not in seen_section:
                    seen_section[section_id] = len(seen_section) + 1
                    col.section(key, section_id, label=label, group=group)
            col.quest(key, quest_id, label=label, group=group, note=note,
                      section=section_id)
    return


def heart_battle_params(group, boss, rewards, increment, condition, medal):
    """把一期心魔战的战斗规则整理成界面要用的形状。

    数值全部来自数据包，口径见 offline/src/group-battle.js：
      :142-153  GP / 评价系数 / 勋章公式   -> gpRate / emblemLadder
      :120      threshold() 取最近下界      -> gradeLadder / emblemLadder
      :126-130  bossForDamage() 换形态      -> bossHp / bossHpIncrement
      :34       每日配额按 dayTermination  -> resetTime
    """
    ranks = sorted(rewards.get("gradeRewardList") or [],
                   key=lambda x: as_int(x.get("requiredGp")) or 0)
    emblems = sorted(rewards.get("emblemRewardList") or [],
                     key=lambda x: as_int(x.get("threshold")) or 0)
    return {
        "limitTurn": as_int(group.get("limitedTurn")),
        "dailyBattles": as_int(group.get("maxBattleCount")),
        "maxGoodCount": as_int(group.get("maxGoodCount")),
        "addGoodMp": as_int(group.get("addGoodMpNum")),
        "resetTime": as_int(group.get("dayTerminationTime")),
        "medalItemId": medal,
        "bossId": as_int(boss.get("bossId")),
        "bossName": text(boss.get("nameZh")) or text(boss.get("name")),
        "bossLevel": as_int(boss.get("level")),
        "bossHp": as_int(boss.get("maxHp")),
        "bossHpIncrement": as_int(increment),
        "bossAttribute": text(boss.get("attributeId")),
        "gpRate": as_int(boss.get("gpRate")),
        "requireMain": condition,
        "gradeLadder": [{"grade": text(x.get("grade")),
                         "gp": as_int(x.get("requiredGp"))} for x in ranks],
        "emblemLadder": [{"emblem": text(x.get("emblem")),
                          "damage": as_int(x.get("threshold"))} for x in emblems],
    }



def collect_group_battle(archive, col, meta):
    data = load(archive, "offline/data/group-battle-periods.json")
    if not data:
        return
    for row in data.get("periods") or []:
        event = row.get("event") or {}
        event_id = as_int(event.get("regularEventId"))
        if not event_id:
            continue
        key = "group-battle:%s" % event_id
        # 24 期里只有 2 期带 stageLists（多档位各 6 关），其余是单档或三关一期。
        # 有 difficultyList 就按它分档；没有时按战斗自身的 difficulty 值分组。
        stages = row.get("stageLists") or {}
        diffs = {as_int(d.get("difficultyId")): d for d in (row.get("difficultyList") or [])}
        boss_rows = (row.get("tables") or {}).get("questBattle") or {}
        quest_difficulty = {}
        for qid, qrow in boss_rows.items():
            quest_id = as_int((qrow or {}).get("questBattleId") or qid)
            if quest_id:
                quest_difficulty[quest_id] = as_int((qrow or {}).get("difficulty"))
        groups = []
        quest_group = {}
        if stages:
            for stage in sorted(stages, key=lambda x: int(x) if str(x).isdigit() else 0):
                info = diffs.get(as_int(stage)) or {}
                label = text(info.get("label")) or ("第%s档" % stage)
                groups.append({"key": "stage%s" % stage,
                               "label": label, "note": text(info.get("description"))})
                for item in stages[stage]:
                    boss = (item or {}).get("boss") or {}
                    quest_id = as_int(boss.get("questBattleId"))
                    if quest_id:
                        quest_group[quest_id] = (label, text(boss.get("name")),
                                                 boss.get("level"))
        elif diffs:
            for diff_id in sorted(diffs):
                info = diffs[diff_id]
                label = text(info.get("label")) or ("难度 %s" % diff_id)
                groups.append({"key": "diff%s" % diff_id, "label": label,
                               "note": text(info.get("description"))})
                boss = info.get("boss") or {}
                quest_id = as_int(boss.get("questBattleId"))
                if quest_id:
                    quest_group[quest_id] = (label, text(boss.get("name")), boss.get("level"))
        else:
            # 单档期：按战斗难度值分组，名字取本周期的 Boss 名
            boss = row.get("boss") or {}
            boss_name = text(boss.get("name")) or text(row.get("displayName"))
            for quest_id, value in sorted(quest_difficulty.items()):
                if len(quest_difficulty) > 1 and value:
                    label = "难度 %d" % value
                    groups.append({"key": "diff%s" % value, "label": label, "note": None})
                else:
                    label = None
                quest_group[quest_id] = (label, boss_name, None)
        col.event(key, family="group-battle", eventId=event_id,
                  name=text(row.get("displayName")) or text(event.get("name")),
                  start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                  basis="group-battle-periods.json")
        for group in groups:
            col.event(key, group=group)
        default_group = groups[0]["label"] if groups else None
        for qid, qrow in boss_rows.items():
            quest_id = as_int((qrow or {}).get("questBattleId") or qid)
            if not quest_id:
                continue
            section_id = as_int((qrow or {}).get("sectionId"))
            label, boss_name, level = quest_group.get(quest_id, (default_group, None, None))
            index = as_int((qrow or {}).get("sectionIndex"))
            if not boss_name and index:
                boss_name = "第%d战" % index
            # 同一期反复打同一个 Boss（同档 6 关共用），名字要带上档位与等级才唯一
            if boss_name and label:
                boss_name = "%s · %s" % (label, boss_name)
            if boss_name and level:
                boss_name = "%s Lv%s" % (boss_name, level)
            col.quest(key, quest_id, section=section_id, group=label, label=boss_name,
                      note=("Lv %s" % level) if level else None)
        for sid, srow in ((row.get("tables") or {}).get("section") or {}).items():
            section_id = as_int((srow or {}).get("sectionId") or sid)
            col.section(key, section_id,
                        label=text(meta.section(section_id).get("title")),
                        group=default_group)
        # 心魔战的战斗规则全部来自 offline/src/group-battle.js，界面要按游戏内的
        # 口径显示回合上限、每日场次、复活时间、GP 档位与 Boss HP 曲线。
        col.event(key, battle=heart_battle_params(
            event.get("regularEventGroupBattle") or {},
            row.get("boss") or {},
            row.get("rewards") or {},
            row.get("bossHpIncrement"),
            (event.get("regularEventCondition") or {}).get("parameter"),
            (event.get("regularEventGroupBattle") or {}).get("medalItemId")))



def collect_heart_standalone(archive, col, meta):
    """期 2036 / 2039：这两期不在 group-battle-periods.json 里。

    它们是两份独立数据（各自一条 policy），但游戏里照样能打：
      group-battle.js:24  config() 接受 'same-enemy-2036-local-v1'
      group-battle.js:22  config() 接受 'indexed-group-battle-2039-local-v1'
      group-battle-pages.js:12 enabled() 两者都算开启
    所以不能因为不在 periods 里就把它们当成不可玩。
    """
    # ---- 2036：目标体在 target.event / target.quest / target.section 下
    data = load(archive, "offline/data/group-battle-2036-same-enemy-inputs.json")
    if data:
        target = data.get("target") or {}
        event = target.get("event") or {}
        quest = target.get("quest") or {}
        section = target.get("section") or {}
        event_id = as_int(event.get("regularEventId"))
        if event_id:
            key = "group-battle:%s" % event_id
            coin = (target.get("coin") or {}).get("itemCode")
            group = event.get("regularEventGroupBattle") or {}
            col.event(key, family="group-battle", eventId=event_id,
                      name=text(event.get("name")),
                      start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                      basis="group-battle-2036-same-enemy-inputs.json")
            quest_id = as_int(quest.get("questBattleId"))
            section_id = as_int(section.get("sectionId") or quest.get("sectionId"))
            boss_name = text(section.get("title")) or text(event.get("name"))
            col.section(key, section_id, label=boss_name)
            col.quest(key, quest_id, section=section_id, label=boss_name,
                      note="特别篇")
            # 2036 没有 difficultyList，单档；Boss 数值取自它自己的 native
            col.event(key, battle=heart_battle_params(
                group,
                {"bossId": 41, "name": boss_name, "nameZh": boss_name,
                 "level": 1, "attributeId": "VOID", "maxHp": 200000,
                 "gpRate": 1700},
                data.get("localRewardBasis") or {}, 20000,
                (event.get("regularEventCondition") or {}).get("parameter"), coin))

    # ---- 2039：目标体就在顶层
    data = load(archive, "offline/data/group-battle-2039.json")
    if data:
        event = data.get("event") or {}
        event_id = as_int(event.get("regularEventId"))
        if event_id:
            key = "group-battle:%s" % event_id
            boss = data.get("boss") or {}
            group = event.get("regularEventGroupBattle") or {}
            tables = data.get("tables") or {}
            col.event(key, family="group-battle", eventId=event_id,
                      name=text(event.get("name")) or text(data.get("displayName")),
                      start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                      basis="group-battle-2039.json")
            default_group = None
            for sid, srow in (tables.get("section") or {}).items():
                section_id = as_int((srow or {}).get("sectionId") or sid)
                col.section(key, section_id, label=text((srow or {}).get("title")))
            for qid, qrow in (tables.get("questBattle") or {}).items():
                quest_id = as_int((qrow or {}).get("questBattleId") or qid)
                section_id = as_int((qrow or {}).get("sectionId"))
                label = text(boss.get("nameZh")) or text(boss.get("name")) \
                    or ("第%d战" % (as_int((qrow or {}).get("sectionIndex")) or 1))
                col.quest(key, quest_id, section=section_id, label=label,
                          note="特别篇")
            col.event(key, battle=heart_battle_params(
                group, boss, data.get("rewards") or {},
                data.get("bossHpIncrement"),
                (event.get("regularEventCondition") or {}).get("parameter"),
                group.get("medalItemId")))


def collect_daily_tower(archive, col, meta):
    data = load(archive, "offline/data/daily-tower-instances.json")
    if not data:
        return
    for row in data.get("events") or []:
        runtime = row.get("runtime") or {}
        event = runtime.get("event") or {}
        event_id = as_int(event.get("eventId"))
        if not event_id:
            continue
        key = "daily-tower:%s" % event_id
        col.event(key, family="daily-tower", eventId=event_id,
                  name=text(runtime.get("displayName")) or text(event.get("name")),
                  start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                  basis="daily-tower-instances.json")
        for _, label in DAILY_TYPES:
            col.event(key, group={"key": label, "label": label, "note": None})
        tables = row.get("tables") or {}
        section_rows = []
        for sid, srow in (tables.get("section") or {}).items():
            section_id = as_int((srow or {}).get("sectionId") or sid)
            if not section_id:
                continue
            parameter = text((srow or {}).get("parameter"))
            group = DAILY_LABELS.get(parameter)
            section_rows.append((section_id, group, as_int((srow or {}).get("genericIndex"))))
        counts = {}
        for section_id, group, index in section_rows:
            counts[group] = counts.get(group, 0) + 1
        seen = {}
        for section_id, group, index in sorted(
                section_rows, key=lambda x: (x[1] or "", x[2] or 0, x[0])):
            if group and counts.get(group, 0) == 1:
                label = group
            elif group:
                seen[group] = seen.get(group, 0) + 1
                label = "%s 第%d节" % (group, seen[group])
            else:
                label = None
            col.section(key, section_id, label=label, group=group,
                        note=meta.section(section_id).get("openDate", "")[:10] or None)
        quest_defs = row.get("quests") or {}
        for qid, record in quest_defs.items():
            quest_id = as_int(qid)
            scenario = ((record or {}).get("native") or {}).get("scenario") or {}
            quest_meta = meta.quest(quest_id)
            section_id = quest_meta.get("sectionId")
            group = None
            for section_id_, section_group, _ in section_rows:
                if section_id_ == section_id:
                    group = section_group
                    break
            extend = text(scenario.get("titleExtend"))
            extend = extend.replace("（离线重建）", "") if extend else None
            col.quest(key, quest_id, label=extend, group=group, section=section_id)


def collect_witch(archive, col, meta):
    data = load(archive, "offline/data/witch-instances.json")
    if not data:
        return
    groups = [("normal", "普通"), ("sub", "精英"), ("challenge", "挑战")]
    for row in data.get("events") or []:
        event_id = as_int(row.get("eventId"))
        if not event_id:
            continue
        key = "witch:%s" % event_id
        col.event(key, family="witch", eventId=event_id, name=text(row.get("name")),
                  start=norm(row.get("startAt")), end=norm(row.get("endAt")),
                  basis="witch-instances.json")
        for gkey, label in groups:
            col.event(key, group={"key": gkey, "label": label, "note": None})
        section_ids = [as_int(x) for x in (row.get("sectionIds") or [])]
        local = row.get("localConfig") or {}
        sizes = [as_int(local.get("normalQuestCount")),
                 as_int(local.get("subQuestCount")),
                 as_int(local.get("challengeQuestCount"))]
        order = 0
        for position, section_id in enumerate(section_ids):
            if not section_id:
                continue
            size = sizes[position] if position < len(sizes) else None
            group = groups[position][1] if position < len(groups) else None
            col.section(key, section_id, label=group, group=group,
                        note=("%d 关" % size) if size else None)
            quest_ids = meta.quests_of(section_id)
            for index, quest_id in enumerate(quest_ids, start=1):
                # 三节各有一批「第N战」，所以战号带上关卡类型
                col.quest(key, quest_id, group=group, section=section_id,
                          label="%s 第%d战" % (group, index) if group else "第%d战" % index)
        for qid in row.get("questIds") or []:
            col.quest(key, as_int(qid))


def collect_event_tower(archive, col, meta):
    data = load(archive, "offline/data/event-tower-1035.json")
    if not data:
        return
    for row in data.get("events") or []:
        event = row.get("event") or {}
        event_id = as_int(event.get("eventId"))
        if not event_id:
            continue
        key = "tower:%s" % event_id
        col.event(key, family="tower", eventId=event_id,
                  name=text(row.get("displayName")) or text(event.get("name")),
                  start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                  basis="event-tower-1035.json")
        sections = row.get("sections") or []
        if isinstance(sections, dict):
            sections = list(sections.values())
        for item in sections:
            section_id = as_int((item or {}).get("sectionId") if isinstance(item, dict) else item)
            if not section_id:
                continue
            label = text(meta.section(section_id).get("title"))
            col.event(key, group={"key": "main", "label": label or "关卡", "note": None})
            col.section(key, section_id, label=label, group=label or "关卡")
        quests = row.get("quests") or []
        if isinstance(quests, dict):
            quests = list(quests.values())
        for item in quests:
            if not isinstance(item, dict):
                continue
            quest_id = as_int(item.get("questBattleId"))
            section_id = as_int(item.get("sectionId"))
            index = as_int(item.get("sectionIndex"))
            group = text(meta.section(section_id).get("title")) or "关卡"
            label = ("第%d关" % index) if index else None
            col.quest(key, quest_id, label=label, group=group, section=section_id)


def collect_training(archive, col, meta):
    data = load(archive, "offline/data/event-training-periods.json")
    if not data:
        data = load(archive, "offline/data/event-training.json")
    if not data:
        return
    for row in data.get("events") or []:
        event = row.get("event") or {}
        event_id = as_int(event.get("eventId"))
        if not event_id:
            continue
        key = "training:%s" % event_id
        col.event(key, family="training", eventId=event_id,
                  name=text(row.get("displayName")) or text(event.get("name")),
                  start=norm(event.get("startAt")), end=norm(event.get("endAt")),
                  basis="event-training-periods.json")
        for _, label in TRAINING_TYPES:
            col.event(key, group={"key": label, "label": label, "note": None})
        sections = row.get("sections") or []
        if isinstance(sections, dict):
            sections = list(sections.values())
        for item in sections:
            if not isinstance(item, dict):
                continue
            section_id = as_int(item.get("sectionId"))
            parameter = text(item.get("parameter"))
            group = TRAINING_LABELS.get(parameter)
            label = text(item.get("title")) or ""
            if label.startswith("御魂的特训 "):
                label = label[len("御魂的特训 "):]
            label = label.strip("<>")
            col.section(key, section_id, label=label or group, group=group)
        quests = row.get("quests") or []
        if isinstance(quests, dict):
            quests = list(quests.values())
        for item in quests:
            if not isinstance(item, dict):
                continue
            quest_id = as_int(item.get("questBattleId"))
            section_id = as_int(item.get("sectionId"))
            group = None
            for section in sections:
                if as_int((section or {}).get("sectionId")) == section_id:
                    group = TRAINING_LABELS.get(text((section or {}).get("parameter")))
                    break
            col.quest(key, quest_id, label=text(item.get("title")), group=group,
                      section=section_id)


def collect_puella(archive, col, meta):
    data = load(archive, "offline/data/puella-pillar.json")
    if not data:
        return
    registry = data.get("registry") or {}
    section_ids = [as_int(x) for x in (registry.get("sectionIds") or [])]
    quest_ids = [as_int(x) for x in (registry.get("questIds") or [])]
    if not (section_ids or quest_ids):
        return
    event_id = as_int(registry.get("eventId"))
    key = "puella-pillar:%s" % (event_id or "0")
    chapter_id = as_int(registry.get("chapterId"))
    label = None
    start = end = None
    if chapter_id:
        chapter = (data.get("tables") or {}).get("chapter") or {}
        label = text((chapter.get(str(chapter_id)) or {}).get("title"))
    section_title = text(meta.section(section_ids[0]).get("title")) if section_ids else None
    if section_ids:
        start = (meta.section(section_ids[0]).get("openDate") or "")[:10] or None
    label = label or section_title or "主线"
    col.event(key, family="puella-pillar", eventId=event_id,
              name=label, start=start, end=end, basis="puella-pillar.json")
    col.event(key, group={"key": "main", "label": label, "note": None})
    for order, section_id in enumerate(sorted(section_ids), start=1):
        title = text(meta.section(section_id).get("title")) or label
        # 两节标题都是「Pillar of Tomorrow」，用话号区分
        section_label = "%s（第%d话）" % (title, order) if len(section_ids) > 1 else title
        col.section(key, section_id, label=section_label, group=label)
    quest_defs = data.get("quests") or {}
    for quest_id in quest_ids:
        scenario = ((quest_defs.get(str(quest_id)) or {}).get("native") or {}).get("scenario") or {}
        index = meta.quest(quest_id).get("sectionIndex")
        base = text(scenario.get("titleExtend"))
        # 游戏把同一话的 7 关都标成「第8章 1話」，补上关序才分得清
        quest_label = ("%s 第%d战" % (base, index)) if base and index else base
        col.quest(key, quest_id, group=label, label=quest_label,
                  section=meta.quest(quest_id).get("sectionId"))
    for story_id in sorted((data.get("storyRules") or {}).keys()):
        col.event(key, adventures=[story_id])


def collect_arena(archive, col, meta):
    data = load(archive, "offline/data/local-arena-ranking-periods.json")
    if not data:
        return
    for row in data.get("periods") or []:
        event_id = as_int(row.get("eventId")) or as_int(row.get("originalIdProven"))
        if not event_id:
            continue
        col.event("arena:%s" % event_id, family="arena", eventId=event_id,
                  name=text(row.get("name")),
                  start=norm(row.get("startAt")), end=norm(row.get("endAt")),
                  basis="local-arena-ranking-periods.json",
                  adventures=[x for x in (row.get("startStoryId"),) if x])


EXTERMINATION_FILES = (
    "offline/data/extermination.json",
    "offline/data/extermination-2009.json",
    "offline/data/extermination-2011.json",
    "offline/data/extermination-2016.json",
    "offline/data/extermination-2020.json",
    "offline/data/extermination-2024.json",
)


def collect_extermination(archive, col, meta):
    """歼灭战：每期 5 档（EASY / NORMAL / HARD / CHALLENGE / EX CHALLENGE），各 5 关。"""
    for filename in EXTERMINATION_FILES:
        data = load(archive, filename)
        if not data:
            continue
        rows = data.get("events") or []
        if not rows and isinstance(data.get("event"), dict):
            rows = [data["event"]]
        for row in rows:
            event_id = as_int(row.get("regularEventId"))
            if not event_id:
                continue
            key = "extermination:%s" % event_id
            col.event(key, family="extermination", eventId=event_id,
                      name=text(row.get("name")), start=norm(row.get("startAt")),
                      end=norm(row.get("endAt")), basis=filename)
            config = row.get("regularEventExtermination") or {}
            quests = {}
            for qid, qrow in ((data.get("tables") or {}).get("questBattle") or {}).items():
                quest_id = as_int((qrow or {}).get("questBattleId") or qid)
                if quest_id:
                    quests[quest_id] = qrow or {}
            for difficulty in config.get("difficultyList") or []:
                label = text(difficulty.get("name")) or ("难度 %s" % difficulty.get("difficultyId"))
                section_id = as_int(difficulty.get("sectionId"))
                col.event(key, group={"key": "diff%s" % difficulty.get("difficultyId"),
                                      "label": label,
                                      "note": text(difficulty.get("clearRewardCodes"))})
                if section_id:
                    col.section(key, section_id, label=label, group=label)
                for quest_id, qrow in quests.items():
                    if as_int(qrow.get("sectionId")) != section_id:
                        continue
                    index = as_int(qrow.get("sectionIndex"))
                    # 五档各 5 关，档内序号会重名，所以关号带上档位名
                    col.quest(key, quest_id, group=label, section=section_id,
                              label=("%s 第%d关" % (label, index)) if index else label)


def collect_simple_groups(archive, col, meta, family, filename):
    """博物馆 / scene0：完成状态落在挑战表，但博物馆还有 5 个 REG_ACC 小节要显示。"""
    data = load(archive, filename)
    if not data:
        return
    groups = data.get("groups") or []
    rows = groups.values() if isinstance(groups, dict) else groups
    challenges = data.get("challenges") or {}
    if isinstance(challenges, list):
        challenges = {str(row.get("id")): row for row in challenges if isinstance(row, dict)}
    for group in rows:
        if not isinstance(group, dict):
            continue
        event_id = as_int(group.get("regularEventId") or group.get("eventId") or group.get("id"))
        if not event_id:
            continue
        key = "%s:%s" % (family, event_id)
        col.event(key, family=family, eventId=event_id,
                  name=text(group.get("name")),
                  start=norm(group.get("startAt")),
                  end=norm(group.get("closeAt") or group.get("endAt")),
                  basis=filename)
        own = [row for row in challenges.values()
               if as_int(row.get("groupId")) in (event_id, as_int(group.get("id")))]
        own.sort(key=lambda row: as_int(row.get("sortKey")) or 0)
        if own:
            col.event(key, group={"key": "mission", "label": "活动任务",
                                  "note": "%d 条" % len(own)})
            for row in own:
                challenge_id = as_int(row.get("id"))
                # parameter 指向活动关卡本身的 questBattleId，用它把任务挂到那一层
                layer = as_int(row.get("parameter"))
                col.challenge(key, challenge_id, label=text(row.get("displayName")),
                              group="活动任务",
                              note=("%s × %s" % (row.get("bean"), row.get("count")))
                                   if row.get("bean") else None,
                              quest=layer, target=as_int(row.get("count")))
        # 博物馆的层数就是 REG_ACC 那几节「記憶」关卡。5 个角色各 25 层，但层号是
        # 全局连续的 1..125——官方任务名给出了证据（201701 在第 2 节第 5 关，叫
        # 「通关第 30 层」），所以按 (节序-1)*每节层数 + sectionIndex 编号。
        if family == "museum":
            quest_layer = {}
            for row in own:
                layer = as_int(row.get("parameter"))
                if layer:
                    quest_layer[layer] = text(row.get("displayName"))
            by_section = {}
            for quest_id in quest_layer:
                section_id = meta.quest(quest_id).get("sectionId")
                if section_id:
                    by_section.setdefault(as_int(section_id), []).append(quest_id)
            section_ids = sorted(by_section)
            per_section = max((len(meta.quests_of(sid)) for sid in section_ids), default=0)
            col.event(key, group={"key": "layer", "label": "记忆关卡",
                                  "note": "%d 层" % (per_section * len(section_ids))})
            for order, section_id in enumerate(section_ids):
                section_quests = meta.quests_of(section_id)
                base = order * per_section
                col.section(key, section_id,
                            label=text(meta.section(section_id).get("title")) or "记忆关卡",
                            group="记忆关卡",
                            note="第%d–%d层" % (base + 1, base + len(section_quests)))
                for quest_id in section_quests:
                    index = meta.quest(quest_id).get("sectionIndex")
                    col.quest(key, quest_id, section=section_id, group="记忆关卡",
                              label=("第%d层" % (base + index)) if index else None,
                              note=quest_layer.get(quest_id))


def collect_walpurgis(archive, col, meta):
    data = load(archive, "offline/data/walpurgis.json")
    if not data:
        return
    event = data.get("event") or {}
    event_id = as_int(event.get("eventId"))
    key = "walpurgis:%s" % (event_id or "0")
    col.event(key, family="walpurgis", eventId=event_id,
              name=text(event.get("name")),
              start=norm(event.get("startAt")), end=norm(event.get("endAt")),
              basis="walpurgis.json")
    sections = (data.get("tables") or {}).get("section") or {}
    for sid, srow in sections.items():
        section_id = as_int((srow or {}).get("sectionId") or sid)
        label = text(meta.section(section_id).get("title"))
        col.event(key, group={"key": "main", "label": label or "关卡", "note": None})
        col.section(key, section_id, label=label, group=label or "关卡")
    group = None
    for section in sections.values():
        parameter = text((section or {}).get("title"))
        if parameter:
            group = parameter
            break
    for index, quest_id in enumerate(data.get("questIds") or [], start=1):
        label = ("%s 第%d战" % (group, index)) if group else ("第%d战" % index)
        col.quest(key, as_int(quest_id), label=label, group=group,
                  section=meta.quest(as_int(quest_id)).get("sectionId"))


def collect_side_story(archive, col, meta):
    data = load(archive, "offline/data/side-story.json")
    if not data:
        return
    by_event = {}
    for sid, srow in ((data.get("tables") or {}).get("section") or {}).items():
        event_id = as_int((srow or {}).get("eventId"))
        if event_id:
            by_event.setdefault(event_id, []).append(as_int((srow or {}).get("sectionId") or sid))
    for event_id, sections in by_event.items():
        key = "side-story:%s" % event_id
        col.event(key, family="side-story", eventId=event_id, basis="side-story.json")
        for section_id in sorted(x for x in sections if x):
            col.section(key, section_id, label=text(meta.section(section_id).get("title")))


def collect_login_story(archive, col, meta):
    """登录剧情：一批登录奖励活动，进度记在 userQuestAdventureList。

    游戏侧见 offline/src/login-stories.js：
      :40  rows()    读 userQuestAdventureList，按 adventureId 判「看过没」
      :73  register 写 {userId, adventureId, createdAt, skipped}
    数据侧见 offline/data/login-stories.json：43 个 campaign、223 条剧情。
    每条剧情就是一个 adventureId，没有小节也没有战斗，进度面就是这些 ID。
    """
    data = load(archive, "offline/data/login-stories.json")
    if not data:
        return
    for campaign in data.get("campaigns") or []:
        campaign_id = as_int(campaign.get("campaignId"))
        if not campaign_id:
            continue
        key = "login-story:%s" % campaign_id
        story_ids = [text(x) for x in (campaign.get("storyIds") or []) if text(x)]
        col.event(key, family="login-story", eventId=campaign_id,
                  name=text(campaign.get("title")),
                  start=norm(campaign.get("startAt")),
                  end=norm(campaign.get("endAt")),
                  basis="login-stories.json")
        col.event(key, adventures=story_ids)
        labels = {}
        for index, story_id in enumerate(story_ids, 1):
            labels[story_id] = "第 %d 话" % index
        col.event(key, storyTitles=labels)


def main(argv=None):
    parser = argparse.ArgumentParser(description="构建活动目录")
    parser.add_argument("--source", required=True, help="1.7.4 源码 zip")
    parser.add_argument("--quest-meta",
                        default=os.path.join(ROOT, "data", "quest-meta.json"),
                        help="MCATBIN1 导出的小节 / 战斗元数据")
    parser.add_argument("--out", default=os.path.join(ROOT, "data", "event-catalog.json"))
    args = parser.parse_args(argv)

    meta = Meta({})
    if os.path.isfile(args.quest_meta):
        with open(args.quest_meta, encoding="utf-8") as handle:
            meta = Meta(json.load(handle))
    else:
        print("警告：缺少 %s，难度与部分名字不可用" % args.quest_meta)

    col = Collector(meta)
    with zipfile.ZipFile(args.source) as archive:
        collect_branch(archive, col, meta)
        collect_group_battle(archive, col, meta)
        collect_heart_standalone(archive, col, meta)
        collect_daily_tower(archive, col, meta)
        collect_witch(archive, col, meta)
        collect_event_tower(archive, col, meta)
        collect_training(archive, col, meta)
        collect_puella(archive, col, meta)
        collect_arena(archive, col, meta)
        collect_extermination(archive, col, meta)
        collect_simple_groups(archive, col, meta, "museum", "offline/data/museum-missions.json")
        collect_simple_groups(archive, col, meta, "scene0", "offline/data/scene0-missions.json")
        collect_side_story(archive, col, meta)
        collect_walpurgis(archive, col, meta)
        collect_login_story(archive, col, meta)

    events = col.finish()
    payload = {
        "events": events,
        "keys": [row["key"] for row in events],
        "counts": {"events": len(events),
                   "sections": len({s["id"] for r in events for s in r["sections"]}),
                   "quests": len({q["id"] for r in events for q in r["quests"]}),
                   "groups": len({(r["key"], g["label"]) for r in events for g in r["groups"]})},
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))

    by_family = {}
    for row in events:
        by_family.setdefault(row["family"], []).append(row)
    print("活动 %d 条，小节 %d / 战斗 %d / 分组 %d，体积 %.1f KB" % (
        len(events), payload["counts"]["sections"], payload["counts"]["quests"],
        payload["counts"]["groups"], os.path.getsize(args.out) / 1024.0))
    for family, rows in sorted(by_family.items()):
        unnamed = sum(1 for r in rows if not r.get("name"))
        print("   %-16s %3d 个活动（%d 个无名字）" % (family, len(rows), unnamed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
