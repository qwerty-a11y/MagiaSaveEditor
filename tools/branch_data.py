"""分支活动数据构建：从 eventBranchEvents 整理剧情树。"""


def load_scenario_texts(scenario_dir, story_ids, id_of):
    """取每个 storyId 的选项文本。取不到就跳过，不猜文本。

    storyId 形如 503201-8。这里一次扫目录建索引，不依赖分片规律
    （scenario_N 的分配规则会随版本变）。
    """
    import json
    import os
    out = {}
    if not scenario_dir or not os.path.isdir(scenario_dir) or not story_ids:
        return out
    index = {}
    for sub in os.listdir(scenario_dir):
        folder = os.path.join(scenario_dir, sub)
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.endswith(".json"):
                index.setdefault(name[:-5], os.path.join(folder, name))
    for story_id in story_ids:
        path = index.get(str(story_id))
        if not path:
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (ValueError, OSError):
            continue
        groups = data.get("story") or {}
        seen = []
        for items in groups.values():
            for item in items:
                for choice in item.get("select") or []:
                    alt = id_of(choice.get("alternativeId"))
                    text = choice.get("textSelect")
                    if alt is None or not text:
                        continue
                    row = {"alternativeId": alt, "text": text,
                           "group": choice.get("group")}
                    if row not in seen:
                        seen.append(row)
        if seen:
            out[str(story_id)] = seen
    return out


def build_branch_section(root, scenario_dir, id_of, section_titles=None):
    """eventBranchEvents -> 剧情树需要的形状。

    只有这一族同时具备节点坐标与连线目标，能画成树。
    一个 point 的门控有三种：quest / itemId+quantity / alternative，
    再加 operand: AND 或 OR。
    """
    events = root.get("eventBranchEvents") or {}
    titles = {}
    names = {}
    collection = (root.get("storyCollection") or {}).get("eventStoryList") or []
    for entry in collection:
        # 活动名：eventBranchEvents 里没有 displayName 的，从这里补
        entry_id = id_of(entry.get("eventId"))
        if entry_id is not None and entry.get("eventName"):
            names[entry_id] = entry.get("eventName")
        for row in entry.get("storyList") or []:
            for sid in str(row.get("storyIds") or "").split(","):
                sid = sid.strip()
                if sid:
                    titles[sid] = row.get("storyTitle")

    wanted = set()
    for event in events.values():
        for point in (event.get("points") or {}).values():
            story_id = (point.get("endStoryJson") or {}).get("storyId")
            if story_id:
                wanted.add(story_id)
    texts = load_scenario_texts(scenario_dir, wanted, id_of)

    out = {}
    for event_id, event in events.items():
        eid = id_of(event_id)
        if eid is None:
            continue
        points = {}
        for key, point in (event.get("points") or {}).items():
            quest_id = id_of(key)
            node = point.get("point") or {}
            if quest_id is None:
                continue
            requires = []
            for item in point.get("requires") or []:
                if "quest" in item:
                    requires.append({"kind": "quest",
                                     "id": id_of(item.get("quest"))})
                elif "itemId" in item:
                    requires.append({"kind": "item",
                                     "id": item.get("itemId"),
                                     "quantity": id_of(item.get("quantity"))})
                elif "alternative" in item:
                    requires.append({"kind": "alternative",
                                     "id": id_of(item.get("alternative"))})
            story_id = (point.get("endStoryJson") or {}).get("storyId")
            choices = texts.get(str(story_id))
            if not choices:
                branch_data = (point.get("endStoryJson") or {}).get("branchData") or []
                choices = []
                for entry in branch_data:
                    alt = id_of(entry.get("alternativeId"))
                    if alt is not None:
                        choices.append({"alternativeId": alt, "text": None,
                                        "group": None})
            replay = point.get("replay") or {}
            points[str(quest_id)] = {
                "questBattleId": quest_id,
                "pointId": id_of(node.get("pointId")),
                "partNo": id_of(node.get("eventPartNo")),
                "charaId": id_of(node.get("charaId")),
                "title": node.get("title"),
                "x": id_of(node.get("pointX")),
                "y": id_of(node.get("pointY")),
                "branch": bool(node.get("branch")),
                "hidden": bool(node.get("hidden")),
                "initialStatus": node.get("initialStatus"),
                "connects": [id_of(node.get("connectPointId%d" % i))
                             for i in (1, 2, 3)
                             if id_of(node.get("connectPointId%d" % i)) is not None],
                "operand": point.get("operand"),
                "requires": requires,
                "choices": choices,
                "storyId": story_id,
                "sectionTitle": (section_titles or {}).get(str(quest_id)),
                "storyTitle": titles.get(str(story_id)),
                "conditionTexts": (list(node.get("firstOpenConditionList") or [])
                                   + list(node.get("secondOpenConditionList") or [])),
                "replay": ({"itemId": replay.get("itemId"),
                            "quantity": id_of(replay.get("quantity"))}
                           if replay else None),
            }
        parts = []
        for part in event.get("parts") or []:
            parts.append({
                "partNo": id_of(part.get("eventPartNo")),
                "name": part.get("name"),
                "count": id_of(part.get("questBattleCount")),
                "itemId": part.get("itemId"),
            })
        # 活动道具：分部门票 + 重打消耗的角色碎片。去重后带名称与图标，
        # 界面直接显示中文名和贴图，不要甩 ID。
        items = {}
        for part in parts:
            item_id = part.get("itemId")
            if item_id:
                items[item_id] = {"itemId": item_id, "use": "part",
                                  "label": part.get("name"),
                                  "quantity": part.get("count")}
        for point in points.values():
            replay = point.get("replay") or {}
            item_id = replay.get("itemId")
            if item_id:
                items.setdefault(item_id, {"itemId": item_id, "use": "replay",
                                           "label": None,
                                           "quantity": replay.get("quantity")})
        event_row = event.get("event") or {}
        out[str(eid)] = {
            "eventId": eid,
            "name": event.get("displayName") or names.get(eid),
            "startAt": event_row.get("startAt"),
            "endAt": event_row.get("endAt"),
            "startStoryId": event_row.get("startStoryId"),
            "parts": parts,
            "items": sorted(items.values(), key=lambda x: x["itemId"]),
            "points": points,
        }
    return out
