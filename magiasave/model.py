"""存档语义层：视图、结构化编辑、只读字段保护。

原则（与需求一一对应）：
  1. 不支持的字段一律不动：每次提交前对编辑前后做路径级 diff，任何不在白名单内的变化都会回滚并报错。
  2. 角色数据按 userCharaList.userCardId → userCardList.id 关联（此前的 id 键错误会导致卡片信息全空）。
  3. 卡片 / 记忆结晶的 attack/defense/hp 只读，由等级与突破经 growth 模块按游戏公式推算。
  4. 记忆结晶可从已实装列表自由添加，数值同样走 growth 推算。
"""

import copy
import datetime
import json
import os
import re
import time
import uuid

from . import growth, jsjson, paths, protocol, slot
from .catalog import STATUS_META, Catalog
from .errors import ValidationError
from .chaptergraph import ChapterGraph
from .store import StateStore
from .boards import build_boards
from .boards.progress import ProgressBoard
from .masters import Masters

_DATA_DIR = paths.data_dir()

class _DictRow:
    """给活动 op 用的薄包装：让 row[k] = v / row.get(k) 继续可用。

    活动族太多、字段差异太大，单独抽象收益不高（用的地方也少），
    所以这里只做最小兼容，真正的状态仍落在进度板块的表里。
    """

    __slots__ = ("_data",)

    def __init__(self, data):
        self._data = data if data is not None else {}

    def get(self, key, default=None):
        return self._data.get(key, default)

    def __getitem__(self, key):
        return self._data[key]

    def __setitem__(self, key, value):
        self._data[key] = value

    def __contains__(self, key):
        return key in self._data

    def raw(self):
        return self._data


PROTECTED_PATHS = (
    "state.user.id",
    "state.gameUser.userId",
    "state.user.userId",
    "state.user.loginName",
)

# 允许被编辑器改动的路径（其余一律视为"不支持"，不得变化）
_ALLOWED_PATTERNS = [
    r"^state\.gameUser\.(riche|level|exp|totalExpForCurrentLevel|totalExpForNextLevel|cardCapacity)$",
    r"^state\.userItemList(\[\d+\])?(\.(quantity|total))?$",
    r"^state\.userStatusList(\[\d+\])?(\.(point|checkedAt))?$",
    r"^state\.userCardList\[\d+\]\.(cardId|level|experience|magiaLevel|revision|attack|defense|hp|displayCardId|enabled|customized1|customized2|customized3|customized4|customized5|customized6)$",
    r"^state\.userCardList$",
    r"^state\.userCardList\[\d+\]$",
    r"^state\.userCharaList$",
    # 升星 / 降星要改写 userCharaList.userCardId（指向当前那张卡）
    r"^state[.]userCharaList\[\d+\][.]userCardId$",
    r"^state\.userCharaEnhancementCellList$",
    r"^state\.userCharaList\[\d+\]\.(lbItemNum|bondsTotalPt|live2dId|emotionSkillList|emotionSkillIds)$",
    r"^state\.userCharaList\[\d+\]\.(addendHp|addendAttack|addendDefense|addendAccelBonus|addendBlastBonus|addendChargeBonus)$",
    r"^state\.userCharaList\[\d+\]\.(lbItemNum|bondsTotalPt|live2dId|emotionSkillList)$",
    r"^state\.userCharaAtbEnhancementCellList$",
    r"^state\.userLive2dList(\[\d+\])?$",
    r"^state\.userFormationSheetList$",
    r"^state\.userDeckList(\[\d+\])?(\.(userCardId\d|questEpisodeUserCardId|userPieceId\d+|questPositionId\d|formationSheetId|questPositionHelper))?$",
    r"^state\.userDoppelList(\[\d+\])?$",
    r"^state\.userTotalForces(\.totalForces)?$",
    r"^state\.userArenaBattle\.(freeRankArenaPoint|rankingArenaPoint|currentRankingTotalBattleCount|currentRankMatchTotalBattleCount|currentFreeRankClassType|createdAt)$",
    r"^state\.gameUser\.(freeRankArenaPoint|rankingArenaPoint|numberOfFreeRankConsecutiveWins|numberOfFreeRankTotalWins|remainBattleCountOfRanking|remainReloadCountOfRanking|eventArenaMissionPoint|numberOfEventArenaMissionConsecutiveWins)$",
    r"^state\.userPieceList(\[\d+\])?(\.(level|experience|lbCount|attack|defense|hp|protect|archive))?$",
    # 整行级的放行：章节推导会为「章节入口」补建小节行、为未收录关卡补建战斗行，
    # 这些行是规则的产物而不是玩家乱写，所以整行可增删。
    r"^state\.userSectionList$",
    r"^state\.userQuestBattleList$",
    # canPlay 单独整行放行：推导过程要写它，而推导与外部写入走同一条 diff 通道，
    # 只能靠这条区分（外部写入已经在 _op_* 里被 canplay_derived 拒绝）。
    r"^state\.userSectionList\[\d+\]\.canPlay$",
    # 分支活动的选择状态。在 profile 顶层而不在 state 里。
    # 只放行 alternatives 一条路径：pending / lastAlternative 是游戏内部事务
    # 状态，编辑器不碰——改了会破坏选择重试的幂等语义。
    r"^eventBranchState(\.\d+)?(\.alternatives(\.\d+)?)?$",
    r"^state\.userSectionList\[\d+\]\.(sectionId|userId|createdAt|cleared|clearedAt)$",
    r"^state\.userQuestBattleList\[\d+\]\.(questBattleId|userId|createdAt|cleared|clearCount|rewardDone|maxDamage|firstClearedAt|lastClearedAt|missionStatus1|missionStatus2|missionStatus3)$",
    r"^state\.userChapterList(\[\d+\]\.(chapterId|cleared|canPlay|clearedAt|userId|createdAt))?$",
    r"^state\.userChapterList$",
    r"^battleSession$",
    r"^battleReceipts$",
    r"^state\.gameUser\.userQuestBattleResultId$",
    r"^state\.userGiftList(\[\d+\])?(\.(quantity|total))?$",
    r"^state\.user(Daily|Limited|Total|Doppel)ChallengeList\[\d+\]\.(clearedCount|clearedAt|count|receivedAt)$",
    r"^state\.user(Daily|Limited|Total|Doppel)ChallengeList$",
    r"^state\.userGachaKindList\[\d+\]\.(totalCount|dailyCount|weeklyCount|monthlyCount)$",
    r"^state\.userGachaGroupList\[\d+\]\.(count|paid|totalCount|dailyCount|weeklyCount|monthlyCount)$",
    # 心魔战（GROUPBATTLE）的本地组记录。引擎在 profile.groupBattle / groupBattleStates
    # 两处各存一份，全部字段由游戏自己维护；编辑器只碰玩家可见的进度量，
    # 不碰 quotaDay / receipts / history —— 那两个是幂等事务凭证，改了会破坏重放。
    # 登录剧情的进度就是 userQuestAdventureList 的行（在=看过，不在=没看过），
    # 所以这一族需要整表可写。行形状固定 {userId, adventureId, createdAt, skipped}，
    # 只由 _op_event_adventureSet 写入。
    r"^state\.userQuestAdventureList$",
    r"^groupBattle(\.(eventId|dailyDamage))?$",
    r"^groupBattle\.member\.(grade|totalGp|totalDamage|lastDamage|maxDamage|maxDailyDamage"
    r"|maxEmblem|remainBattleCount|takeOverMp|takeOverChargeCount|totalBattleCount"
    r"|maxUseMagiaCount|maxUseDoppelCount|difficultyId|deckType)$",
    r"^groupBattleStates(\.\d+)?(\.(eventId|dailyDamage))?$",
    r"^groupBattleStates\.\d+\.member\.(grade|totalGp|totalDamage|lastDamage|maxDamage"
    r"|maxDailyDamage|maxEmblem|remainBattleCount|takeOverMp|takeOverChargeCount"
    r"|totalBattleCount|maxUseMagiaCount|maxUseDoppelCount|difficultyId|deckType)$",
]
_ALLOWED_RE = [re.compile(pattern) for pattern in _ALLOWED_PATTERNS]

# 默认只读（完全不被任何操作触达）的集合，用于界面明示
READONLY_COLLECTIONS = (
    "userQuestBattleResultList",
"userPieceSetList", "userPieceStorageList",
    "userPieceArchiveList", "userPieceCollectionList",
    "userTitleList", "userDoppelChallengeList",
    "userPatrolList", "userArenaBattle", "archivedFriendRelations",
)

# 任务达成状态的真实值域（取自存档 userQuestBattleList.missionStatus1..3）：
#   CLEARED    已达成
#   NON_CLEAR  未达成
#   NONE       该任务没有这一条条件 / 未开放
MISSION_CLEARED = "CLEARED"
MISSION_NOT_CLEAR = "NON_CLEAR"
MISSION_NONE = "NONE"
MISSION_STATES = (MISSION_CLEARED, MISSION_NOT_CLEAR, MISSION_NONE)

GIFT_GROUPS = [
    (100, 199, "宝玉（属性觉醒）"),
    (200, 299, "书（魔力强化）"),
    (300, 399, "魔女素材·上"),
    (400, 499, "魔女素材·中"),
    (500, 509, "魔女素材·下"),
    (550, 559, "彩虹与特殊素材"),
    (600, 699, "活动 / 角色专用素材"),
    (800, 899, "感情碎片（精神力强化）"),
    (900, 999, "其他素材"),
]


def _segments(path):
    return path.split(".")


def allowed_path(path):
    for regex in _ALLOWED_RE:
        if regex.match(path):
            return True
    return False


def parse_path(path):
    """a.b[itemId=YELL].c → [(kind, ...), ...]"""
    if not path:
        return []
    segments = []
    pos = 0
    pattern = re.compile(r"([^.\[\]]+)|\[(\d+|-?\d+|[A-Za-z0-9_]+=[^\]]+)\]")
    while pos < len(path):
        match = pattern.match(path, pos)
        if not match:
            raise ValidationError("路径无法解析: %s" % path, code="invalid_path")
        key, bracket = match.group(1), match.group(2)
        if key:
            segments.append(("key", key))
        elif "=" in bracket:
            field, value = bracket.split("=", 1)
            segments.append(("match", field, value))
        else:
            segments.append(("index", int(bracket)))
        pos = match.end()
        if pos < len(path) and path[pos] == ".":
            pos += 1
    return segments


def get_value(root, path):
    node = root
    for segment in parse_path(path):
        if segment[0] == "key":
            if not isinstance(node, dict) or segment[1] not in node:
                raise ValidationError("路径不存在: %s" % path, code="path_missing")
            node = node[segment[1]]
        elif segment[0] == "index":
            if not isinstance(node, list):
                raise ValidationError("路径不是数组: %s" % path, code="path_missing")
            try:
                node = node[segment[1]]
            except IndexError:
                raise ValidationError("下标越界: %s" % path, code="path_missing")
        else:
            node = _find(node, segment[1], segment[2], path)
    return node


def _find(rows, field, expected, path="?"):
    if not isinstance(rows, list):
        raise ValidationError("路径不是数组: %s" % path, code="path_missing")
    hits = [row for row in rows if isinstance(row, dict) and str(row.get(field)) == str(expected)]
    if not hits:
        raise ValidationError("路径不存在（%s=%s）: %s" % (field, expected, path), code="path_missing")
    if len(hits) > 1:
        raise ValidationError("路径命中 %d 行（%s=%s）" % (len(hits), field, expected), code="path_ambiguous")
    return hits[0]


def set_value(root, path, value):
    segments = parse_path(path)
    if not segments:
        raise ValidationError("空路径", code="invalid_path")
    node = root
    for segment in segments[:-1]:
        if segment[0] == "key":
            if not isinstance(node, dict) or segment[1] not in node:
                raise ValidationError("路径不存在: %s" % path, code="path_missing")
            node = node[segment[1]]
        elif segment[0] == "index":
            node = node[segment[1]]
        else:
            node = _find(node, segment[1], segment[2], path)
    tail = segments[-1]
    if tail[0] == "key":
        node[tail[1]] = value
    elif tail[0] == "index":
        node[tail[1]] = value
    else:
        _find(node, tail[1], tail[2], path)[tail[1]] = value
    return value


def diff_paths(before, after, prefix="", out=None):
    """列出两棵树之间发生变化的路径（用于「不支持的字段绝不变化」断言）。"""
    if out is None:
        out = []
    if type(before) is not type(after) and not (isinstance(before, (int, float)) and isinstance(after, (int, float))):
        out.append(prefix or "$")
        return out
    if isinstance(before, dict):
        for key in before:
            child = "%s.%s" % (prefix, key) if prefix else key
            if key not in after:
                out.append(child)
            else:
                diff_paths(before[key], after[key], child, out)
        for key in after:
            if key not in before:
                child = "%s.%s" % (prefix, key) if prefix else key
                out.append(child)
        return out
    if isinstance(before, list):
        if len(before) != len(after):
            out.append(prefix or "$")
            return out
        for index in range(len(before)):
            diff_paths(before[index], after[index], "%s[%d]" % (prefix, index), out)
        return out
    if before != after:
        out.append(prefix or "$")
    return out


def _int(value, field, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValidationError("%s 必须是整数" % field, code="invalid_value")
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"-?\d+", text):
            raise ValidationError("%s 必须是整数" % field, code="invalid_value")
        number = int(text)
    else:
        number = int(value)
        if number != value:
            raise ValidationError("%s 必须是整数" % field, code="invalid_value")
    if minimum is not None and number < minimum:
        raise ValidationError("%s 不能小于 %s" % (field, minimum), code="invalid_value")
    if maximum is not None and number > maximum:
        raise ValidationError("%s 不能大于 %s" % (field, maximum), code="invalid_value")
    return number


def _mission_status(value, field="status"):
    """把布尔或三态文本统一成客户端值域（CLEARED / NON_CLEAR / NONE）。"""
    if isinstance(value, bool):
        return MISSION_CLEARED if value else MISSION_NOT_CLEAR
    text = str(value or "").strip().upper()
    if text in MISSION_STATES:
        return text
    if text in ("CLEAR", "TRUE", "1"):
        return MISSION_CLEARED
    if text in ("UNCLEAR", "FALSE", "0"):
        return MISSION_NOT_CLEAR
    raise ValidationError("%s 只能是 %s" % (field, " / ".join(MISSION_STATES)), code="invalid_value")


def _bool(value, field):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "1"):
        return True
    if isinstance(value, str) and value.lower() in ("false", "0"):
        return False
    raise ValidationError("%s 必须是布尔值" % field, code="invalid_value")


class Editor:
    def __init__(self, archive, catalog=None, masters=None):
        self.archive = archive
        self.catalog = catalog or Catalog()
        self.masters = masters or Masters()
        self.profile = archive.profile
        self.dirty = False
        self.original = jsjson.dumps(archive.profile)
        # 打开存档时的快照：重置类操作据此判断「这一行是不是本会话补出来的」，
        # 也据此把值还原成最初的样子。必须在 init 里建，晚一步就拿到改过的状态。
        self._session_baseline = copy.deepcopy(archive.profile)
        self._graph = None
        self._board_cache = None

    # ------------------------------------------------------------ 事实 / 推论
    #
    # 题材层（事实）只有 userSectionList / userQuestBattleList；
    # 章节状态与入口 canPlay 都是推论。事实层写入走 ProgressBoard，
    # 推论由 ProgressBoard.sync() 唯一决定，apply() 每次收尾都跑一次。
    # 活动族（_op_event_*）因形态差异大走 _DictRow 兼容层直写，其余一律经板块。

    @property
    def chapter_graph(self):
        if self._graph is None:
            self._graph = ChapterGraph(self.unlocks_catalog())
        return self._graph

    def boards(self, profile, stamp=None):
        """当前事务的全部板块。板块之间通过 peers 互相调用，不互掏表。"""
        state = profile["state"]
        cache = getattr(self, "_board_cache", None)
        if cache is None or cache[0] is not state:
            built = build_boards(
                state, graph=self.chapter_graph,
                baseline=(getattr(self, "_tx_baseline", None) or self._session_baseline),
                stamp=stamp or self.stamp(), profile=profile)
            # 删除时板块需要按主数据识别同角色以前的星级。
            built["chara"].masters = self.masters
            self._board_cache = (state, built)
        boards = self._board_cache[1]
        stamp = stamp or self.stamp()
        baseline = (getattr(self, "_tx_baseline", None) or self._session_baseline)
        for board in boards.values():
            board.stamp = stamp
            if hasattr(board, "baseline"):
                board.baseline = baseline
        return boards

    def board(self, name, profile=None, stamp=None):
        return self.boards(profile or self.profile, stamp)[name]

    def progress(self, profile, stamp=None):
        return self.boards(profile, stamp)["progress"]

    def sync_progress(self, profile, stamp=None, keep_transient=False):
        """把事实推导成推论。四条编辑路径共用这一个实现。"""
        board = self.progress(profile, stamp)
        # 本次事务刚建出来的行：A0 只清理这些（上游不成立才收回）
        board.created_sections = set(getattr(self, "_tx_created_sections", ()) or ())
        board.created_quests = set(getattr(self, "_tx_created_quests", ()) or ())
        return board.sync(keep_transient=keep_transient), []

    # ------------------------------------------------------------ 基础

    @property
    def state(self):
        return self.profile["state"]

    def stamp(self):
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y/%m/%d %H:%M:%S")

    def rows(self, name):
        value = self.state.get(name)
        return value if isinstance(value, list) else []

    def reset(self, profile=None):
        self.profile = profile if profile is not None else self.archive.profile
        self.dirty = jsjson.dumps(self.profile) != self.original

    # ------------------------------------------------------------ 概览

    def overview(self):
        user = self.state.get("user") or {}
        game_user = self.state.get("gameUser") or {}
        items = {row.get("itemId"): row for row in self.rows("userItemList")}
        quests = self.rows("userQuestBattleList")
        sections = self.rows("userSectionList")
        chapters = self.rows("userChapterList")

        def quantity(code):
            row = items.get(code) or {}
            return row.get("quantity")

        session = self.profile.get("battleSession")
        battle = {
            "stuck": bool(session) or bool(game_user.get("userQuestBattleResultId")),
            "resultId": game_user.get("userQuestBattleResultId"),
            "receiptCount": len(self.profile.get("battleReceipts") or []),
        }
        if isinstance(session, dict):
            record = session.get("record") or {}
            quest_id = record.get("questBattleId")
            quest = (self.quest_catalog().get("quests") or {}).get(str(quest_id)) or {}
            section_id = quest.get("sectionId")
            meta = self.catalog.section(section_id) if section_id else {}
            battle.update({
                "sessionId": session.get("id"),
                "phase": session.get("phase"),
                "intent": session.get("intent"),
                "questBattleId": quest_id,
                "questName": meta.get("title") if isinstance(meta, dict) else None,
                "createdAt": record.get("createdAt"),
            })

        return {
            "archive": self.archive.summary(),
            "battle": battle,
            "player": {
                "loginName": user.get("loginName"),
                "userId": game_user.get("userId"),
                "level": game_user.get("level"),
                "exp": game_user.get("exp"),
                "expForCurrent": game_user.get("totalExpForCurrentLevel"),
                "expForNext": game_user.get("totalExpForNextLevel"),
                "riche": game_user.get("riche"),
                "inviteCode": game_user.get("inviteCode"),
                "comment": game_user.get("comment"),
                "cardCapacity": game_user.get("cardCapacity"),
                "tutorialId": user.get("tutorialId"),
                "createdAt": game_user.get("createdAt"),
                "deckType": game_user.get("deckType"),
            },
            "currency": {
                "riche": game_user.get("riche"),
                "money": quantity("MONEY"),
                "presentedMoney": quantity("PRESENTED_MONEY"),
                "yell": quantity("YELL"),
                "arenaCoin": quantity("ARENA_COIN"),
                "prism": quantity("PRISM"),
                "gachaTicket": quantity("GACHA_TICKET"),
                "sceneZeroTicket": quantity("SCENEZERO_PLAY_TICKET"),
            },
            "status": [
                {"statusId": row.get("statusId"), "label": self.catalog.status_label(row.get("statusId")),
                 "point": row.get("point")}
                for row in sorted(self.rows("userStatusList"), key=lambda r: str(r.get("statusId")))
            ],
            "counts": {
                "chara": len(self.rows("userCharaList")),
                "card": len(self.rows("userCardList")),
                "piece": len(self.rows("userPieceList")),
                "item": len(items),
                "quest": len(quests),
                "questCleared": sum(1 for row in quests if row.get("cleared") is True),
                "section": len(sections),
                "sectionCanPlay": sum(1 for row in sections if row.get("canPlay") is True),
                "chapter": len(chapters),
                "chapterCleared": sum(1 for row in chapters if row.get("cleared") is True),
                "gift": len(self.rows("userGiftList")),
            },
            "readonly": {
                "collections": [name for name in READONLY_COLLECTIONS if name in self.state],
                "cardStats": ["attack", "defense", "hp"],
                "pieceStats": ["attack", "defense", "hp"],
                "grownBy": "等级/突破/经验经 growth 模块按游戏公式推算",
            },
            "masters": self.masters.stats(),
            "catalog": self.catalog.stats(),
            "profiles": {"topKeys": list(self.profile.keys()), "stateKeys": sorted(self.state.keys())},
        }

    # ------------------------------------------------------------ 列表

    def item_layout(self):
        """道具分类索引（tools/build_item_groups.py 生成）。"""
        if getattr(self, "_item_layout_cache", None) is None:
            path = os.path.join(_DATA_DIR, "item-groups.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._item_layout_cache = json.load(handle)
            except Exception:
                self._item_layout_cache = {"items": {}, "groups": {}, "families": {}}
        return self._item_layout_cache

    def item_visibility(self):
        """道具可见性判定（tools/build_item_visibility.py 生成）：player / internal 与逐条证据。"""
        if getattr(self, "_item_visibility_cache", None) is None:
            path = os.path.join(_DATA_DIR, "item-visibility.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._item_visibility_cache = json.load(handle)
            except Exception:
                self._item_visibility_cache = {"items": {}, "counts": {}}
        return self._item_visibility_cache

    def _is_player_item(self, code):
        info = (self.item_visibility().get("items") or {}).get(str(code))
        if info is None:
            return True
        return info.get("scope") == "player"

    def item_families(self, scope="player"):
        """一级分类：类型（通用素材 / 每日塔 / 分支活动 / 扭蛋活动 …）。"""
        layout = self.item_layout()
        owned = {str(row.get("itemId")) for row in self.rows("userItemList")}
        owned_by_family = {}
        count_by_family = {}
        group_by_family = {}
        for code, info in layout["items"].items():
            if scope == "player" and not self._is_player_item(code):
                continue
            key = info.get("familyKey")
            count_by_family[key] = count_by_family.get(key, 0) + 1
            if code in owned:
                owned_by_family[key] = owned_by_family.get(key, 0) + 1
        for code, info in layout["items"].items():
            if scope == "player" and not self._is_player_item(code):
                continue
            group_by_family.setdefault(info.get("familyKey"), set()).add(info.get("groupKey"))
        rows = []
        for key, meta in (layout.get("families") or {}).items():
            if not count_by_family.get(key):
                continue
            rows.append({"key": key, "label": meta.get("label"), "order": meta.get("order", 999),
                         "itemCount": count_by_family[key],
                         "groupCount": len(group_by_family.get(key) or ()),
                         "owned": owned_by_family.get(key, 0)})
        rows.sort(key=lambda item: (item["order"], item["label"]))
        return {"families": rows, "totalItems": sum(item["itemCount"] for item in rows), "scope": scope}

    def item_timeline(self):
        """道具的时间线索引（tools/build_item_timeline.py 生成）。"""
        if getattr(self, "_item_timeline_cache", None) is None:
            path = os.path.join(_DATA_DIR, "item-timeline.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._item_timeline_cache = json.load(handle)
            except Exception:
                self._item_timeline_cache = {"timelines": [], "items": {}, "counts": {}}
        return self._item_timeline_cache

    def item_timeline_entry(self, code):
        """单个道具的来源：常驻 / 来自某活动（带起止日期）；无时间线数据则返回 None。"""
        data = self.item_timeline()
        entry = (data.get("items") or {}).get(str(code))
        if not entry:
            return None
        labels = getattr(self, "_timeline_label_cache", None)
        if labels is None:
            labels = {row.get("key"): row.get("label") for row in (data.get("timelines") or [])}
            self._timeline_label_cache = labels
        label = labels.get(entry.get("timelineKey")) or entry.get("activityName")
        return {
            "key": entry.get("timelineKey"),
            "start": entry.get("start"),
            "end": entry.get("end"),
            "label": label or ((entry.get("familyKey") or "") + " " + str(entry.get("activityId"))),
            "basis": entry.get("basis"),
        }

    def item_timelines_view(self, year=None, family=None, scope="player"):
        """按时间线浏览道具：每个活动窗口一段，按开始日期排序。"""
        data = self.item_timeline()
        timelines = data.get("timelines") or []
        visible = None
        if scope == "player":
            visible = {code for code, info in (self.item_visibility().get("items") or {}).items()
                       if info.get("scope") == "player"}
        rows = []
        for entry in timelines:
            if year and entry.get("year") != str(year):
                continue
            if family and entry.get("familyKey") != family:
                continue
            codes = [code for code in entry.get("items") or []
                     if visible is None or code in visible]
            if not codes:
                continue
            rows.append({
                "key": entry.get("key"),
                "familyKey": entry.get("familyKey"),
                "activityId": entry.get("activityId"),
                "label": entry.get("label"),
                "start": entry.get("start"),
                "end": entry.get("end"),
                "year": entry.get("year"),
                "basis": entry.get("basis"),
                "itemCount": len(codes),
                "items": codes,
                "shops": entry.get("shops") or [],
            })
        rows.sort(key=lambda row: (row["start"], row["familyKey"]))
        years = sorted({entry.get("year") for entry in timelines if entry.get("year")})
        families = sorted({entry.get("familyKey") for entry in timelines if entry.get("familyKey")})
        counts = dict(data.get("counts") or {})
        names = {}
        for row in rows:
            for code in row["items"]:
                if code not in names:
                    names[code] = self.catalog.item_name(code)
        return {"rows": rows, "total": len(rows), "years": years, "families": families,
                "countedItems": sum(row["itemCount"] for row in rows), "counts": counts,
                "names": names, "scope": scope}

    def item_groups(self, family=None, scope="player"):
        """二级分类：某类型下的活动（活动号 + 官方活动名）。"""
        layout = self.item_layout()
        owned = {str(row.get("itemId")) for row in self.rows("userItemList")}
        groups = {}
        for code, info in (layout.get("items") or {}).items():
            if family and info.get("familyKey") != family:
                continue
            if scope == "player" and not self._is_player_item(code):
                continue
            bucket = groups.setdefault(info.get("groupKey"), {
                "key": info.get("groupKey"), "label": info.get("groupLabel"),
                "order": info.get("groupOrder", 999), "family": info.get("familyKey"),
                "activityId": info.get("activityId"), "activityName": info.get("activityName"),
                "count": 0, "owned": 0})
            bucket["count"] += 1
            if code in owned:
                bucket["owned"] += 1
        rows = sorted(groups.values(), key=lambda item: (item["order"], item["label"]))
        return {"groups": rows, "total": len(rows)}

    def items_view(self, query=None, offset=0, limit=200, sort="id", group=None, family=None, scope="player", codes=None):
        """全部已实装道具（不只已拥有的）：未拥有显示数量 0；可按活动分组过滤。"""
        owned = {}
        for row in self.rows("userItemList"):
            owned[str(row.get("itemId"))] = row
        layout = self.item_layout().get("items") or {}
        wanted = None
        if codes:
            if isinstance(codes, str):
                wanted = {part.strip() for part in codes.split(",") if part.strip()}
            else:
                wanted = {str(part) for part in codes}
        all_codes = set(self.catalog.data["items"].keys()) | set(owned.keys())
        codes_set = (all_codes & wanted) if wanted else all_codes
        rows = []
        for code in codes_set:
            info = layout.get(str(code)) or {"familyKey": "general", "groupKey": "general:other",
                                             "groupLabel": "其他 / 未分类", "familyLabel": "通用 / 系统"}
            if group and info.get("groupKey") != group:
                continue
            if family and info.get("familyKey") != family:
                continue
            if scope == "player" and not self._is_player_item(code):
                continue
            meta = self.catalog.item(code)
            row = owned.get(str(code)) or {}
            rows.append({
                "itemId": code,
                "name": meta.get("name") or code,
                "type": meta.get("type"),
                "unit": meta.get("unit"),
                "description": meta.get("desc"),
                "quantity": row.get("quantity") if row else 0,
                "total": row.get("total") if row else 0,
                "owned": bool(row),
                "environmentId": row.get("environmentId"),
                "createdAt": row.get("createdAt"),
                "icon": "/assets/items/%s.png" % str(code).lower(),
                "groupKey": info.get("groupKey"),
                "groupLabel": info.get("groupLabel"),
                "familyKey": info.get("familyKey"),
                "familyLabel": info.get("familyLabel"),
                "activityId": info.get("activityId"),
                "timeline": self.item_timeline_entry(code),
            })
        if query:
            needle = query.lower()
            rows = [row for row in rows
                    if needle in str(row["itemId"]).lower() or needle in str(row["name"]).lower()]
        if sort == "name":
            rows.sort(key=lambda row: (str(row["name"]), str(row["itemId"])))
        elif sort == "qty":
            rows.sort(key=lambda row: (-(row.get("quantity") or 0), str(row["name"]), str(row["itemId"])))
        else:
            # 默认按 ID 排序（itemCode 字符串序），避免数量为零的条目散落各处
            rows.sort(key=lambda row: str(row["itemId"]))
        return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset: offset + limit],
                "sort": sort}

    def charas_view(self, query=None, offset=0, limit=200):
        """一级界面：只列魔法少女（卡面作头像），点进 chara_detail 看详细参数。"""
        cards = {}
        for row in self.rows("userCardList"):
            key = row.get("id")
            if key is not None:
                cards[key] = row
        rows = []
        for row in self.rows("userCharaList"):
            chara_id = row.get("charaId")
            meta = self.catalog.chara(chara_id)
            display_name = self.catalog.chara_name(chara_id)
            card = cards.get(row.get("userCardId")) or {}
            master = self.masters.card(card.get("cardId"))
            cap = None
            if master:
                try:
                    cap = growth.card_max_level(master.get("rank"))
                except growth.GrowthError:
                    cap = None
            rows.append({
                "charaId": chara_id,
                "userCardId": row.get("userCardId"),
                "name": display_name,
                "title": meta.get("title"),
                "attribute": meta.get("attribute"),
                "attributeLabel": self.catalog.attribute_label(meta.get("attribute")),
                "cardId": card.get("cardId"),
                "cardName": self.catalog.card_name(card.get("cardId")),
                "cardRank": (master or {}).get("rank"),
                "level": card.get("level"),
                "maxLevel": cap,
                "magiaLevel": card.get("magiaLevel"),
                "lbItemNum": row.get("lbItemNum"),
                "bondsTotalPt": row.get("bondsTotalPt"),
                "icon": "/assets/cards/%s.png" % card.get("cardId"),
                "face": "/assets/faces/%s.png" % card.get("cardId"),
                "gemIcon": "/assets/gem/%s.png" % chara_id,
                "editable": bool(master),
            })
        if query:
            needle = query.lower()
            rows = [row for row in rows
                    if needle in str(row["charaId"]) or needle in str(row["name"]).lower()
                    or needle in str(row["cardName"]).lower()]
        rows.sort(key=lambda row: (row.get("charaId") or 0))
        return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset: offset + limit]}

    ATTRIBUTE_LABEL = {"FIRE": "火", "WATER": "水", "TIMBER": "木", "LIGHT": "光", "DARK": "暗", "VOID": "无"}
    ATTRIBUTE_STATS = ("HP", "ATTACK", "DEFENSE")

    def _data(self, name, default):
        """按需加载 data/ 下的官方 master 导出（APK MCATBIN1 解析产物）。"""
        cache = self.__dict__.setdefault("_data_cache", {})
        if name not in cache:
            try:
                with open(os.path.join(_DATA_DIR, name), encoding="utf-8") as handle:
                    cache[name] = json.load(handle)
            except Exception:
                cache[name] = default
        return cache[name]

    def attribute_catalog(self):
        return self._data("attribute.json", {"cells": {}, "charaAttribute": {}, "itemNames": {}})

    def awakening_catalog(self):
        return self._data("awakening.json", {"cards": {}, "charas": {}, "limitBreak": {}, "awakening": {}})

    def gift_index(self):
        return {int(row.get("giftId")): row for row in self.rows("userGiftList")
                if isinstance(row.get("giftId"), int)}

    def item_index(self):
        return {str(row.get("itemId")): row for row in self.rows("userItemList")}

    def spirit_catalog(self):
        """精神强化：APK master（MCATBIN1）的 23,248 个节点，含连线、开启消耗与情感技能定义。"""
        if getattr(self, "_spirit_cache", None) is None:
            path = os.path.join(_DATA_DIR, "spirit.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._spirit_cache = json.load(handle)
            except Exception:
                self._spirit_cache = {"cells": {}, "groups": {}, "charaGroup": {}}
        return self._spirit_cache

    SPIRIT_FIELDS = {
        "HP": "addendHp",
        "ATTACK": "addendAttack",
        "DEFENSE": "addendDefense",
        "DISK_ACCELE": "addendAccelBonus",
        "DISK_BLAST": "addendBlastBonus",
        "DISK_CHARGE": "addendChargeBonus",
    }

    # ------------------------------------------------------------ 通用取值

    def _find_chara_row(self, profile, chara_id):
        for row in profile["state"].get("userCharaList") or []:
            if str(row.get("charaId")) == str(chara_id):
                return row
        raise ValidationError("找不到角色: %r" % (chara_id,), code="path_missing")

    def _find_card_row(self, profile, user_card_id=None, chara_row=None):
        target = user_card_id if user_card_id is not None else (chara_row or {}).get("userCardId")
        for row in profile["state"].get("userCardList") or []:
            if str(row.get("id")) == str(target):
                return row
        raise ValidationError("找不到卡片: %r" % (user_card_id,), code="path_missing")

    def _add_forces(self, profile, delta):
        if not delta:
            return
        holder = profile["state"].get("userTotalForces")
        if not isinstance(holder, dict):
            raise ValidationError("存档缺少 userTotalForces，无法结算总战力", code="path_missing")
        holder["totalForces"] = int(holder.get("totalForces") or 0) + int(delta)

    @staticmethod
    def _card_force_sum(card):
        """一张卡的白板战力：attack + defense + hp（游戏里 totalForces 的增量基准）。"""
        return sum(int((card or {}).get(key) or 0) for key in ("attack", "defense", "hp"))

    def _card_contribution(self, card):
        """只计当前卡的贡献；精神强化另计，已退役的星级不重复计入。"""
        rules = self.awakening_catalog()
        per_revision = int((rules.get("limitBreak") or {}).get("forcePerRevision") or 500)
        per_slot = int((rules.get("awakening") or {}).get("forcePerSlot") or 200)
        slots = sum(card.get("customized%d" % i) is True for i in range(1, 7))
        return (self._card_force_sum(card) + per_slot * slots
                + per_revision * int(card.get("revision") or 0)
                + 300 * (int(card.get("magiaLevel") or 1) - 1))

    def _is_current_card(self, profile, card):
        return any(row.get("userCardId") == card["id"]
                   for row in self.board("chara", profile).all_rows())

    def _sync_forces(self, profile, delta, extra=None):
        """把白板变化量同步进 userTotalForces，保证增量恒为 0（避免结算负增量 409）。

        settlement.js 用 oldForces 与覆盖后的新值相减再 add()，number() 要求结果非负；
        手改白板而不动 totalForces 会让下一步结算算出负数。"""
        if not delta:
            return 0
        holder = profile["state"].get("userTotalForces")
        if not isinstance(holder, dict):
            raise ValidationError("存档缺少 userTotalForces，无法同步总战力", code="path_missing")
        current = int(holder.get("totalForces") or 0)
        holder["totalForces"] = max(0, current + int(delta))
        if extra is not None:
            extra.add("state.userTotalForces.totalForces")
        return holder["totalForces"] - current

    def _chara_field(self, chara_id, field):
        for row in self.rows("userCharaList"):
            if str(row.get("charaId")) == str(chara_id):
                return row.get(field)
        return None

    # ------------------------------------------------------------ 精神强化

    def spirit_view(self, chara_id):
        """精神树：节点带坐标（pointX/pointY）与连线（connectedCellIdList），供前端原样绘制。

        消耗只作展示：本编辑器的开关操作不扣材料（见 README「操作不改持有材料」）。
        """
        catalog = self.spirit_catalog()
        group_id = (catalog.get("charaGroup") or {}).get(str(chara_id))
        cells = catalog.get("cells") or {}
        group_ids = (catalog.get("groups") or {}).get(str(group_id), []) or []
        owned = [row for row in self.rows("userCharaEnhancementCellList")
                 if str(row.get("charaId")) == str(chara_id)]
        owned_ids = {str(row.get("charaEnhancementCellId")) for row in owned}
        gifts = self.gift_index()
        riche = int(self.state.get("gameUser", {}).get("riche") or 0)
        nodes = []
        xs, ys = [], []
        for cell_id in group_ids:
            cell = cells.get(str(cell_id))
            if not cell:
                continue
            need = int(cell.get("need") or 0)
            cc = int(cell.get("needCC") or 0)
            cost = []
            for gift in cell.get("gifts") or []:
                gid = int(gift.get("id") or 0)
                quantity = int(gift.get("quantity") or 0)
                if not gid or not quantity:
                    continue
                have = int((gifts.get(gid) or {}).get("quantity") or 0)
                cost.append({"giftId": gid, "name": self.catalog.gift_name(gid), "need": quantity,
                             "have": have, "enough": have >= quantity})
            skill = cell.get("skill")
            definition = (skill or {}).get("definition") or {}
            localized = self.catalog.emotion_skill(skill.get("id")) if skill else {}
            x = cell.get("x")
            y = cell.get("y")
            if isinstance(x, (int, float)):
                xs.append(x)
            if isinstance(y, (int, float)):
                ys.append(y)
            opened = str(cell_id) in owned_ids
            nodes.append({
                "cellId": cell.get("cellId"),
                "type": cell.get("type"),
                "value": cell.get("value"),
                "field": self.SPIRIT_FIELDS.get(cell.get("type")),
                "need": need or None,
                "needCC": cc,
                "cost": cost,
                "x": x,
                "y": y,
                "links": cell.get("links") or [],
                "skill": None if not skill else {
                    "id": skill.get("id"),
                    "name": localized.get("name") or definition.get("name"),
                    "type": definition.get("type"),
                    "description": localized.get("shortDescription") or definition.get("shortDescription"),
                    "artList": skill.get("artList"),
                    "wired": skill.get("wired"),
                },
                "opened": opened,
                "canOpen": not opened and (not need or str(need) in owned_ids),
                "skillLocked": bool(skill and not skill.get("wired")),
            })
        nodes.sort(key=lambda item: item.get("cellId") or 0)
        return {
            "offlineStats": self._offline_stats(
                next((r for r in self.rows("userCharaList")
                      if str(r.get("charaId")) == str(chara_id)), {}), True),
            "groupId": group_id,
            "treeAvailable": bool(nodes),
            "cellCount": len(nodes),
            "ownedCount": len(owned_ids),
            "skillCount": sum(1 for node in nodes if node.get("skill")),
            "riche": riche,
            "nodes": nodes,
            "bounds": {
                "minX": min(xs) if xs else 0, "maxX": max(xs) if xs else 0,
                "minY": min(ys) if ys else 0, "maxY": max(ys) if ys else 0,
            },
            "reason": None if nodes else ("该角色的精神组 %s 不在 master 里" % group_id),
            "totals": {
                field: self._chara_field(chara_id, field) for field in self.SPIRIT_FIELDS.values()
            },
        }

    def _spirit_cell_force(self, cell):
        kind = cell.get("type")
        if kind == "SKILL":
            return 100
        if kind not in self.SPIRIT_FIELDS:
            return 0
        if kind.startswith("DISK_"):
            return 100
        return cell.get("value") if isinstance(cell.get("value"), int) else 0

    def _spirit_apply(self, profile, chara_row, extra):
        """照 mental-enhancement.js summary() 重算 addend*、emotionSkillList 与 emotionSkillIds。"""
        catalog = self.spirit_catalog()
        cells = catalog.get("cells") or {}
        chara_id = str(chara_row.get("charaId"))
        board = self.board("chara", profile)
        totals = {field: 0 for field in self.SPIRIT_FIELDS.values()}
        skill_defs, skill_ids = [], []
        force = 0
        for row in board.cells("spirit", chara_id):
            cell = cells.get(str(row.get("charaEnhancementCellId"))) or {}
            force += self._spirit_cell_force(cell)
            kind = cell.get("type")
            value = cell.get("value") if isinstance(cell.get("value"), int) else 0
            field = self.SPIRIT_FIELDS.get(kind)
            if field:
                totals[field] += value
            elif kind == "SKILL":
                skill = cell.get("skill") or {}
                if skill.get("id") is not None:
                    skill_defs.append(copy.deepcopy(skill.get("definition") or {}))
                    skill_ids.append(str(skill.get("id")))
        index = profile["state"]["userCharaList"].index(chara_row)
        for field, value in totals.items():
            chara_row[field] = value
            extra.add("state.userCharaList[%d].%s" % (index, field))
        chara_row["emotionSkillList"] = skill_defs
        chara_row["emotionSkillIds"] = ",".join(skill_ids)
        extra.add("state.userCharaList[%d].emotionSkillList" % index)
        extra.add("state.userCharaList[%d].emotionSkillIds" % index)
        return force

    def _spirit_ordered(self, cells, opened, wanted):
        """按 needOpenedCellId 展开前置，返回可依次开启的节点序列。"""
        ordered, visiting = [], set()
        present = set(opened)

        def push(cell):
            key = str(cell.get("cellId"))
            if key in present:
                return
            if key in visiting:
                raise ValidationError("精神树在节点 %s 处成环" % key, code="spirit_cycle")
            visiting.add(key)
            need = cell.get("need")
            if need:
                parent = cells.get(str(need))
                if parent is None:
                    raise ValidationError("前置节点 %s 不在 master 里" % need,
                                          code="spirit_prerequisite_missing")
                push(parent)
            visiting.discard(key)
            if key not in present:
                present.add(key)
                ordered.append(cell)

        for cell in wanted:
            push(cell)
        return ordered

    def _op_spirit_open(self, profile, op, _force, extra):
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        chara_id = chara_row.get("charaId")
        catalog = self.spirit_catalog()
        cells = catalog.get("cells") or {}
        group_id = (catalog.get("charaGroup") or {}).get(str(chara_id))
        board = self.board("chara", profile)
        rows = board.cells("spirit", chara_id)
        opened = {str(row.get("charaEnhancementCellId")) for row in rows}
        wanted = op.get("cellIds")
        if not wanted and op.get("cellId") is not None:
            wanted = [op.get("cellId")]
        if not isinstance(wanted, list) or not wanted:
            raise ValidationError("需要 cellId 或 cellIds", code="invalid_argument")
        pending = []
        for raw in wanted:
            cid = int(raw)
            cell = cells.get(str(cid))
            if cell is None:
                raise ValidationError("没有精神节点 %s" % cid, code="path_missing")
            if group_id is not None and str(cell.get("groupId")) != str(group_id):
                raise ValidationError("节点 %s 不属于该角色的精神树" % cid, code="spirit_group_mismatch")
            skill = cell.get("skill")
            if cell.get("type") == "SKILL" and skill and not skill.get("wired"):
                raise ValidationError("情感技能 %s 在客户端未接线，无法开启" % skill.get("id"),
                                      code="spirit_skill_unwired")
            if str(cid) in opened:
                continue
            pending.append(cell)
        ordered = self._spirit_ordered(cells, opened, pending)
        if not ordered:
            return
        stamp = self.stamp()
        for cell in ordered:
            board.add_cell("spirit", {
                "userId": profile["state"]["gameUser"]["userId"],
                "charaId": chara_id,
                "charaEnhancementCellId": cell.get("cellId"),
                "enhancementCellStatus": "OPENED",
                "isReturnGift20200518": True,
                "createdAt": stamp,
            })
        extra.add("state.userCharaEnhancementCellList")
        force = self._spirit_apply(profile, chara_row, extra)
        self._sync_forces(profile, sum(self._spirit_cell_force(c) for c in ordered), extra)
        return force

    def _op_spirit_close(self, profile, op, _force, extra):
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        chara_id = chara_row.get("charaId")
        catalog = self.spirit_catalog()
        cells = catalog.get("cells") or {}
        board = self.board("chara", profile)
        owned = board.cells("spirit", chara_id)
        if op.get("all"):
            targets = [row for row in owned
                       if (cells.get(str(row.get("charaEnhancementCellId"))) or {}).get("type") != "START"]
        else:
            cid = op.get("cellId")
            if cid is None:
                raise ValidationError("需要 cellId 或 all=true", code="invalid_argument")
            targets = [row for row in owned if str(row.get("charaEnhancementCellId")) == str(cid)]
            if not targets:
                raise ValidationError("该节点未开启", code="path_missing")
        target_ids = {str(row.get("charaEnhancementCellId")) for row in targets}
        remaining = {str(row.get("charaEnhancementCellId")) for row in owned} - target_ids
        for cell_id in remaining:
            cell = cells.get(cell_id) or {}
            if str(cell.get("need")) in target_ids:
                raise ValidationError("节点 %s 依赖它，需先关闭后者" % cell_id, code="spirit_has_dependents")
        removed = sum(self._spirit_cell_force(cells.get(key) or {}) for key in target_ids)
        for row in targets:
            board.drop_cell("spirit", chara_id, "charaEnhancementCellId",
                            row.get("charaEnhancementCellId"))
        extra.add("state.userCharaEnhancementCellList")
        self._spirit_apply(profile, chara_row, extra)
        self._sync_forces(profile, -removed, extra)

    # ------------------------------------------------------------ 属性强化

    def _computed_card_stats(self, card, master):
        """按等级与成长曲线推算的白板数值（battle.js 用的 card.* 应等于它）。"""
        if not card or not master:
            return None
        try:
            stats = growth.card_stats(master, int(card.get("level") or 1))
        except growth.GrowthError:
            return None
        return {"hp": stats.get("hp"), "attack": stats.get("attack"), "defense": stats.get("defense")}

    def chara_detail(self, user_card_id=None, chara_id=None):
        """二级界面：一个魔法少女的全部养成参数（可编辑项 + 只读推算项）。"""
        chara_row = None
        for row in self.rows("userCharaList"):
            if user_card_id and row.get("userCardId") == user_card_id:
                chara_row = row
                break
            if chara_id is not None and str(row.get("charaId")) == str(chara_id):
                chara_row = row
                break
        if chara_row is None:
            raise ValidationError("找不到角色: %r" % (chara_id or user_card_id,), code="path_missing")
        card = None
        for row in self.rows("userCardList"):
            if row.get("id") == chara_row.get("userCardId"):
                card = row
                break
        meta = self.catalog.chara(chara_row.get("charaId"))
        master = self.masters.card(card.get("cardId")) if card else None
        rank = (master or {}).get("rank")
        cap = None
        exp_cap = None
        if master and card:
            try:
                cap = growth.card_max_level(rank)
                exp_cap = growth.card_experience_cap(card.get("level") or 1, rank)
            except growth.GrowthError:
                cap = None
        siblings = []
        if master and master.get("charaNo") is not None:
            owned = {row.get("cardId") for row in self.rows("userCardList")}
            for key, row in (self.masters.cards or {}).items():
                if str(row.get("charaNo")) != str(master.get("charaNo")):
                    continue
                siblings.append({
                    "cardId": row.get("cardId"),
                    "rank": row.get("rank"),
                    "name": row.get("cardName") or self.catalog.card_name(row.get("cardId")),
                    "owned": row.get("cardId") in owned,
                })
            siblings.sort(key=lambda item: str(item.get("rank")))
        return {
            "charaId": chara_row.get("charaId"),
            "userCardId": chara_row.get("userCardId"),
            "name": self.catalog.chara_name(chara_row.get("charaId")),
            "kana": meta.get("kana"),
            "attribute": meta.get("attribute"),
            "attributeLabel": self.catalog.attribute_label(meta.get("attribute")),
            "school": meta.get("school"),
            "title": meta.get("title"),
            "icon": "/assets/cards/%s.png" % (card or {}).get("cardId"),
            "face": "/assets/faces/%s.png" % (card or {}).get("cardId"),
            "gemIcon": "/assets/gem/%s.png" % chara_row.get("charaId"),
            "chara": {
                "lbItemNum": chara_row.get("lbItemNum"),
                "bondsTotalPt": chara_row.get("bondsTotalPt"),
                "live2dId": chara_row.get("live2dId"),
                "emotionSkillList": chara_row.get("emotionSkillList"),
                "visualizable": chara_row.get("visualizable"),
                "createdAt": chara_row.get("createdAt"),
            },
            "totalForces": (self.state.get("userTotalForces") or {}).get("totalForces"),
            "charaReadonly": {
                "addendAttack": chara_row.get("addendAttack"),
                "addendDefense": chara_row.get("addendDefense"),
                "addendHp": chara_row.get("addendHp"),
                "addendAccelBonus": chara_row.get("addendAccelBonus"),
                "addendBlastBonus": chara_row.get("addendBlastBonus"),
                "addendChargeBonus": chara_row.get("addendChargeBonus"),
                # 属性强化：userStatusList 里 <ATTR>_HP/_ATTACK/_DEFENSE 按同属性角色数放大后的实际加成
                "attributeBonus": self.attribute_bonus(meta.get("attribute")),
                # 白板推算值：等级 + 成长曲线算出来的「应该是多少」，用于一键还原
                "computedStats": self._computed_card_stats(card, master),
            },
            "card": None if card is None else {
                "id": card.get("id"),
                "cardId": card.get("cardId"),
                "cardName": self.catalog.card_name(card.get("cardId")),
                "rank": rank,
                "level": card.get("level"),
                "maxLevel": cap,
                "experience": card.get("experience"),
                "experienceCap": exp_cap,
                "magiaLevel": card.get("magiaLevel"),
                "revision": card.get("revision"),
                "enabled": card.get("enabled"),
                "displayCardId": card.get("displayCardId"),
                "customized": [card.get("customized%d" % i) for i in range(1, 7)],
                "attack": card.get("attack"),
                "defense": card.get("defense"),
                "hp": card.get("hp"),
                "createdAt": card.get("createdAt"),
                "hasMaster": bool(master),
            },
            "spirit": self.spirit_view(chara_row.get("charaId")),
            "doppel": self.doppel_view(chara_row.get("charaId")),
            "costumes": self.costumes_view(chara_row.get("charaId")),
            "stories": self.stories_view(chara_row.get("charaId")),
            "episode": {
                "points": (chara_row or {}).get("bondsTotalPt"),
                "level": growth.episode_level(chara_row.get("bondsTotalPt") or 0),
                "next": growth.episode_next(chara_row.get("bondsTotalPt") or 0),
                "thresholds": growth.EPISODE_THRESHOLDS,
            },
            "siblings": siblings,
        }

    def live2d_master(self):
        return self._data("live2d.json", {"chara": {}})

    def live2d_ids(self, chara_id):
        """主数据（MCATBIN1 tables.live2d）里该角色真实存在的衣装编号。"""
        entry = (self.live2d_master().get("chara") or {}).get(str(chara_id))
        if entry is None:
            return None
        return set(entry.keys())

    def costumes_catalog(self):
        return self._data("costumes.json", {"charaCostumes": {}})

    def costumes_view(self, chara_id):
        """衣装列表：默认服装（live2dId 00）永远算已拥有且不可取消。"""
        entries = (self.costumes_catalog().get("charaCostumes") or {}).get(str(chara_id)) or []
        master_ids = self.live2d_ids(chara_id)
        owned = {str(row.get("live2dId")) for row in self.rows("userLive2dList")
                 if str(row.get("charaId")) == str(chara_id)}
        chara_row = None
        for row in self.rows("userCharaList"):
            if str(row.get("charaId")) == str(chara_id):
                chara_row = row
                break
        current = str((chara_row or {}).get("live2dId"))
        rows = []
        for entry in entries:
            live2d_id = str(entry.get("live2dId"))
            is_default = bool(entry.get("default")) or live2d_id == "00"
            rows.append({
                "live2dId": live2d_id,
                "name": entry.get("name"),
                "default": is_default,
                "owned": is_default or live2d_id in owned,
                "current": live2d_id == current,
                "locked": is_default,
                # libs 的衣装清单可能比主数据多（如 1015 的 51），这类编号写进存档会让客户端读不出来
                "invalidMaster": bool(master_ids is not None and live2d_id not in master_ids),
            })
        known = {row["live2dId"] for row in rows}
        for live2d_id in sorted(owned - known):
            rows.append({"live2dId": live2d_id, "name": "未知衣装 %s" % live2d_id,
                         "default": live2d_id == "00", "owned": True,
                         "current": live2d_id == current, "locked": live2d_id == "00",
                         "unknown": True})
        return {
            "total": len(rows),
            "ownedCount": sum(1 for row in rows if row["owned"]),
            "current": current,
            "rows": rows,
        }

    def attribute_view(self, chara_id):
        """属性强化：72 个 cell（6 属性 × 3 项 × 4 段），效果作用于同属性全体角色。"""
        catalog = self.attribute_catalog()
        cells = catalog.get("cells") or {}
        by_chara = catalog.get("charaAttribute") or {}
        chara_row = None
        for row in self.rows("userCharaList"):
            if str(row.get("charaId")) == str(chara_id):
                chara_row = row
                break
        if chara_row is None:
            raise ValidationError("找不到角色: %r" % (chara_id,), code="path_missing")
        attribute = by_chara.get(str(chara_id))
        card = None
        for row in self.rows("userCardList"):
            if str(row.get("id")) == str(chara_row.get("userCardId")):
                card = row
                break
        revision = int((card or {}).get("revision") or 0)
        owned_rows = [row for row in self.rows("userCharaAtbEnhancementCellList")
                      if str(row.get("charaId")) == str(chara_id)]
        owned = {str(row.get("atbEnhancementCellId")) for row in owned_rows}
        status = {}
        for row in self.rows("userStatusList"):
            status[str(row.get("statusId"))] = row.get("point")
        items = self.item_index()
        members = []
        for row in self.rows("userCharaList"):
            if by_chara.get(str(row.get("charaId"))) != attribute:
                continue
            members.append({
                "charaId": row.get("charaId"),
                "name": self.catalog.chara_name(row.get("charaId")),
                "userCardId": row.get("userCardId"),
                "icon": "/assets/faces/%s.png" % self._card_id_of(row.get("userCardId")),
            })
        order = catalog.get("bulkOrder") or list(self.ATTRIBUTE_STATS)
        rows_out = []
        for cid, cell in cells.items():
            if cell.get("attribute") != attribute:
                continue
            cost = []
            for code, quantity in sorted((cell.get("cost") or {}).items()):
                row = items.get(code) or {}
                have = int(row.get("quantity") or 0)
                cost.append({"code": code, "name": self.catalog.item_name(code), "need": quantity,
                             "have": have, "enough": have >= quantity})
            rows_out.append({
                "cellId": cell.get("cellId"),
                "type": cell.get("type"),
                "stat": cell.get("stat"),
                "statLabel": {"HP": "HP", "ATTACK": "攻击", "DEFENSE": "防御"}.get(cell.get("stat")),
                "value": cell.get("value"),
                "revision": cell.get("revision"),
                "revisionOk": int(cell.get("revision") or 0) <= revision,
                "cost": cost,
                "opened": str(cid) in owned,
                "point": status.get(cell.get("type")),
                "forceEach": cell.get("value"),
                "forceTotal": int(cell.get("value") or 0) * len(members),
            })
        rows_out.sort(key=lambda item: (order.index(item.get("stat")) if item.get("stat") in order else 9,
                                        item.get("revision") or 0, item.get("cellId") or 0))
        return {
            "charaId": chara_id,
            "userCardId": chara_row.get("userCardId"),
            "attribute": attribute,
            "attributeLabel": self.ATTRIBUTE_LABEL.get(attribute, attribute),
            "cardRevision": revision,
            "members": members,
            "memberCount": len(members),
            "openedCount": len(owned),
            "cellTotal": len(rows_out),
            "cells": rows_out,
            "status": {key: value for key, value in status.items()
                       if key and (key.split("_")[0] == attribute)},
            "totalForces": (self.state.get("userTotalForces") or {}).get("totalForces"),
            "revision": revision,
        }

    def _card_id_of(self, user_card_id):
        for row in self.rows("userCardList"):
            if str(row.get("id")) == str(user_card_id):
                return row.get("cardId")
        return None

    def _asset_url(self, group, name):
        path = os.path.join(os.path.dirname(_DATA_DIR), "assets", group, name)
        return "/assets/%s/%s" % (group, name) if os.path.isfile(path) else None

    def _attribute_context(self, profile, chara_id):
        catalog = self.attribute_catalog()
        by_chara = catalog.get("charaAttribute") or {}
        chara_row = self._find_chara_row(profile, chara_id)
        card = self._find_card_row(profile, chara_row=chara_row)
        attribute = by_chara.get(str(chara_row.get("charaId")))
        if not attribute:
            raise ValidationError("角色 %s 没有属性记录" % chara_id, code="path_missing")
        return catalog, chara_row, card, attribute

    def attribute_bonus(self, attribute):
        """属性强化的全局加成：userStatusList 里 <ATTR>_HP / _ATTACK / _DEFENSE 的累计值。"""
        out = {"hp": 0, "attack": 0, "defense": 0}
        if not attribute:
            return out
        mapping = {"HP": "hp", "ATTACK": "attack", "DEFENSE": "defense"}
        for row in self.rows("userStatusList"):
            prefix, _, stat = str(row.get("statusId") or "").partition("_")
            if prefix != attribute:
                continue
            key = mapping.get(stat)
            if key:
                out[key] += int(row.get("point") or 0)
        return out

    def _op_attribute_open(self, profile, op, _force, extra):
        catalog, chara_row, card, attribute = self._attribute_context(profile, op.get("charaId"))
        cells = catalog.get("cells") or {}
        board = self.board("chara", profile)
        rows = board.cells("attribute", chara_row.get("charaId"))
        owned = {str(row.get("atbEnhancementCellId")) for row in rows}
        revision = int(card.get("revision") or 0)
        wanted = op.get("cellIds")
        if not wanted and op.get("cellId") is not None:
            wanted = [op.get("cellId")]
        targets = []
        if op.get("all"):
            for cid, cell in cells.items():
                if cell.get("attribute") != attribute or str(cid) in owned:
                    continue
                if int(cell.get("revision") or 0) > revision:
                    continue
                targets.append(cell)
        else:
            if not wanted:
                raise ValidationError("需要 cellId / cellIds / all", code="invalid_argument")
            for raw in wanted:
                cid = int(raw)
                cell = cells.get(str(cid))
                if cell is None:
                    raise ValidationError("没有属性强化格 %s" % cid, code="path_missing")
                if cell.get("attribute") != attribute:
                    raise ValidationError("格 %s 属于 %s，不是该角色的属性 %s"
                                          % (cid, cell.get("attribute"), attribute),
                                          code="attribute_mismatch")
                if str(cid) in owned:
                    continue
                if int(cell.get("revision") or 0) > revision:
                    raise ValidationError("该属性强化需要卡片突破到 %s" % cell.get("revision"),
                                          code="attribute_revision_locked")
                targets.append(cell)
        if not targets:
            return
        member_count = sum(1 for row in profile["state"].get("userCharaList") or []
                           if (catalog.get("charaAttribute") or {}).get(str(row.get("charaId"))) == attribute)
        stamp = self.stamp()
        delta = {}
        for cell in targets:
            board.add_cell("attribute", {
                "userId": profile["state"]["gameUser"]["userId"],
                "charaId": chara_row.get("charaId"),
                "atbEnhancementCellId": cell.get("cellId"),
                "createdAt": stamp,
            })
            delta[cell.get("type")] = delta.get(cell.get("type"), 0) + int(cell.get("value") or 0)
        status_board = self.board("status", profile)
        forces = 0
        for status_id, value in delta.items():
            current = status_board.point(status_id)
            status_board.set_point(status_id, current + value)
            forces += value * member_count
        extra.add("state.userCharaAtbEnhancementCellList")
        extra.add("state.userStatusList")
        self._add_forces(profile, forces)

    def _op_attribute_close(self, profile, op, _force, extra):
        catalog, chara_row, _card, attribute = self._attribute_context(profile, op.get("charaId"))
        board = self.board("chara", profile)
        rows = board.cells("attribute", chara_row.get("charaId"))
        chara_id = str(chara_row.get("charaId"))
        if op.get("all"):
            targets = list(rows)
        else:
            cid = op.get("cellId")
            if cid is None:
                raise ValidationError("需要 cellId 或 all=true", code="invalid_argument")
            targets = [row for row in rows
                       if str(row.get("atbEnhancementCellId")) == str(cid)]
            if not targets:
                raise ValidationError("该属性强化未开启", code="path_missing")
        member_count = sum(1 for row in profile["state"].get("userCharaList") or []
                           if (catalog.get("charaAttribute") or {}).get(str(row.get("charaId"))) == attribute)
        status_rows = profile["state"].get("userStatusList") or []
        forces = 0
        for row in targets:
            cell = (catalog.get("cells") or {}).get(str(row.get("atbEnhancementCellId"))) or {}
            value = int(cell.get("value") or 0)
            for candidate in status_rows:
                if str(candidate.get("statusId")) == cell.get("type"):
                    candidate["point"] = max(0, int(candidate.get("point") or 0) - value)
                    break
            forces -= value * member_count
            board.drop_cell("attribute", chara_id, "atbEnhancementCellId",
                            row.get("atbEnhancementCellId"))
        extra.add("state.userCharaAtbEnhancementCellList")
        extra.add("state.userStatusList")
        self._add_forces(profile, forces)

    def awakening_view(self, user_card_id=None, chara_id=None):
        """觉醒（升星）与魔力解放（revision，消耗命运宝石 lbItemNum，每次 +1 结晶槽位）。"""
        awaken = self.awakening_catalog()
        limit = awaken.get("limitBreak") or {}
        rules = awaken.get("awakening") or {}
        cards = awaken.get("cards") or {}
        charas = awaken.get("charas") or {}
        chara_row = None
        if user_card_id is not None:
            for row in self.rows("userCharaList"):
                if str(row.get("userCardId")) == str(user_card_id):
                    chara_row = row
                    break
        elif chara_id is not None:
            for row in self.rows("userCharaList"):
                if str(row.get("charaId")) == str(chara_id):
                    chara_row = row
                    break
        if chara_row is None:
            raise ValidationError("找不到角色: %r" % (chara_id or user_card_id,), code="path_missing")
        card = None
        for row in self.rows("userCardList"):
            if str(row.get("id")) == str(chara_row.get("userCardId")):
                card = row
                break
        if card is None:
            raise ValidationError("角色没有对应卡片", code="path_missing")
        master = cards.get(str(card.get("cardId"))) or {}
        rank = master.get("rank")
        chain = (charas.get(str(chara_row.get("charaId"))) or {}).get("chain") or []
        revision = int(card.get("revision") or 0)
        costs = limit.get("costByRevision") or []
        gems = (limit.get("gemsByDefaultRank") or {}).get(str(rank))
        item_code = limit.get("item")
        items = self.item_index()
        item_have = int((items.get(item_code) or {}).get("quantity") or 0)
        riche = int(self.state.get("gameUser", {}).get("riche") or 0)
        steps = []
        for step in range(3):
            steps.append({
                "from": step,
                "to": step + 1,
                "cost": costs[step] if step < len(costs) else None,
                "force": limit.get("forcePerRevision"),
                "done": revision > step,
            })
        slots = []
        gifts = {int(row.get("giftId")): row for row in self.rows("userGiftList")
                 if isinstance(row.get("giftId"), int)}
        for slot in master.get("customize") or []:
            gift_id = int(slot.get("giftId") or 0)
            have = int((gifts.get(gift_id) or {}).get("quantity") or 0)
            slots.append({
                "target": slot.get("target"),
                "giftId": gift_id,
                "giftName": self.catalog.gift_name(gift_id),
                "icon": "/assets/gifts/%s.png" % gift_id,
                "quantity": slot.get("quantity"),
                "have": have,
                "enough": have >= int(slot.get("quantity") or 0),
                "bonusCode": slot.get("bonusCode"),
                "bonusNum": slot.get("bonusNum"),
                "done": bool(card.get("customized%d" % slot.get("target"))),
            })
        level_cap = master.get("maxLevel")
        next_card = (rules.get("nextCard") or {}).get(str(card.get("cardId")))
        next_master = cards.get(str(next_card)) or {}
        evolve_cost = (rules.get("evolveCost") or {}).get(str(rank))
        all_slots = bool(slots) and all(slot["done"] for slot in slots)
        level_ok = level_cap is not None and int(card.get("level") or 0) >= int(level_cap)
        return {
            "charaId": chara_row.get("charaId"),
            "userCardId": card.get("id"),
            "name": self.catalog.chara_name(chara_row.get("charaId")),
            "card": {
                "cardId": card.get("cardId"),
                "name": master.get("name"),
                "rank": rank,
                "rankStars": int(str(rank).replace("RANK_", "")) if str(rank).startswith("RANK_") else None,
                "maxLevel": level_cap,
                "level": card.get("level"),
                "revision": revision,
                "lbItemNum": chara_row.get("lbItemNum"),
                "gemsNeeded": gems,
                "customized": [card.get("customized%d" % i) for i in range(1, 7)],
            },
            "limitBreak": {
                "policy": limit.get("policy"),
                "steps": steps,
                "costs": costs,
                "gems": gems,
                "item": item_code,
                "itemName": self.catalog.item_name(item_code) if item_code else None,
                "itemIcon": self._asset_url("items", "%s.png" % str(item_code).lower()) if item_code else None,
                "itemHave": item_have,
                "forcePerRevision": limit.get("forcePerRevision"),
                "riche": riche,
            },
            "evolve": {
                "policy": rules.get("policy"),
                "chain": chain,
                "chainIndex": chain.index(card.get("cardId")) if card.get("cardId") in chain else -1,
                "nextCard": next_card,
                "nextName": next_master.get("name"),
                "nextRank": next_master.get("rank"),
                "cost": evolve_cost,
                "levelOk": level_ok,
                "slotsOk": all_slots,
                "slots": slots,
                "forcePerSlot": rules.get("forcePerSlot"),
                "riche": riche,
            },
        }

    def _op_awake_limit(self, profile, op, _force, extra):
        awaken = self.awakening_catalog()
        limit = awaken.get("limitBreak") or {}
        card = self._find_card_row(profile, op.get("userCardId"))
        revision = int(card.get("revision") or 0)
        count = int(op.get("count") or 1)
        if count < 1:
            raise ValidationError("count 必须 ≥ 1", code="invalid_value")
        target = min(3, revision + count)
        if target <= revision:
            return
        gained = target - revision
        card["revision"] = target
        if self._is_current_card(profile, card):
            self._sync_forces(profile, gained * int(limit.get("forcePerRevision") or 500), extra)

    def _op_awake_set(self, profile, op, _force, extra):
        awaken = self.awakening_catalog()
        limit = awaken.get("limitBreak") or {}
        card = self._find_card_row(profile, op.get("userCardId"))
        revision = int(card.get("revision") or 0)
        value = op.get("value")
        if not isinstance(value, int) or value < 0 or value > 3:
            raise ValidationError("revision 必须是 0-3", code="invalid_value")
        if value == revision:
            return
        card["revision"] = value
        if self._is_current_card(profile, card):
            self._sync_forces(profile, (value - revision) * int(limit.get("forcePerRevision") or 500), extra)

    def _op_awake_slot(self, profile, op, _force, extra):
        """设置（或清除）觉醒槽位旗标；升星判定用 customized1..6。"""
        card = self._find_card_row(profile, op.get("userCardId"))
        awaken = self.awakening_catalog()
        master = (awaken.get("cards") or {}).get(str(card.get("cardId"))) or {}
        slots = {int(slot.get("target")) for slot in master.get("customize") or []}
        targets = op.get("targets")
        if targets is None:
            targets = sorted(slots)
        if not isinstance(targets, list):
            raise ValidationError("targets 必须是数组", code="invalid_value")
        value = bool(op.get("value", True))
        per_slot = int((awaken.get("awakening") or {}).get("forcePerSlot") or 200)
        flipped = 0
        for target in targets:
            target = int(target)
            if target not in slots:
                raise ValidationError("卡片 %s 没有觉醒槽位 %s" % (card.get("cardId"), target),
                                      code="path_missing")
            current = card.get("customized%d" % target)
            key = "state.userCardList[%d].customized%d" % (profile["state"]["userCardList"].index(card), target)
            if value and current is not True:
                card["customized%d" % target] = True
                extra.add(key)
                flipped += 1
            elif not value and current is True:
                card["customized%d" % target] = False
                extra.add(key)
                flipped -= 1
        if flipped and self._is_current_card(profile, card):
            self._sync_forces(profile, flipped * per_slot, extra)

    def doppels_catalog(self):
        return self._data("doppels.json", {"charaDoppel": {}})

    def doppel_view(self, chara_id):
        """魔女化身解锁状态：存档里 userDoppelList 有对应 doppelId 即为已解锁。"""
        meta = (self.doppels_catalog().get("charaDoppel") or {}).get(str(chara_id)) or {}
        doppel_id = meta.get("doppelId")
        rows = [row for row in self.rows("userDoppelList")
                if doppel_id and str(row.get("doppelId")) == str(doppel_id)]
        return {
            "doppelId": doppel_id,
            "name": meta.get("name"),
            "title": meta.get("title"),
            "description": meta.get("description"),
            "cardId": meta.get("cardId"),
            "unlocked": bool(rows),
            "rows": len(rows),
        }

    def formations_catalog(self):
        return self._data("formations.json", {"formations": {}})

    def formation_meta(self, formation_id):
        return (self.formations_catalog().get("formations") or {}).get(str(formation_id)) or {}

    def formation_owned(self, profile, formation_id):
        return any(str(row.get("formationSheetId")) == str(formation_id)
                   for row in profile["state"].get("userFormationSheetList") or [])

    def formations_view(self):
        owned = {str(row.get("formationSheetId")) for row in self.rows("userFormationSheetList")}
        used = {}
        for deck in self.rows("userDeckList"):
            key = str(deck.get("formationSheetId"))
            used.setdefault(key, []).append(deck.get("name") or ("队伍 %s" % deck.get("deckType")))
        rows = []
        for key, meta in (self.formations_catalog().get("formations") or {}).items():
            rows.append({
                "formationSheetId": meta.get("id"),
                "name": meta.get("name"),
                "description": meta.get("description"),
                "slots": meta.get("slots") or [],
                "skills": meta.get("skills") or {},
                "owned": key in owned,
                "usedBy": used.get(key, []),
            })
        rows.sort(key=lambda item: item.get("formationSheetId") or 0)
        return {
            "rows": rows,
            "total": len(rows),
            "ownedCount": sum(1 for row in rows if row["owned"]),
        }

    def _op_formation_add(self, profile, op, _force, extra):
        formation_id = _int(op.get("formationSheetId"), "formationSheetId", 1)
        if not self.formation_meta(formation_id):
            raise ValidationError("没有阵型 %s" % formation_id, code="path_missing")
        if not self.board("deck", profile).add_formation(formation_id, self.stamp()):
            raise ValidationError("这个阵型已经获取了", code="already_present")
        extra.add("state.userFormationSheetList")

    def _op_formation_remove(self, profile, op, _force, extra):
        formation_id = _int(op.get("formationSheetId"), "formationSheetId", 1)
        for deck in profile["state"].get("userDeckList") or []:
            if str(deck.get("formationSheetId")) == str(formation_id):
                raise ValidationError("阵型 %s 正被「%s」使用，先换掉再取消获取"
                                      % (formation_id, deck.get("name") or deck.get("deckType")),
                                      code="formation_in_use")
        rows = profile["state"].get("userFormationSheetList") or []
        target = None
        for row in rows:
            if str(row.get("formationSheetId")) == str(formation_id):
                target = row
                break
        if target is None:
            raise ValidationError("这个阵型还没获取", code="path_missing")
        rows.remove(target)
        extra.add("state.userFormationSheetList")

    def _op_deck_formation(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        formation_id = _int(op.get("formationSheetId"), "formationSheetId", 1)
        meta = self.formation_meta(formation_id)
        if not meta:
            raise ValidationError("没有阵型 %s" % formation_id, code="path_missing")
        if not self.formation_owned(profile, formation_id):
            raise ValidationError("阵型 %s 还没获取，先获取再用" % formation_id, code="formation_not_owned")
        slots = sorted(meta.get("slots") or [])
        if len(slots) < 5:
            raise ValidationError("阵型 %s 的格子不足 5 个" % formation_id, code="formation_slots_invalid")
        deck["formationSheetId"] = formation_id
        for index in range(1, 5):
            deck["questPositionId%d" % index] = slots[index - 1]
        deck["questPositionHelper"] = slots[4]
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    def _op_deck_helper(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        position = _int(op.get("position"), "position", 1, 9)
        formation_id = deck.get("formationSheetId")
        meta = self.formation_meta(formation_id)
        slots = sorted(meta.get("slots") or [])
        if slots and position not in slots:
            raise ValidationError("阵型 %s 没有第 %s 个格子" % (formation_id, position),
                                  code="deck_position_invalid")
        used = {deck.get("questPositionId%d" % index) for index in range(1, 5)}
        if position in used:
            raise ValidationError("第 %s 个格子已经有上阵角色了" % position, code="deck_position_taken")
        deck["questPositionHelper"] = position
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    def stories_catalog(self):
        return self._data("stories.json", {"sections": {}, "byChara": {}})

    def reward_text(self, reward, chara_id=None):
        """首通奖励翻成中文：道具查 itemList，结晶查 pieceList，魔女化身查 doppelList，衣装查衣装表。"""
        if not isinstance(reward, dict):
            return None
        kind = reward.get("presentType")
        quantity = reward.get("quantity") or 0
        if kind == "ITEM":
            name = self.catalog.item_name(reward.get("itemId"))
        elif kind in ("PIECE", "MAXPIECE"):
            name = self.catalog.piece_name(reward.get("pieceId") or reward.get("genericId"))
        elif kind == "DOPPEL":
            name = self.catalog.doppel_name(reward.get("genericId")) or reward.get("displayName")
        elif kind == "LIVE2D":
            owner = reward.get("genericId") or chara_id
            live2d_id = str(reward.get("genericCode") or "").zfill(2)
            costume = (self._costume_entry(owner, live2d_id) or {}).get("name")
            name = ("%s的衣装【%s】" % (self.catalog.chara_name(owner), costume)) if costume \
                else (reward.get("displayName") or "衣装")
        elif kind == "GEM":
            name = "命运宝石"
        else:
            name = reward.get("displayName") or kind
        return {"kind": kind, "name": name, "quantity": quantity}

    def stories_view(self, chara_id):
        """角色剧情（CHARA）与衣装剧情（COSTUME）：段 + 段内任务 + 存档里的通关状态。"""
        data = self.stories_catalog()
        meta_all = data.get("sections") or {}
        bucket = (data.get("byChara") or {}).get(str(chara_id)) or {}
        section_rows = {str(row.get("sectionId")): row for row in self.rows("userSectionList")}
        quest_rows = {str(row.get("questBattleId")): row for row in self.rows("userQuestBattleList")}

        def pack(section_id):
            meta = meta_all.get(str(section_id)) or {}
            quests = []
            for qid in meta.get("questBattleIds") or []:
                row = quest_rows.get(str(qid)) or {}
                quests.append({
                    "questBattleId": qid,
                    "present": bool(row),
                    "cleared": row.get("cleared") is True,
                    "missions": [row.get("missionStatus%d" % i) for i in range(1, 4)],
                })
            section_row = section_rows.get(str(section_id)) or {}
            live2d_id = meta.get("live2dId")
            costume_name = None
            if live2d_id:
                costume_name = (self._costume_entry(chara_id, live2d_id) or {}).get("name")
            board = self.progress(self.profile)
            requirements = board.story_requirements(section_id)
            return {
                "sectionId": int(section_id),
                "title": meta.get("title"),
                "message": meta.get("message"),
                "area": meta.get("area"),
                "ap": meta.get("ap"),
                "difficulty": meta.get("difficulty"),
                "live2dId": live2d_id,
                "costumeName": costume_name,
                "reward": self.reward_text(meta.get("clearReward"), chara_id),
                "present": bool(section_row),
                "canPlay": section_row.get("canPlay"),
                "cleared": section_row.get("cleared") is True,
                # 能否编辑：条件不全就不许点通关，界面把缺的条件列出来
                "open": all(item["ok"] for item in requirements),
                "requirements": requirements,
                "quests": quests,
            }

        chara_rows = [pack(sid) for sid in bucket.get("chara") or []]
        costume_rows = [pack(sid) for sid in bucket.get("costume") or []]
        return {
            "chara": chara_rows,
            "costume": costume_rows,
            "charaCleared": sum(1 for row in chara_rows if row["cleared"]),
            "costumeCleared": sum(1 for row in costume_rows if row["cleared"]),
        }

    def pieces_detail_catalog(self):
        return self._data("pieces-detail.json", {"pieces": {}})

    MATERIAL_PIECES = (1147, 1148, 1297, 1298)

    def materials_view(self):
        """结晶强化 / 突破用的素材（记忆结晶回路、限制解除器等），按实例数计量。"""
        rows = []
        for piece_id in self.MATERIAL_PIECES:
            meta = self.catalog.piece(piece_id)
            instances = [row for row in self.rows("userPieceList")
                         if str(row.get("pieceId")) == str(piece_id)]
            rows.append({
                "pieceId": piece_id,
                "name": meta.get("name"),
                "kind": meta.get("kind"),
                "count": len(instances),
                "icon": "/assets/pieces/%s.png" % piece_id,
            })
        return {"rows": rows}

    def _op_piece_material(self, profile, op, _force, extra):
        """把某个结晶的持有数量调到指定值（多了删、少了补新实例）。"""
        piece_id = _int(op.get("pieceId"), "pieceId", 1)
        count = _int(op.get("count"), "count", 0, 9999)
        board = self.board("piece", profile)
        instances = [row for row in board.pieces()
                     if str(row.get("pieceId")) == str(piece_id)]
        current = len(instances)
        if count == current:
            raise ValidationError("数量没变", code="already_present")
        if count > current:
            master = self.masters.piece(piece_id)
            if not master:
                raise ValidationError("结晶 %s 没有成长数据" % piece_id,
                                      code="missing_growth_master")
            stamp = self.stamp()
            for _offset in range(count - current):
                row = {
                    "userId": profile["state"]["gameUser"]["userId"],
                    "id": str(uuid.uuid4()),
                    "pieceId": piece_id,
                    "level": 1,
                    "experience": 0,
                    "lbCount": 0,
                    "attack": 0,
                    "defense": 0,
                    "hp": 0,
                    "protect": False,
                    "archive": 0,
                    "createdAt": stamp,
                }
                row.update(growth.piece_stats(master, 1, 0))
                board.add(row)
        else:
            for row in instances[count:]:
                board.remove(row.get("id"))
        extra.add("state.userPieceList")
        return {"pieceId": piece_id, "count": count}
    def piece_master_view(self, piece_id):
        """结晶的静态信息（未拥有也能看）：描述、技能、基础与满级数值。"""
        detail = (self.pieces_detail_catalog().get("pieces") or {}).get(str(piece_id)) or {}
        meta = self.catalog.piece(piece_id)
        master = self.masters.piece(piece_id)
        cap = None
        stats_max = None
        if master:
            try:
                cap = growth.piece_max_level(master.get("rank"), 0)
                stats_max = growth.piece_stats(master, cap, 0)
            except growth.GrowthError:
                cap = None
        return {
            "pieceId": int(piece_id) if str(piece_id).isdigit() else piece_id,
            "name": detail.get("name") or meta.get("name"),
            "rank": detail.get("rank") or meta.get("rank"),
            "type": detail.get("type") or meta.get("type"),
            "kind": detail.get("kind") or meta.get("kind"),
            "attribute": detail.get("attribute") or meta.get("attribute"),
            "description": detail.get("description") or meta.get("description"),
            "limitCharaIds": detail.get("limitCharaIds") or [],
            "limitCharaNames": [self.catalog.chara_name(cid) for cid in (detail.get("limitCharaIds") or [])],
            "skills": [
                dict(skill, unlockAt=(None if index == 0 else 4))
                for index, skill in enumerate(detail.get("skills") or [])
            ],
            "base": master,
            "maxLevel": cap,
            "statsAtMax": stats_max,
        }

    def piece_skills(self, piece_id, lb_count=0):
        """当前突破状态下生效的技能（满破 4 用第二个技能，否则第一个）。"""
        detail = (self.pieces_detail_catalog().get("pieces") or {}).get(str(piece_id)) or {}
        skills = detail.get("skills") or []
        index = 1 if int(lb_count or 0) >= 4 else 0
        active = skills[index] if index < len(skills) else (skills[0] if skills else None)
        return active, skills, index

    def pieces_view(self, query=None, offset=0, limit=200, rank=None, piece_type=None,
                    limit_mode=None, chara_id=None, sort=None, keyword=None, order=None):
        rows = []
        index = self.deck_index()
        for row in self.rows("userPieceList"):
            piece_id = row.get("pieceId")
            meta = self.catalog.piece(piece_id)
            master = self.masters.piece(piece_id)
            cap = None
            if master:
                try:
                    cap = growth.piece_max_level(master.get("rank"), row.get("lbCount") or 0)
                except growth.GrowthError:
                    cap = None
            detail = (self.pieces_detail_catalog().get("pieces") or {}).get(str(piece_id)) or {}
            limit_ids = detail.get("limitCharaIds") or []
            active, skills, skill_index = self.piece_skills(piece_id, row.get("lbCount") or 0)
            # 数值走离线覆盖区：offlinePieceStats 优先，原值不动
            piece_stats = self._offline_stats(row, False)
            rows.append({
                "skillTexts": [str(skill.get("description") or "") for skill in skills
                               if skill.get("description")],
                "id": row.get("id"),
                "pieceId": piece_id,
                "limitCharaIds": limit_ids,
                "limitCharaNames": [self.catalog.chara_name(cid) for cid in limit_ids],
                "name": meta.get("name"),
                "type": meta.get("type"),
                "kind": meta.get("kind"),
                "attribute": meta.get("attribute"),
                "rank": meta.get("rank") or (master or {}).get("rank"),
                "level": row.get("level"),
                "maxLevel": cap,
                "experience": row.get("experience"),
                "lbCount": row.get("lbCount"),
                "hp": piece_stats["effective"]["hp"],
                "attack": piece_stats["effective"]["attack"],
                "defense": piece_stats["effective"]["defense"],
                "offlineStats": piece_stats,
                "protect": row.get("protect"),
                "archive": row.get("archive"),
                "icon": "/assets/pieces/%s.png" % piece_id,
                "editable": bool(master),
                "decks": index.get(str(row.get("id")), []),
                "activeSkill": active,
                "activeSkillIndex": skill_index,
                "skillNames": [skill.get("name") for skill in skills if skill.get("name")],
                "path": "state.userPieceList[id=%s]" % row.get("id"),
            })
        ranks = sorted({row["rank"] for row in rows if row.get("rank")})
        types = sorted({row["type"] for row in rows if row.get("type")})
        if query:
            needle = query.lower()
            rows = [row for row in rows
                    if needle in str(row["pieceId"]) or needle in str(row["name"]).lower()]
        if keyword:
            needles = [part for part in keyword.replace("＆", "&").split("&") if part.strip()]
            needles = [part.strip().lower() for part in needles] or [keyword.strip().lower()]
            def matches(row):
                blob = " ".join([
                    str((row.get("activeSkill") or {}).get("name") or ""),
                    str((row.get("activeSkill") or {}).get("description") or ""),
                    " ".join(str(name or "") for name in row.get("skillNames") or []),
                    " ".join(str(text or "") for text in row.get("skillTexts") or []),
                ]).lower()
                return all(needle in blob for needle in needles)
            rows = [row for row in rows if matches(row)]
        if rank:
            rows = [row for row in rows if str(row.get("rank")) == str(rank)]
        if piece_type:
            rows = [row for row in rows if str(row.get("type")) == str(piece_type)]
        if limit_mode == "limited":
            rows = [row for row in rows if row.get("limitCharaIds")]
        elif limit_mode == "free":
            rows = [row for row in rows if not row.get("limitCharaIds")]
        if chara_id:
            rows = [row for row in rows
                    if not row.get("limitCharaIds")
                    or str(chara_id) in [str(item) for item in row["limitCharaIds"]]]
        desc = str(order or "desc").lower() != "asc"
        if sort in ("hp", "attack", "defense"):
            rows.sort(key=lambda row: ((row.get(sort) or 0) if not desc else -(row.get(sort) or 0),
                                       row.get("pieceId") or 0))
        elif sort == "level":
            rows.sort(key=lambda row: ((row.get("level") or 0) if not desc else -(row.get("level") or 0),
                                       row.get("pieceId") or 0))
        elif sort == "name":
            rows.sort(key=lambda row: (str(row.get("name") or ""), row.get("pieceId") or 0),
                      reverse=desc)
        elif sort == "rank":
            rows.sort(key=lambda row: (str(row.get("rank") or ""), row.get("pieceId") or 0),
                      reverse=desc)
        else:
            rows.sort(key=lambda row: (row.get("pieceId") or 0))
        return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset: offset + limit],
                "ranks": ranks, "types": types}

    def piece_detail(self, instance_id):
        row = None
        for candidate in self.rows("userPieceList"):
            if str(candidate.get("id")) == str(instance_id):
                row = candidate
                break
        if row is None:
            raise ValidationError("找不到记忆结晶: %r" % (instance_id,), code="path_missing")
        meta = self.catalog.piece(row.get("pieceId"))
        detail = (self.pieces_detail_catalog().get("pieces") or {}).get(str(row.get("pieceId"))) or {}
        master = self.masters.piece(row.get("pieceId"))
        cap = None
        if master:
            try:
                cap = growth.piece_max_level(master.get("rank"), row.get("lbCount") or 0)
            except growth.GrowthError:
                cap = None
        piece_stats = self._offline_stats(row, False)
        return {
            "id": row.get("id"),
            "pieceId": row.get("pieceId"),
            "name": detail.get("name") or meta.get("name"),
            "rank": detail.get("rank") or meta.get("rank"),
            "type": detail.get("type") or meta.get("type"),
            "kind": detail.get("kind"),
            "attribute": detail.get("attribute"),
            "description": detail.get("description") or meta.get("description"),
            "illustrator": detail.get("illustrator"),
            "limitCharaIds": detail.get("limitCharaIds") or [],
            "limitCharaNames": [self.catalog.chara_name(cid) for cid in (detail.get("limitCharaIds") or [])],
            "skills": [
                dict(skill, unlockAt=(None if index == 0 else 4),
                     active=(index == (1 if int(row.get("lbCount") or 0) >= 4 else 0)))
                for index, skill in enumerate(detail.get("skills") or [])
            ],
            "activeSkillIndex": 1 if int(row.get("lbCount") or 0) >= 4 else 0,
            "level": row.get("level"),
            "maxLevel": cap,
            "experience": row.get("experience"),
            "lbCount": row.get("lbCount"),
            "hp": piece_stats["effective"]["hp"],
            "attack": piece_stats["effective"]["attack"],
            "defense": piece_stats["effective"]["defense"],
            "offlineStats": piece_stats,
            "protect": row.get("protect"),
            "archive": row.get("archive"),
            "icon": "/assets/pieces/%s.png" % row.get("pieceId"),
            "editable": bool(master),
            "decks": self.deck_index().get(str(row.get("id")), []),
        }

    SUPPORT_POSITIONS = {1: "ALL", 2: "FIRE", 3: "WATER", 4: "TIMBER", 5: "LIGHT", 6: "DARK"}

    DECK_PIECE_RE = re.compile(r"^userPieceId(\d{2})(\d)$")

    def deck_piece_slots(self, deck):
        slots = {}
        for key, value in (deck or {}).items():
            match = self.DECK_PIECE_RE.match(key)
            if match and value:
                slots[(int(match.group(1)), int(match.group(2)))] = value
        return slots

    def deck_index(self):
        """结晶实例 id → 被编成到的队伍位置（带那个位置上的魔法少女）。"""
        cards = {str(row.get("id")): row for row in self.rows("userCardList")}
        index = {}
        for deck in self.rows("userDeckList"):
            name = deck.get("name") or ("队伍 %s" % deck.get("deckType"))
            for (member, slot), instance in self.deck_piece_slots(deck).items():
                card = cards.get(str(deck.get("userCardId%d" % member))) or {}
                card_id = card.get("cardId")
                master = self.masters.card(card_id) if card_id else None
                chara_id = (master or {}).get("charaNo")
                index.setdefault(str(instance), []).append({
                    "deckType": deck.get("deckType"),
                    "name": name,
                    "member": member,
                    "slot": slot,
                    "charaId": chara_id,
                    "charaName": self.catalog.chara_name(chara_id) if chara_id else None,
                    "userCardId": card.get("id"),
                    "face": ("/assets/faces/%s.png" % card_id) if card_id else None,
                })
        return index

    def decks_view(self):
        """任务编队 4 个可编辑位 + 支援位；支援编成（deckType 20）按 6 个属性槽展示。"""
        cards = {str(row.get("id")): row for row in self.rows("userCardList")}
        pieces = {str(row.get("id")): row for row in self.rows("userPieceList")}
        charas_by_card = {str(row.get("userCardId")): row for row in self.rows("userCharaList")}
        unlocked_doppels = {str(row.get("doppelId")) for row in self.rows("userDoppelList")}
        doppel_by_chara = {}
        for key, value in (self.doppels_catalog().get("charaDoppel") or {}).items():
            doppel_by_chara[str(key)] = value.get("doppelId")
        decks = []
        for deck in self.rows("userDeckList"):
            deck_type = deck.get("deckType")
            formation = self.formation_meta(deck.get("formationSheetId"))
            if not isinstance(deck_type, int):
                kind = "other"
            elif deck_type < 20:
                kind = "quest"
            elif deck_type == 20:
                kind = "support"
            elif deck_type == 21:
                kind = "arena"
            elif deck_type == 22:
                kind = "stage"
            else:
                kind = "other"

            members = []
            for index in range(1, 7 if kind == "support" else 5):
                user_card_id = deck.get("userCardId%d" % index)
                card = cards.get(str(user_card_id)) or {}
                chara_row = charas_by_card.get(str(user_card_id)) or {}
                card_id = card.get("cardId")
                master = self.masters.card(card_id) if card_id else None
                chara_id = (master or {}).get("charaNo")
                chara_meta = self.catalog.chara(chara_id) if chara_id else {}
                attribute = chara_meta.get("attribute")
                piece_rows = []
                piece_total = {"hp": 0, "attack": 0, "defense": 0}
                for slot in range(1, 6):
                    instance = deck.get("userPieceId%02d%d" % (index, slot))
                    if not instance:
                        continue
                    piece = pieces.get(str(instance)) or {}
                    pmeta = self.catalog.piece(piece.get("pieceId"))
                    rank = pmeta.get("rank")
                    piece_rows.append({
                        "slot": slot,
                        "id": instance,
                        "pieceId": piece.get("pieceId"),
                        "name": pmeta.get("name"),
                        "icon": "/assets/pieces/%s.png" % piece.get("pieceId"),
                        "rank": rank,
                        "rankStars": int(str(rank).replace("RANK_", "")) if str(rank).startswith("RANK_") else None,
                        "level": piece.get("level"),
                        "lbCount": piece.get("lbCount"),
                        "hp": piece.get("hp"),
                        "attack": piece.get("attack"),
                        "defense": piece.get("defense"),
                    })
                    for key in ("hp", "attack", "defense"):
                        piece_total[key] += int(piece.get(key) or 0)
                spirit = {
                    "hp": int(chara_row.get("addendHp") or 0),
                    "attack": int(chara_row.get("addendAttack") or 0),
                    "defense": int(chara_row.get("addendDefense") or 0),
                }
                bonus = self.attribute_bonus(attribute)
                capacity = max(1, min(4, 1 + int(card.get("revision") or 0)))
                base = {"hp": int(card.get("hp") or 0),
                        "attack": int(card.get("attack") or 0),
                        "defense": int(card.get("defense") or 0)}
                total = {key: base[key] + piece_total[key] + spirit[key] for key in base}
                doppel_id = doppel_by_chara.get(str(chara_id)) if chara_id else None
                members.append({
                    "slot": index,
                    "position": deck.get("questPositionId%d" % index),
                    "userCardId": user_card_id,
                    "cardId": card_id,
                    "charaId": chara_id,
                    "attribute": attribute,
                    "name": self.catalog.chara_name(chara_id) if chara_id else None,
                    "icon": ("/assets/cards/%s.png" % card_id) if card_id else None,
                    "face": ("/assets/faces/%s.png" % card_id) if card_id else None,
                    "rank": (master or {}).get("rank"),
                    "rankStars": int(str((master or {}).get("rank")).replace("RANK_", ""))
                    if str((master or {}).get("rank")).startswith("RANK_") else None,
                    "level": card.get("level"),
                    "magiaLevel": card.get("magiaLevel"),
                    "revision": card.get("revision"),
                    "doppelId": doppel_id,
                    "doppelUnlocked": bool(doppel_id and str(doppel_id) in unlocked_doppels),
                    "base": base,
                    "pieceBonus": piece_total,
                    "spiritBonus": spirit,
                    "attributeBonus": bonus,
                    "total": total,
                    "pieceCapacity": capacity,
                    "pieces": piece_rows,
                })

            if kind == "support":
                layout = []
                for member in members:
                    position = member.get("position")
                    layout.append(dict(member, kind="member" if member.get("userCardId") else "empty",
                                       attribute_name=self.SUPPORT_POSITIONS.get(position)
                                       if isinstance(position, int) else None))
                decks.append({
                    "deckType": deck_type,
                    "kind": kind,
                    "layout": layout,
                    "name": deck.get("name") or ("支援编成 %s" % deck_type),
                    "formationSheetId": None,
                    "formationName": None,
                    "formationSlots": [],
                    "helperPosition": None,
                    "helper": None,
                    "members": members,
                    "memberCount": sum(1 for member in members if member.get("userCardId")),
                    "pieceCount": sum(len(member["pieces"]) for member in members),
                    "editable": False,
                })
                continue

            def visual_index(slot):
                if not isinstance(slot, int):
                    return 99
                column = (slot - 1) // 3
                band = (slot - 1) % 3
                return (2 - band) * 3 + column

            formation_slots = sorted(formation.get("slots") or [])
            helper_position = deck.get("questPositionHelper")
            by_position = {}
            for member in members:
                position = member.get("position")
                if isinstance(position, int):
                    by_position[position] = member
            layout = []
            for slot in sorted(formation_slots, key=visual_index):
                if slot == helper_position:
                    layout.append({"kind": "helper", "slot": "helper", "position": slot,
                                   "label": "支援（好友）", "pieces": []})
                elif slot in by_position:
                    layout.append(dict(by_position[slot], kind="member"))
                else:
                    layout.append({"kind": "empty", "slot": None, "position": slot,
                                   "name": None, "pieces": []})
            for member in members:
                if member.get("userCardId") and member.get("position") not in formation_slots:
                    layout.append(dict(member, kind="member"))
            if not formation_slots:
                layout = [dict(member, kind="member") for member in members if member.get("userCardId")]
                layout.append({"kind": "helper", "slot": "helper",
                               "position": helper_position, "pieces": []})
            decks.append({
                "deckType": deck_type,
                "kind": kind,
                "layout": layout,
                "name": deck.get("name") or ("队伍 %s" % deck_type),
                "formationSheetId": deck.get("formationSheetId"),
                "formationName": formation.get("name"),
                "formationSlots": formation.get("slots") or [],
                "formationSkills": formation.get("skills") or {},
                "helperPosition": helper_position,
                "helper": {"slot": "helper", "position": helper_position,
                           "label": "支援（好友）"} if helper_position else None,
                "members": members,
                "memberCount": sum(1 for member in members if member.get("userCardId")),
                "pieceCount": sum(len(member["pieces"]) for member in members),
                "editable": kind == "quest",
            })
        decks.sort(key=lambda item: (item["deckType"] if isinstance(item["deckType"], int) else 99))
        return {"decks": decks, "total": len(decks)}
    def piece_catalog(self, query=None, offset=0, limit=50, rank=None, piece_type=None,
                      limit_mode=None, chara_id=None, sort=None, keyword=None, order=None):
        """全部已实装记忆结晶（可添加）。结晶可重复获取，因此只报已有数量，不阻止再添加。"""
        owned_count = {}
        for row in self.rows("userPieceList"):
            key = str(row.get("pieceId"))
            owned_count[key] = owned_count.get(key, 0) + 1
        rows = []
        for key, row in self.catalog.data["pieces"].items():
            name = row.get("name") or key
            if query:
                needle = query.lower()
                if needle not in key and needle not in str(name).lower():
                    continue
            if rank and str(row.get("rank")) != str(rank):
                continue
            if piece_type and str(row.get("type")) != str(piece_type):
                continue
            master = self.masters.piece(key)
            if not master:
                # 缺成长数据的结晶无法添加，也无法推算数值
                continue
            detail = (self.pieces_detail_catalog().get("pieces") or {}).get(str(key)) or {}
            limit_ids = detail.get("limitCharaIds") or []
            if limit_mode == "limited" and not limit_ids:
                continue
            if limit_mode == "free" and limit_ids:
                continue
            if chara_id and limit_ids and str(chara_id) not in [str(item) for item in limit_ids]:
                continue
            active, skills, skill_index = self.piece_skills(key, 0)
            stats_lv1 = None
            for level in (1,):
                try:
                    stats_lv1 = growth.piece_stats(master, level, 0)
                except growth.GrowthError:
                    stats_lv1 = None
            rows.append({
                "pieceId": int(key) if key.isdigit() else key,
                "skillTexts": [str(skill.get("description") or "") for skill in skills
                               if skill.get("description")],
                "name": name,
                "limitCharaIds": limit_ids,
                "limitCharaNames": [self.catalog.chara_name(cid) for cid in limit_ids],
                "type": row.get("type"),
                "rank": row.get("rank"),
                "attribute": row.get("attribute"),
                "owned": key in owned_count,
                "ownedCount": owned_count.get(key, 0),
                "addable": bool(master),
                "base": master,
                "statsLv1": stats_lv1,
                "statsMax": None,
                "maxLevel": None,
                "activeSkill": active,
                "skillNames": [skill.get("name") for skill in skills if skill.get("name")],
                "icon": "/assets/pieces/%s.png" % key,
            })
        rows.sort(key=lambda row: (str(row.get("name")), str(row.get("pieceId"))))

        def rank(item):
            if not query:
                return 0
            needle = query.lower()
            return 0 if str(item["pieceId"]) == needle else 1

        # 满级数值：RANK 满破 4 时的上限等级
        for item in rows:
            master = item.get("master") or self.masters.piece(item["pieceId"])
            if not master:
                continue
            try:
                cap = growth.piece_max_level(master.get("rank"), 4)
                item["maxLevel"] = cap
                item["statsMax"] = growth.piece_stats(master, cap, 4)
            except growth.GrowthError:
                item["maxLevel"] = None
                item["statsMax"] = None
            item.pop("master", None)

        if keyword:
            needles = [part for part in keyword.replace("＆", "&").split("&") if part.strip()]
            needles = [part.strip().lower() for part in needles] or [keyword.strip().lower()]
            def matches(item):
                blob = " ".join([
                    str((item.get("activeSkill") or {}).get("name") or ""),
                    str((item.get("activeSkill") or {}).get("description") or ""),
                    " ".join(str(name or "") for name in item.get("skillNames") or []),
                    " ".join(str(text or "") for text in item.get("skillTexts") or []),
                ]).lower()
                return all(needle in blob for needle in needles)
            rows = [item for item in rows if matches(item)]
        desc = str(order or "desc").lower() != "asc"
        if sort in ("hp", "attack", "defense"):
            field = sort

            def value(item):
                stats = item.get("statsMax") or item.get("statsLv1") or {}
                number = int(stats.get(field) or 0)
                return -number if desc else number

            rows.sort(key=lambda item: (value(item), str(item.get("pieceId"))))
        elif sort == "level":
            rows.sort(key=lambda item: (-(int(item.get("maxLevel") or 0))
                                        if desc else int(item.get("maxLevel") or 0),
                                        str(item.get("pieceId"))))
        elif sort == "name":
            rows.sort(key=lambda item: (str(item.get("name") or ""), str(item.get("pieceId"))),
                      reverse=desc)
        elif sort == "rank":
            rows.sort(key=lambda item: (str(item.get("rank") or ""), str(item.get("pieceId"))),
                      reverse=desc)

        ranks = sorted({str(item["rank"]) for item in rows if item.get("rank")})
        types = sorted({str(item["type"]) for item in rows if item.get("type")})
        rows.sort(key=rank)
        total = len(rows)
        return {"total": total, "offset": offset, "limit": limit, "rows": rows[offset: offset + limit],
                "ranks": ranks, "types": types}

    def quests_view(self, query=None, offset=0, limit=200, only=None):
        sections = {}
        for row in self.rows("userSectionList"):
            sections[str(row.get("sectionId"))] = row
        rows = []
        for row in self.rows("userQuestBattleList"):
            quest_id = str(row.get("questBattleId"))
            section_id = None
            for key in sections:
                if quest_id.startswith(key):
                    section_id = key
                    break
            meta = self.catalog.section(section_id) if section_id else {}
            rows.append({
                "questBattleId": row.get("questBattleId"),
                "sectionId": int(section_id) if section_id and section_id.isdigit() else section_id,
                "sectionTitle": meta.get("title"),
                "questType": meta.get("questType"),
                "cleared": row.get("cleared"),
                "clearCount": row.get("clearCount"),
                "rewardDone": row.get("rewardDone"),
                "maxDamage": row.get("maxDamage"),
                "missions": [row.get("missionStatus1"), row.get("missionStatus2"), row.get("missionStatus3")],
                "path": "state.userQuestBattleList[questBattleId=%s" % quest_id + "]",
            })
        if only == "cleared":
            rows = [row for row in rows if row["cleared"] is True]
        elif only == "uncleared":
            rows = [row for row in rows if row["cleared"] is not True]
        if query:
            needle = query.lower()
            rows = [row for row in rows
                    if needle in str(row["questBattleId"]) or needle in str(row["sectionTitle"] or "").lower()]
        rows.sort(key=lambda row: (row.get("questBattleId") or 0))
        return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset: offset + limit]}

    def sections_view(self, query=None, offset=0, limit=200):
        rows = []
        for row in self.rows("userSectionList"):
            meta = self.catalog.section(row.get("sectionId"))
            rows.append({
                "sectionId": row.get("sectionId"),
                "title": meta.get("title"),
                "area": meta.get("area"),
                "questType": meta.get("questType"),
                "canPlay": row.get("canPlay"),
                "cleared": row.get("cleared"),
                "path": "state.userSectionList[sectionId=%s]" % row.get("sectionId"),
            })
        if query:
            needle = query.lower()
            rows = [row for row in rows
                    if needle in str(row["sectionId"]) or needle in str(row["title"] or "").lower()
                    or needle in str(row["area"] or "").lower()]
        rows.sort(key=lambda row: (row.get("sectionId") or 0))
        return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset: offset + limit]}

    @staticmethod
    def _is_side_chapter(part, chapter_id):
        """第一部支线是 52..60，第二部支线是 71..81（主线是 11..20 / 21..33）。"""
        if part == 1:
            return int(chapter_id or 0) >= 50
        if part == 2:
            return int(chapter_id or 0) >= 70
        return False

    @classmethod
    def _chapter_group(cls, part, chapter_id):
        if part == 1:
            return "第一部 · 支线" if cls._is_side_chapter(part, chapter_id) else "第一部 · 主线"
        if part == 2:
            return "第二部 · 支线" if cls._is_side_chapter(part, chapter_id) else "第二部 · 主线"
        return "其他（外传 / 活动）"

    def chapters_view(self):
        """全部章节（来自 unlocks.json），带小节进度与是否有剧情树布局。"""
        data = self.unlocks_catalog()
        meta_chapters = data.get("chapters") or {}
        state_rows = {str(row.get("chapterId")): row for row in self.rows("userChapterList")}
        section_rows = {str(row.get("sectionId")): row for row in self.rows("userSectionList")}
        rows = []
        for key, meta in meta_chapters.items():
            local = self.catalog.chapter(meta.get("chapterId"))
            sections = meta.get("sections") or []
            required = meta.get("requiredSections") or []
            cleared = sum(1 for sid in sections
                          if (section_rows.get(str(sid)) or {}).get("cleared") is True)
            by_section = data.get("bySection") or {}
            quest_total = sum(len((by_section.get(str(sid)) or {}).get("requiredQuestIds") or [])
                             for sid in sections)
            required_cleared = sum(1 for sid in required
                                   if (section_rows.get(str(sid)) or {}).get("cleared") is True)
            state = state_rows.get(str(meta.get("chapterId"))) or {}
            rows.append({
                "chapterId": meta.get("chapterId"),
                "no": local.get("no") or meta.get("chapterNoForView"),
                "title": local.get("title") or meta.get("title"),
                "questType": local.get("questType") or meta.get("questType"),
                "partNo": meta.get("partNo"),
                "partLabel": self._chapter_group(meta.get("partNo"), meta.get("chapterId")),
                "isSideStory": self._is_side_chapter(meta.get("partNo"), meta.get("chapterId")),
                "chapterType": meta.get("chapterType"),
                "sectionCount": len(sections),
                "requiredCount": len(required),
                "requiredCleared": required_cleared,
                "hasQuests": quest_total > 0,
                "questTotal": quest_total,
                "layoutCount": len(meta.get("layout") or []),
                "present": bool(state),
                "cleared": state.get("cleared") is True,
                "clearedSections": cleared,
                "path": "state.userChapterList[chapterId=%s]" % meta.get("chapterId"),
            })
        rows.sort(key=lambda row: (row.get("partNo") or 0, row.get("chapterId") or 0))
        return {"total": len(rows), "rows": rows}

    def _op_section_clear(self, profile, op, _force, extra):
        """一个小节的通关状态（连带它的任务）。"""
        section_id = _int(op.get("sectionId"), "sectionId", 1)
        cleared = _bool(op.get("cleared"), "cleared")
        meta = self._story_meta(section_id)
        if not meta:
            raise ValidationError("找不到小节: %r" % (section_id,), code="path_missing")
        board = self.progress(profile)
        touched = 0
        if board.set_section(section_id, cleared=cleared, can_play=True if cleared else None):
            touched += 1
        for qid in meta.get("questBattleIds") or []:
            if board.set_quest(int(qid), cleared=cleared):
                touched += 1
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")
        return {"sectionId": section_id, "cleared": cleared, "touched": touched}
    def _story_graph(self, data):
        by_section = data.get("bySection") or {}
        successors = {}
        for key, row in by_section.items():
            for target in row.get("unlockSections") or []:
                successors.setdefault(str(int(target)), set()).add(int(key))
        return by_section, data.get("prerequisites") or {}, successors

    def _is_branch_section(self, data, section_id):
        rules = (data.get("bySection") or {}).get(str(section_id)) or {}
        chapter = (data.get("chapters") or {}).get(str(rules.get("chapterId"))) or {}
        return chapter.get("chapterType") == "BRANCH"

    # 剧情段的第一话：不允许锁定（见 _op_story_lock）。
    # 101101 是第一部的起点；其余各组的第一节由 _story_group_roots 按最小 sectionId 推出。
    ROOT_SECTIONS = (101101,)

    def _story_group_roots(self, data):
        """每一套剧情的第一话不能锁定：第一部主线 / 第一部支线 / 第二部主线 /
        第二部支线 各算一套；partNo=3 的每套外传各自算一套。"""
        groups = {}
        for key, chapter in (data.get("chapters") or {}).items():
            chapter_id = int(chapter.get("chapterId") or key)
            part = chapter.get("partNo")
            if part == 1:
                name = "p1-side" if self._is_side_chapter(part, chapter_id) else "p1-main"
            elif part == 2:
                name = "p2-side" if self._is_side_chapter(part, chapter_id) else "p2-main"
            else:
                name = "other-%s" % chapter_id
            groups.setdefault(name, []).append(chapter)
        roots = set(int(x) for x in self.ROOT_SECTIONS)
        for chapters in groups.values():
            sections = []
            for chapter in chapters:
                sections.extend(int(x) for x in chapter.get("sections") or [])
            if sections:
                roots.add(min(sections))
        return roots

    def section_detail(self, section_id):
        """三级页面：一节下面挂的任务（含三星状态）。"""
        data = self.unlocks_catalog()
        rules = (data.get("bySection") or {}).get(str(section_id)) or {}
        section_row = None
        for row in self.rows("userSectionList"):
            if str(row.get("sectionId")) == str(section_id):
                section_row = row
                break
        quest_rows = {str(row.get("questBattleId")): row for row in self.rows("userQuestBattleList")}
        graph = self.chapter_graph
        # 列出本节**全部**战斗，不只是通关判据。主线每节的挑战关（HARD）不在
        # requiredQuestIds 里，只列判据会让整批挑战关看不见、也没法编辑。
        required = {int(x) for x in rules.get("requiredQuestIds") or []}
        all_ids = graph.all_quests_of_section(section_id)
        if not all_ids:
            all_ids = sorted(required)
        quests = []
        for qid in all_ids:
            row = quest_rows.get(str(qid)) or {}
            node = graph.dep.quest(qid) or {}
            kind = node.get("type") or "NORMAL"
            quests.append({
                "questBattleId": int(qid),
                "present": bool(row),
                "cleared": row.get("cleared") is True,
                "clearCount": row.get("clearCount"),
                "missions": [row.get("missionStatus%d" % index) for index in range(1, 4)],
                # NORMAL = 普通关，HARD = 挑战关（同一个关卡的高难版本），
                # 其余（ENDLESS 等）原样透出，由前端按标签分组。
                "questBattleType": kind,
                "challenge": kind == "HARD",
                "required": int(qid) in required,
                "index": node.get("index"),
            })
        meta = self.catalog.section(section_id)
        return {
            "sectionId": int(section_id) if str(section_id).isdigit() else section_id,
            "title": meta.get("title") or ((rules.get("title") if isinstance(rules, dict) else None)),
            "area": meta.get("area"),
            "questType": meta.get("questType"),
            "present": bool(section_row),
            "canPlay": (section_row or {}).get("canPlay"),
            "cleared": (section_row or {}).get("cleared") is True,
            "lockable": int(section_id) not in self._story_group_roots(data),
            "quests": quests,
            "requires": [int(x) for x in (data.get("prerequisites") or {}).get(str(section_id)) or []],
            "unlocks": [int(x) for x in rules.get("unlockSections") or []],
        }

    def _op_story_unlock(self, profile, op, _force, extra):
        """解锁这一节：把它之前的所有前置小节一起解锁并通关。"""
        section_id = _int(op.get("sectionId"), "sectionId", 1)
        data = self.unlocks_catalog()
        by_section, prereq, _successors = self._story_graph(data)
        if str(section_id) not in by_section:
            raise ValidationError("没有这一节的解锁数据", code="path_missing")
        needed, stack = set(), [section_id]
        while stack:
            sid = stack.pop()
            for dep in prereq.get(str(sid)) or []:
                dep = int(dep)
                if dep not in needed:
                    needed.add(dep)
                    stack.append(dep)
        stamp = self.stamp()
        order = self._chapter_topology(data, sorted(needed | {section_id}))
        for sid in order:
            self._ensure_section(profile, sid, True, stamp)
            for qid in (by_section.get(str(sid)) or {}).get("requiredQuestIds") or []:
                self._ensure_quest(profile, qid, True, stamp)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")

    def _op_story_lock(self, profile, op, _force, extra):
        """锁定这一节：后续全部锁定，并把前一关设为未通关。"""
        section_id = _int(op.get("sectionId"), "sectionId", 1)
        data = self.unlocks_catalog()
        if section_id in self._story_group_roots(data):
            raise ValidationError("每一套剧情的第一话不能锁定", code="root_section_locked")
        by_section, prereq, _successors = self._story_graph(data)
        if str(section_id) not in by_section:
            raise ValidationError("没有这一节的解锁数据", code="path_missing")
        following, stack = set(), [section_id]
        while stack:
            sid = stack.pop()
            for child in (by_section.get(str(sid)) or {}).get("unlockSections") or []:
                child = int(child)
                if child not in following:
                    following.add(child)
                    stack.append(child)
        stamp = self.stamp()
        for sid in sorted(following | {section_id}):
            self._ensure_section(profile, sid, False, stamp, can_play=False)
            for qid in (by_section.get(str(sid)) or {}).get("requiredQuestIds") or []:
                self._ensure_quest(profile, qid, False, stamp)
        for dep in prereq.get(str(section_id)) or []:
            self._ensure_section(profile, int(dep), False, stamp)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")

    def unlocks_catalog(self):
        return self._data("unlocks.json", {"bySection": {}, "prerequisites": {}, "chapters": {}})

    def _chapter_topology(self, data, section_ids):
        """按 unlocks.json 的前置关系做拓扑排序；成环时按 sectionId 收尾，不会死循环。"""
        ids = [int(x) for x in section_ids]
        idset = set(ids)
        prereq = data.get("prerequisites") or {}
        order, done, visiting = [], set(), set()

        def visit(sid):
            if sid in done:
                return
            if sid in visiting:
                return
            visiting.add(sid)
            for dep in prereq.get(str(sid)) or []:
                dep = int(dep)
                if dep in idset:
                    visit(dep)
            visiting.discard(sid)
            done.add(sid)
            order.append(sid)

        for sid in sorted(ids):
            visit(sid)
        return order

    def chapter_map(self, chapter_id):
        """分支章的剧情树：坐标 + 连线 + 每节状态（游戏里 MainQuestBranch 用的就是这套数据）。"""
        data = self.unlocks_catalog()
        chapter = (data.get("chapters") or {}).get(str(chapter_id))
        if not chapter:
            raise ValidationError("没有章节 %s 的数据" % chapter_id, code="path_missing")
        layout = chapter.get("layout") or []
        if not layout:
            # 线性章：没有坐标，按小节顺序列出
            for sid in chapter.get("sections") or []:
                meta = self.catalog.section(sid)
                layout.append({"sectionId": sid, "title": meta.get("title"), "x": None, "y": None,
                               "connect": [], "iconId": None, "parameter": None, "secret": False})
        section_rows = {str(row.get("sectionId")): row for row in self.rows("userSectionList")}
        quest_rows = {str(row.get("questBattleId")): row for row in self.rows("userQuestBattleList")}
        by_section = data.get("bySection") or {}
        prereq = data.get("prerequisites") or {}
        required_ids = set(int(x) for x in chapter.get("requiredSections") or [])
        nodes = []
        placed_ids = set()
        for item in layout:
            sid = str(item.get("sectionId"))
            placed_ids.add(sid)
            section_row = section_rows.get(sid) or {}
            rules = by_section.get(sid) or {}
            quests = []
            for qid in rules.get("requiredQuestIds") or []:
                row = quest_rows.get(str(qid)) or {}
                quests.append({"questBattleId": qid, "present": bool(row),
                               "cleared": row.get("cleared") is True})
            local = self.catalog.section(item.get("sectionId"))
            nodes.append({
                "sectionId": item.get("sectionId"),
                "title": (local or {}).get("title") or item.get("title"),
                "x": item.get("x"),
                "y": item.get("y"),
                "connect": item.get("connect") or [],
                "iconId": item.get("iconId"),
                "parameter": item.get("parameter"),
                "secret": bool(item.get("secret")),
                "present": bool(section_row),
                "canPlay": section_row.get("canPlay"),
                "cleared": section_row.get("cleared") is True,
                "questCount": len(quests),
                "questCleared": sum(1 for quest in quests if quest["cleared"]),
                "requires": [int(x) for x in (prereq.get(sid) or [])],
                "unplaced": False,
                "required": int(item.get("sectionId")) in required_ids,
            })
        # 没有地图坐标的小节也要列出来（游戏里它们不在地图上）
        for sid_value in chapter.get("sections") or []:
            sid = str(int(sid_value))
            if sid in placed_ids:
                continue
            section_row = section_rows.get(sid) or {}
            rules = by_section.get(sid) or {}
            quests = []
            for qid in rules.get("requiredQuestIds") or []:
                row = quest_rows.get(str(qid)) or {}
                quests.append({"questBattleId": qid, "present": bool(row),
                               "cleared": row.get("cleared") is True})
            local = self.catalog.section(int(sid_value))
            nodes.append({
                "sectionId": int(sid_value),
                "title": (local or {}).get("title"),
                "x": None,
                "y": None,
                "connect": [],
                "iconId": None,
                "parameter": None,
                "secret": False,
                "present": bool(section_row),
                "canPlay": section_row.get("canPlay"),
                "cleared": section_row.get("cleared") is True,
                "questCount": len(quests),
                "questCleared": sum(1 for quest in quests if quest["cleared"]),
                "requires": [int(x) for x in (prereq.get(sid) or [])],
                "unplaced": True,
                "required": int(sid_value) in required_ids,
            })
        if nodes:
            xs = [node["x"] for node in nodes if isinstance(node.get("x"), int)]
            ys = [node["y"] for node in nodes if isinstance(node.get("y"), int)]
            bounds = {"minX": min(xs) if xs else 0, "maxX": max(xs) if xs else 0,
                      "minY": min(ys) if ys else 0, "maxY": max(ys) if ys else 0,
                      "pixel": (max(xs) > 200 if xs else False)}
        else:
            bounds = {"minX": 0, "maxX": 0, "minY": 0, "maxY": 0, "pixel": False}
        return {
            "chapterId": chapter_id,
            "title": (self.catalog.chapter(chapter_id) or {}).get("title") or chapter.get("title"),
            "chapterNoForView": (self.catalog.chapter(chapter_id) or {}).get("no")
            or chapter.get("chapterNoForView"),
            "chapterType": chapter.get("chapterType"),
            "partNo": chapter.get("partNo"),
            "nodeCount": len(nodes),
            "hasQuests": any(node.get("questCount") for node in nodes),
            "hasLayout": any(isinstance(node.get("x"), int) and isinstance(node.get("y"), int)
                             for node in nodes),
            "nodes": nodes,
            "bounds": bounds,
            "order": self._chapter_topology(data, [item.get("sectionId") for item in layout]),
        }

    # ---- 事实层写入：唯一实现，章/话/节/战斗/活动全部走这里

    def _section_prefix(self, profile, stamp, can_play=None):
        user = profile["state"].get("gameUser") or {}
        data = {"canPlay": True if can_play is None else bool(can_play)}
        if user.get("userId"):
            data["userId"] = user["userId"]
        if stamp:
            data["createdAt"] = stamp
        return data

    def _quest_prefix(self, profile, stamp):
        user = profile["state"].get("gameUser") or {}
        data = {"cleared": False, "clearCount": 0, "rewardDone": False,
                "maxDamage": 0, "missionStatus1": MISSION_NOT_CLEAR,
                "missionStatus2": MISSION_NOT_CLEAR, "missionStatus3": MISSION_NOT_CLEAR}
        if user.get("userId"):
            data["userId"] = user["userId"]
        if stamp:
            data["createdAt"] = stamp
        return data

    def _ensure_section(self, profile, section_id, cleared, stamp, can_play=None,
                        extra=None):
        board = self.progress(profile, stamp)
        want_play = can_play
        if want_play is None:
            want_play = True if cleared else None
        changed = board.set_section(section_id, cleared=cleared, can_play=want_play)
        if changed and extra is not None:
            extra.add("state.userSectionList")
        return changed

    def _ensure_quest(self, profile, quest_id, cleared, stamp, extra=None,
                      missions=None):
        board = self.progress(profile, stamp)
        changed = board.set_quest(quest_id, cleared=cleared, missions=missions,
                                  clear_count=(1 if cleared else 0) if cleared else None)
        if changed and extra is not None:
            extra.add("state.userQuestBattleList")
        return changed
    def _op_chapter_clear(self, profile, op, _force, extra):
        """整章通关 / 回退。

        通关：先补齐全部前置章（不能跳过序章直接通第 1 章）。
        回退：本章 + 全部后继章一起退（链条一断，后面的解锁依据就没了）。
        两个方向都只改事实层，章节状态由 sync_progress 唯一推导。
        """
        chapter_id = _int(op.get("chapterId"), "chapterId", 1)
        cleared = _bool(op.get("cleared"), "cleared")
        graph = self.chapter_graph
        if str(chapter_id) not in graph.chapters:
            raise ValidationError("没有章节 %s 的数据" % chapter_id, code="path_missing")
        board = self.progress(profile)
        # 归一化管道：章级操作映射到战斗锚点，然后 链扩展 → 推导 → 清理。
        outcome = board.apply('chapter', chapter_id, cleared)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")
        extra.add("state.userChapterList")
        return {"chapterId": chapter_id, "cleared": cleared,
                "sections": outcome.get('touched', 0),
                "anchor": outcome.get('anchor'),
                "prerequisites": len(graph.ancestors_of(chapter_id)) if cleared else 0,
                "followers": len(graph.descendants_of(chapter_id)) if not cleared else 0,
                "outcome": outcome}
    def _op_chapter_unlock(self, profile, op, _force, extra):
        """整章解锁已移除。

        解锁必须靠前置关卡真实通关：能开下一章的入口，只能由「本章小节全部通关」
        这个事实推出，不能直接写 canPlay。这里保留入口只为给出明确错误。
        """
        raise ValidationError(
            "整章解锁已移除：解锁必须由前面的关卡通关自动推出来",
            code="unlock_removed")

    CHALLENGE_TABLES = (
        ("userDailyChallengeList", "每日挑战"),
        ("userLimitedChallengeList", "限时挑战"),
        ("userTotalChallengeList", "累计挑战"),
        ("userDoppelChallengeList", "魔女化身挑战"),
    )

    def challenge_catalog(self):
        """数据包里的挑战定义（tools/build_challenge_catalog.py 聚合），count 是官方目标次数。"""
        if getattr(self, "_challenge_catalog_cache", None) is None:
            path = os.path.join(_DATA_DIR, "challenges.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._challenge_catalog_cache = json.load(handle).get("challenges") or {}
            except Exception:
                self._challenge_catalog_cache = {}
        return self._challenge_catalog_cache

    def challenges_view(self, include_unknown=False):
        """挑战：目标次数只取官方 challenge master 的 count；没有定义就不显示目标，不做文案解析。"""
        catalog = self.challenge_catalog()
        out = []
        hidden = 0
        without_target = 0
        for table, label in self.CHALLENGE_TABLES:
            rows = []
            for row in self.rows(table):
                challenge_id = row.get("challengeId")
                master = catalog.get(str(challenge_id)) or {}
                text = self.catalog.challenge_text(table, challenge_id) or master.get("displayName")
                if not text and not include_unknown:
                    hidden += 1
                    continue
                target = master.get("count") if isinstance(master.get("count"), int) else None
                if target is None:
                    without_target += 1
                rows.append({
                    "challengeId": challenge_id,
                    "text": text,
                    "label": text or "条件未收录",
                    "known": bool(text),
                    "target": target,
                    "targetSource": "challenge.count" if target is not None else None,
                    "bean": master.get("bean"),
                    "clearedCount": row.get("clearedCount"),
                    "count": row.get("count"),
                    "update": row.get("update"),
                    "receivedAt": row.get("receivedAt"),
                    "clearedAt": row.get("clearedAt"),
                    "path": "state.%s[challengeId=%s]" % (table, challenge_id),
                })
            rows.sort(key=lambda item: (item.get("challengeId") or 0))
            out.append({"table": table, "label": label, "total": len(rows), "rows": rows})
        return {"groups": out, "hiddenUnknown": hidden, "withoutTarget": without_target}

    def _op_battle_clear(self, profile, op, _force, extra):
        """脱战：清掉进行中的战斗会话与待结算的战斗结果 id，不动已结算记录与奖励。

        死档常见原因就是异常退出后 battleSession 与 userQuestBattleResultId 残留，
        游戏每次启动都要求续战或结算。
        """
        session = profile.get("battleSession")
        result_id = (profile.get("state", {}).get("gameUser") or {}).get("userQuestBattleResultId")
        if not session and not result_id:
            raise ValidationError("当前没有进行中的战斗", code="no_pending_battle")
        profile["battleSession"] = None
        extra.add("battleSession")
        if result_id:
            profile["state"]["gameUser"]["userQuestBattleResultId"] = None
            extra.add("state.gameUser.userQuestBattleResultId")
        if op.get("clearReceipts"):
            profile["battleReceipts"] = []
            extra.add("battleReceipts")

    def gifts_view(self):
        """gift 是养成素材：全部已实装素材都列出（未拥有显示 0），按官方 ID 段分组。"""
        owned = {}
        for row in self.rows("userGiftList"):
            owned[str(row.get("giftId"))] = row
        ids = set(self.catalog.data["gifts"].keys()) | set(owned.keys())
        buckets = {}
        for key in ids:
            gift_id = int(key) if str(key).isdigit() else key
            row = owned.get(str(key)) or {}
            label = "未归类"
            for start, end, name in GIFT_GROUPS:
                if isinstance(gift_id, int) and start <= gift_id <= end:
                    label = name
                    break
            buckets.setdefault(label, []).append({
                "giftId": gift_id,
                "name": self.catalog.gift_name(key),
                "quantity": row.get("quantity") if row else 0,
                "total": row.get("total") if row else 0,
                "owned": bool(row),
                "createdAt": row.get("createdAt"),
                "path": "state.userGiftList[giftId=%s]" % gift_id,
                "icon": "/assets/gifts/%s.png" % key,
            })
        order = [name for _s, _e, name in GIFT_GROUPS] + ["未归类"]
        groups = []
        for name in order:
            if name in buckets:
                buckets[name].sort(key=lambda row: (row.get("giftId") or 0))
                groups.append({"label": name, "rows": buckets[name], "total": len(buckets[name])})
        return {"groups": groups, "total": sum(group["total"] for group in groups)}

    def gift_catalog(self, query=None, limit=60):
        owned = {str(row.get("giftId")) for row in self.rows("userGiftList")}
        rows = []
        for key, name in self.catalog.data["gifts"].items():
            if query and query.lower() not in key and query.lower() not in str(name).lower():
                continue
            rows.append({"giftId": int(key) if key.isdigit() else key, "name": name,
                         "owned": key in owned,
                         "icon": "/assets/gifts/%s.png" % key})
            if len(rows) >= limit:
                break
        rows.sort(key=lambda row: str(row.get("giftId")))
        return {"rows": rows}

    def status_view(self):
        rows = []
        for row in self.rows("userStatusList"):
            status_id = row.get("statusId")
            meta = STATUS_META.get(status_id) or {}
            rows.append({
                "statusId": status_id,
                "label": self.catalog.status_label(status_id),
                "point": row.get("point"),
                "checkPeriod": row.get("checkPeriod"),
                "periodicPoint": row.get("periodicPoint"),
                "checkedAt": row.get("checkedAt"),
                "maxOf": meta.get("max"),
                "path": "state.userStatusList[statusId=%s]" % status_id,
            })
        rows.sort(key=lambda row: str(row["statusId"]))
        item_rows = {str(row.get("itemId")): row for row in self.rows("userItemList")}
        medals = []
        for code, meta in sorted((self.catalog.data.get("items") or {}).items()):
            if not (code.startswith("EVENT_GROUPBATTLE_") and code.endswith("_COIN")):
                continue
            row = item_rows.get(code) or {}
            medals.append({
                "itemId": code,
                "name": (meta or {}).get("name") or code,
                "quantity": int(row.get("quantity") or 0),
                "eventId": code.split("_")[2] if len(code.split("_")) > 2 else "",
            })
        user_row = self.state.get("user") or {}
        game_user = self.state.get("gameUser") or {}
        return {"rows": rows, "groupBattleMedals": medals, "player": {
            "loginName": user_row.get("loginName"),
            "comment": game_user.get("comment"),
            "userId": game_user.get("userId"),
            "level": game_user.get("level"),
            "riche": game_user.get("riche"),
        }}

    # ------------------------------------------------------------ 多级分组（部 → 章 → 话 → 任务）

    QUEST_TYPE_LABELS = [
        ("MAIN", "主线剧情"),
        ("SUB", "支线剧情"),
        ("CHARA", "角色剧情"),
        ("COSTUME", "装扮剧情"),
        ("ENHANCEMENT_AROUSAL", "强化剧情"),
        ("COMPOSE", "合成"),
        ("MATERIAL", "素材"),
    ]

    # 部段（sectionId 前 3 位）→ 部标题。
    # 依据：101 段的章 7/8/9 与 chapterList 的 NORMALSECTIONID=101718/101881/101972 对应，
    # 章号→chapterId = 10+N 全部落在「第1章..第10章」；102 段章号 0 的 5 个小节对应 chapterList 21「序章」，
    # 章号 N→chapterId = 21+N 全部落在「第1章..第12章」。103/104 段在 chapterList 里没有对应章号序列，
    # 标签直接标明部段编号，不用推测的篇名。
    STORY_PARTS = {
        "101": {"label": "第1部", "order": 1, "chapter_base": 10},
        "102": {"label": "第2部", "order": 2, "chapter_base": 21},
        "103": {"label": "外传篇（部段 103）", "order": 3, "chapter_base": None},
        "104": {"label": "外传篇（部段 104）", "order": 4, "chapter_base": None},
    }

    def _section_layout(self):
        """部段 + 章号 → 该章首个话的标题，用作没有官方章名时的兜底标签。"""
        if getattr(self, "_layout_cache", None) is not None:
            return self._layout_cache
        layout = {}
        for key, row in self.catalog.data["sections"].items():
            text = str(key)
            if len(text) < 4:
                continue
            prefix, index = text[:3], text[3]
            bucket = layout.setdefault(prefix, {})
            current = bucket.get(index)
            if current is None or int(text) < current[0]:
                bucket[index] = (int(text), row.get("title"))
        self._layout_cache = layout
        return layout

    def _chapter_index(self, section_id):
        text = str(section_id or "")
        if len(text) == 6:
            return int(text[3])
        if len(text) == 7:
            return int(text[3:5])
        return None

    def _locate(self, section_id, quest_type):
        """返回 (part_key, part_label, part_order, chapter_key, chapter_label, chapter_order)。"""
        text = str(section_id or "")
        prefix = text[:3]
        index = self._chapter_index(text)

        spec = self.STORY_PARTS.get(prefix)
        if spec and index is not None:
            base = spec["chapter_base"]
            if base is not None:
                chapter_id = base + index
                meta = self.catalog.chapter(chapter_id)
                if meta.get("title"):
                    label = "%s %s" % (meta.get("no") or ("第%d章" % chapter_id), meta.get("title"))
                    return ("part:" + prefix, spec["label"], spec["order"] * 1000,
                            "part:%s/ch:%d" % (prefix, chapter_id), label, chapter_id)
            layout = self._section_layout().get(prefix, {})
            first = layout.get(str(index))
            if first and first[1]:
                label = "第%d章 · %s" % (index, first[1])
                return ("part:" + prefix, spec["label"], spec["order"] * 1000,
                        "part:%s/ch:%d" % (prefix, index), label, index)

        for position, (type_key, type_label) in enumerate(self.QUEST_TYPE_LABELS):
            if type_key == quest_type:
                return ("type:" + type_key, type_label, 8000 + position, "type:%s/all" % type_key,
                        type_label, position)
        label = "活动 / 其他" if quest_type is None else str(quest_type)
        return ("type:%s" % (quest_type or "EVENT"), label, 8500, "type:%s/all" % (quest_type or "EVENT"),
                label, 0)

    def _section_of(self, quest_id, known):
        text = str(quest_id)
        for length in (7, 6, 5, 4, 3):
            candidate = text[:length]
            if candidate in known:
                return candidate
        return None

    def _section_meta(self, section_id):
        meta = self.catalog.section(section_id) if section_id else {}
        return {
            "sectionId": int(section_id) if section_id and str(section_id).isdigit() else section_id,
            "title": meta.get("title"),
            "area": meta.get("area"),
            "questType": meta.get("questType"),
        }

    def _tree_payload(self, buckets, total, cleared_key="cleared"):
        """把扁平 bucket 组装成 部 → 章 → 话 三级结构。"""
        parts = {}
        for bucket in buckets:
            part = parts.setdefault(bucket["_part"], {
                "key": bucket["_part_key"], "label": bucket["_part_label"],
                "order": bucket["_part_order"], "chapters": {},
                "total": 0, "cleared": 0,
            })
            chapter = part["chapters"].setdefault(bucket["_chapter"], {
                "key": bucket["_chapter_key"], "label": bucket["_chapter_label"],
                "order": bucket["_chapter_order"], "sections": [], "total": 0, "cleared": 0,
            })
            chapter["sections"].append({key: value for key, value in bucket.items()
                                        if not key.startswith("_")})
            chapter["total"] += bucket["total"]
            part["total"] += bucket["total"]
            if cleared_key in bucket:
                chapter["cleared"] += bucket[cleared_key]
                part["cleared"] += bucket[cleared_key]
        out = []
        for part in sorted(parts.values(), key=lambda item: (item["order"], item["label"])):
            chapters = []
            for chapter in sorted(part["chapters"].values(), key=lambda item: (item["order"], item["label"])):
                chapter["sections"].sort(key=lambda item: str(item["sectionId"]))
                chapter["sectionCount"] = len(chapter["sections"])
                chapters.append(chapter)
            out.append({"key": part["key"], "label": part["label"], "chapters": chapters,
                        "total": part["total"], "cleared": part["cleared"],
                        "chapterCount": len(chapters)})
        return {"parts": out, "total": total}

    def quest_catalog(self):
        """数据包里的完整任务表（tools/build_quest_catalog.py 生成）。"""
        if getattr(self, "_quest_catalog_cache", None) is None:
            path = os.path.join(_DATA_DIR, "quests.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._quest_catalog_cache = json.load(handle)
            except Exception:
                self._quest_catalog_cache = {"quests": {}, "sections": {}, "counts": {}}
        return self._quest_catalog_cache

    def _catalog_missions(self, meta):
        out = []
        for row in (meta.get("missions") or []):
            code = row.get("code")
            text = row.get("text")
            out.append({"code": code, "text": text or code})
        while len(out) < 3:
            out.append({"code": None, "text": None})
        return out

    def quest_tree(self, query=None, only=None, include_catalog=False):
        """部 → 章 → 话 → 任务。include_catalog 时把数据包里尚未解锁的剧情一起列出。"""
        catalog = self.quest_catalog().get("quests") or {}
        stored = {}
        for row in self.rows("userQuestBattleList"):
            stored[str(row.get("questBattleId"))] = row
        section_state = {}
        for row in self.rows("userSectionList"):
            section_state[str(row.get("sectionId"))] = row

        universe = set(stored)
        if include_catalog:
            universe |= {key for key in catalog if key.isdigit()}

        needle = (query or "").lower()
        buckets = {}
        total = 0
        for qid in universe:
            row = stored.get(qid)
            meta = catalog.get(qid) or {}
            section_id = str(meta.get("sectionId")) if meta.get("sectionId") else self._section_of(qid, section_state)
            clearing = bool(row and row.get("cleared") is True)
            if only == "cleared" and not clearing:
                continue
            if only == "uncleared" and clearing:
                continue
            sec_meta = self._section_meta(section_id)
            part_key, part_label, part_order, chapter_key, chapter_label, chapter_order = self._locate(
                section_id, sec_meta.get("questType"))
            if needle and needle not in str(qid) \
                    and needle not in str(sec_meta.get("title") or "").lower() \
                    and needle not in str(sec_meta.get("area") or "").lower() \
                    and needle not in part_label.lower() and needle not in chapter_label.lower():
                continue
            state = section_state.get(section_id) or {}
            bucket = buckets.setdefault(section_id or "", {
                "sectionId": sec_meta["sectionId"], "title": sec_meta.get("title"),
                "area": sec_meta.get("area"), "questType": sec_meta.get("questType"),
                "canPlay": state.get("canPlay"), "sectionCleared": state.get("cleared"),
                "stored": bool(state), "quests": [], "total": 0, "cleared": 0, "storedCount": 0,
                "_part_key": part_key, "_part_label": part_label, "_part_order": part_order,
                "_part": part_key, "_chapter_key": chapter_key, "_chapter_label": chapter_label,
                "_chapter_order": chapter_order, "_chapter": chapter_key,
            })
            if row is not None:
                missions = [row.get("missionStatus1"), row.get("missionStatus2"), row.get("missionStatus3")]
                bucket["storedCount"] += 1
            else:
                missions = ["MISSING", "MISSING", "MISSING"]
            bucket["quests"].append({
                "questBattleId": int(qid) if qid.isdigit() else qid,
                "cleared": row.get("cleared") if row is not None else None,
                "clearCount": row.get("clearCount") if row is not None else None,
                "rewardDone": row.get("rewardDone") if row is not None else None,
                "missions": missions,
                "missionTexts": [item["text"] for item in self._catalog_missions(meta)],
                "stored": row is not None,
                "bossFlag": bool(meta.get("bossFlag")),
                "questType": meta.get("questType"),
            })
            bucket["total"] += 1
            total += 1
            if clearing:
                bucket["cleared"] += 1
        for bucket in buckets.values():
            bucket["quests"].sort(key=lambda item: str(item["questBattleId"]))
            # 游戏内没有独立任务名：用话内序号 + BOSS 标记做可读标签，ID 退成小字
            for index, quest in enumerate(bucket["quests"], start=1):
                label = "第 %d 战" % index
                if quest.get("bossFlag"):
                    label += " · BOSS"
                quest["label"] = label
        payload = self._tree_payload(list(buckets.values()), total)
        payload["includeCatalog"] = include_catalog
        payload["storedTotal"] = len(stored)
        payload["catalogTotal"] = len(catalog)
        return payload

    def section_tree(self, query=None, include_catalog=False):
        """部 → 章 → 话（小节）。include_catalog 时把数据包里所有小节一起列出。"""
        catalog_sections = self.quest_catalog().get("sections") or {}
        stored = {}
        for row in self.rows("userSectionList"):
            stored[str(row.get("sectionId"))] = row
        universe = set(stored)
        if include_catalog:
            universe |= set(catalog_sections)
            universe |= set(self.catalog.data["sections"].keys())

        needle = (query or "").lower()
        buckets = {}
        total = 0
        for section_id in universe:
            row = stored.get(section_id)
            meta = self._section_meta(section_id)
            part_key, part_label, part_order, chapter_key, chapter_label, chapter_order = self._locate(
                section_id, meta.get("questType"))
            if needle and needle not in section_id \
                    and needle not in str(meta.get("title") or "").lower() \
                    and needle not in str(meta.get("area") or "").lower() \
                    and needle not in part_label.lower() and needle not in chapter_label.lower():
                continue
            buckets[section_id] = {
                "sectionId": meta["sectionId"], "title": meta.get("title"), "area": meta.get("area"),
                "questType": meta.get("questType"),
                "canPlay": row.get("canPlay") if row is not None else None,
                "cleared": row.get("cleared") if row is not None else None,
                "stored": row is not None,
                "questCount": len(catalog_sections.get(section_id) or ()),
                "total": 1,
                "clearedCount": 1 if (row is not None and row.get("cleared") is True) else 0,
                "_part_key": part_key, "_part_label": part_label, "_part_order": part_order,
                "_part": part_key, "_chapter_key": chapter_key, "_chapter_label": chapter_label,
                "_chapter_order": chapter_order, "_chapter": chapter_key,
            }
            total += 1
        payload = self._tree_payload(list(buckets.values()), total, cleared_key="clearedCount")
        for part in payload["parts"]:
            for chapter in part["chapters"]:
                chapter["total"] = len(chapter["sections"])
                chapter["cleared"] = sum(1 for item in chapter["sections"] if item.get("cleared") is True)
                chapter["storedCount"] = sum(1 for item in chapter["sections"] if item.get("stored") is True)
            part["total"] = sum(chapter["total"] for chapter in part["chapters"])
            part["cleared"] = sum(chapter["cleared"] for chapter in part["chapters"])
            part["storedCount"] = sum(chapter.get("storedCount", 0) for chapter in part["chapters"])
        payload["includeCatalog"] = include_catalog
        payload["storedTotal"] = len(stored)
        payload["catalogTotal"] = len(self.catalog.data["sections"])
        return payload

    def raw(self, path=None):
        if path:
            return {"path": path, "value": get_value(self.profile, path)}
        return {"value": self.profile}

    # ------------------------------------------------------------ 编辑事务

    def apply(self, ops, force=False):
        if not isinstance(ops, list) or not ops:
            raise ValidationError("没有要执行的操作", code="empty_ops")
        working = copy.deepcopy(self.profile)
        # 事务基线：重置类操作要判断「这一行/这个键是不是自己补出来的」。
        # 必须用打开存档时的快照，不能用 self.profile（每次提交都会被换掉）。
        if getattr(self, "_session_baseline", None) is None:
            self._session_baseline = copy.deepcopy(self.profile)
        self._tx_baseline = self._session_baseline
        # 本次事务新建的行。handler 里登记，收尾清理时保护。
        self._tx_created_sections = set()
        self._tx_created_quests = set()
        extra_allowed = set()
        results = []
        for op in ops:
            name = op.get("op")
            handler = getattr(self, "_op_" + str(name).replace(".", "_"), None)
            if handler is None:
                raise ValidationError("未知操作: %r" % (name,), code="unknown_op")
            outcome = handler(working, op, force, extra_allowed)
            if isinstance(outcome, dict):
                results.append(outcome)
        # 每次事务收尾都重算一遍推论。没有脏标志位：sync 的成本是遍历已通关
        # 小节集合 + 章节表，量级 O(小节数)，与是否读脏无关；少一份必须手工
        # 维护的状态，就少一类「记了脏没清」的 bug。
        keep = any(str(op.get("op")).endswith(".ensure") for op in ops)
        outcome, _ = self.sync_progress(working, keep_transient=keep)
        if any(outcome.get(key) for key in ("filled", "chain", "removed",
                                            "chapters", "dropped")):
            results.append(outcome)
        self._assert_only_supported(working, extra_allowed)
        self._validate(working)
        # noop 判断不再靠序列化两次整棵树：diff_paths 直接给出差异路径，
        # 空列表就是没改动。省掉两次 jsjson.dumps（各约 56 ms）。
        changed = diff_paths(self.profile, working)
        if not changed:
            return {"changed": [], "noop": True}
        self.profile = working
        # 只有**显式补行**（*.ensure，玩家主动要的行）才并入会话基线。
        # 推导补出来的行（forward-fill / 章入口）不并入——它们是推论的产物，
        # 活动重置时要能识别成「本次补的」并收回，否则重置会留下痕迹。
        if any(str(op.get("op")).endswith(".ensure") for op in ops):
            for table, key_field in (("userSectionList", "sectionId"),
                                     ("userQuestBattleList", "questBattleId")):
                bucket = self._session_baseline["state"].setdefault(table, [])
                known = {int(r.get(key_field) or 0) for r in bucket}
                for row in self.profile["state"].get(table) or []:
                    key = int(row.get(key_field) or 0)
                    if key not in known:
                        bucket.append(copy.deepcopy(row))
                        known.add(key)
        # dirty 表示「当前内容与打开存档时不同」。用 diff_paths 对基线比较，
        # 比重新序列化整棵树便宜一半以上（56ms -> 30ms）。
        self.dirty = bool(diff_paths(self._session_baseline, self.profile))
        payload = {"changed": changed, "noop": False}
        if results:
            # 操作自报的计数（rewardDone / missions / challengeRows 等）一并返回，
            # 界面据此提示「顺带处理了多少条」，不用再算一遍 diff
            for outcome in results:
                for key, value in outcome.items():
                    payload.setdefault(key, value) if key not in payload else None
        return payload

    def _assert_only_supported(self, working, extra_allowed):
        # 逐事务检查：本次修改相对「进入本事务时的内存状态」，推送成立即累计成立。
        changed = diff_paths(self.profile, working)
        blocked = [path for path in changed if path not in extra_allowed and not allowed_path(path)]
        if blocked:
            raise ValidationError(
                "这些字段不在编辑支持范围内，已回滚本次修改: " + ", ".join(blocked[:8]),
                code="unsupported_field_change",
            )

    def _validate(self, profile):
        if not isinstance(profile, dict) or profile.get("formatVersion") != 1:
            raise ValidationError("profile.formatVersion 必须为 1", code="invalid_profile")
        if profile.get("kind") not in protocol.VALID_KINDS:
            raise ValidationError("profile.kind 非法", code="invalid_profile")
        if not isinstance(profile.get("state"), dict):
            raise ValidationError("profile.state 非法", code="invalid_profile")
        if not slot.template_matches_kind(self.archive.template, profile):
            raise ValidationError("存档模板与 profile.kind 不匹配", code="save_slot_template_mismatch")
        # 这里不再额外跑一次 jsjson.dumps：调用方（apply）随后就会序列化
        # 一遍做 noop 判断，重复序列化整棵状态树是纯浪费；数据结构非法在
        # 那一步一样会抛错。

    def _guard(self, path, force):
        if not force:
            for protected in PROTECTED_PATHS:
                if path == protected:
                    raise ValidationError("%s 是身份字段，需 force=true 才能修改" % path,
                                          code="protected_path")

    def _ensure_row(self, profile, table, key_field, key_value, template):
        rows = profile["state"].setdefault(table, [])
        for row in rows:
            if str(row.get(key_field)) == str(key_value):
                return row
        row = dict(template)
        row[key_field] = key_value
        rows.append(row)
        return row

    # ---- raw

    def _op_raw_set(self, profile, op, force, extra):
        path = op.get("path")
        self._guard(path, force)
        try:
            current = get_value(profile, path)
        except ValidationError:
            current = _MISSING
        value = op.get("value")
        if current is not _MISSING and not force:
            self._check_type(current, value, path)
        set_value(profile, path, value)
        extra.add(path)

    def _op_raw_delete(self, profile, op, force, extra):
        path = op.get("path")
        self._guard(path, force)
        parent_path, _, leaf = path.rpartition(".")
        if not parent_path:
            raise ValidationError("不允许删除顶层字段", code="protected_path")
        parent = get_value(profile, parent_path)
        if isinstance(parent, dict):
            parent.pop(leaf, None)
        extra.add(path)

    def _check_type(self, current, value, path):
        if isinstance(current, bool):
            if not isinstance(value, bool):
                raise ValidationError("%s 原值是布尔，新值也必须是布尔（不支持的取值不会被写入）" % path,
                                      code="type_mismatch")
            return
        if isinstance(current, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValidationError("%s 原值是数字，新值必须是数字" % path, code="type_mismatch")
            return
        if isinstance(current, str):
            if not isinstance(value, str):
                raise ValidationError("%s 原值是字符串，新值必须是字符串" % path, code="type_mismatch")
            return
        if isinstance(current, list):
            if not isinstance(value, list):
                raise ValidationError("%s 原值是数组" % path, code="type_mismatch")
            return
        if isinstance(current, dict):
            if not isinstance(value, dict):
                raise ValidationError("%s 原值是对象" % path, code="type_mismatch")

    # ---- 玩家字段

    def _op_user_set(self, profile, op, _force, extra):
        field = op.get("field")
        if not field or field in ("userId", "createdAt"):
            raise ValidationError("不允许修改 gameUser.%s" % field, code="protected_path")
        game_user = profile["state"]["gameUser"]
        value = op.get("value")
        current = game_user.get(field)
        if isinstance(current, bool):
            value = _bool(value, field)
        elif isinstance(current, (int, float)) and not isinstance(current, bool):
            value = _int(value, field, 0, 2 ** 53 - 1)
        elif isinstance(current, str):
            if not isinstance(value, str):
                raise ValidationError("%s 必须是字符串" % field, code="invalid_value")
        game_user[field] = value
        extra.add("state.gameUser." + field)

    def _op_player_set(self, profile, op, _force, extra):
        field = op.get("field")
        value = op.get("value")
        if field == "loginName":
            if not isinstance(value, str) or not value.strip():
                raise ValidationError("昵称不能为空", code="invalid_value")
            if len(value) > 24:
                raise ValidationError("昵称最长 24 个字符", code="invalid_value")
            profile["state"]["user"]["loginName"] = value.strip()
            extra.add("state.user.loginName")
            return {"field": field}
        if field == "comment":
            if not isinstance(value, str):
                raise ValidationError("简介必须是字符串", code="invalid_value")
            if len(value) > 200:
                raise ValidationError("简介最长 200 个字符", code="invalid_value")
            profile["state"]["gameUser"]["comment"] = value
            extra.add("state.gameUser.comment")
            return {"field": field}
        raise ValidationError("不允许修改玩家字段: %r" % (field,), code="protected_path")
    def _op_money_set(self, profile, op, _force, extra):
        kind = op.get("kind")
        amount = _int(op.get("value"), kind, 0, 2 ** 53 - 1)
        board = self.board("item", profile)
        if not board.set_money(kind, amount):
            return {"kind": kind, "unchanged": True}
        if kind == "riche":
            extra.add("state.gameUser.riche")
        else:
            extra.add("state.userItemList[itemId=%s].quantity" % kind)
        return {"kind": kind, "value": amount}
    # ---- 道具 / 礼物

    def _op_chara_add(self, profile, op, _force, extra):
        """直接获取一名魔法少女：默认取其最低星级卡，同角色不允许重复。"""
        chara_id = op.get("charaId")
        if chara_id is None:
            raise ValidationError("需要 charaId", code="invalid_value")
        master = self.catalog.chara(chara_id)
        if not master.get("name"):
            raise ValidationError("角色主数据里没有 %s" % (chara_id,), code="path_missing")
        card_id = op.get("cardId")
        if card_id is None:
            candidates = []
            for key, row in (self.masters.cards or {}).items():
                if str(row.get("charaNo")) != str(chara_id):
                    continue
                try:
                    rank = growth.card_max_level(row.get("rank"))
                except growth.GrowthError:
                    continue
                candidates.append((rank, row.get("cardId")))
            if not candidates:
                raise ValidationError("角色 %s 没有可用的卡片定义" % (chara_id,),
                                      code="missing_growth_master")
            candidates.sort()
            card_id = candidates[0][1]
        return self._op_card_add(profile, {"charaId": chara_id, "cardId": card_id,
                                          "level": op.get("level", 1)}, _force, extra)

    def chara_catalog(self, query=None, offset=0, limit=60):
        """全部已实装魔法少女（供「添加角色」选择）。"""
        owned = {str(row.get("charaId")) for row in self.rows("userCharaList")}
        cards_by_chara = {}
        for key, row in (self.masters.cards or {}).items():
            chara_no = row.get("charaNo")
            if chara_no is None:
                continue
            try:
                rank = growth.card_max_level(row.get("rank"))
            except growth.GrowthError:
                continue
            cards_by_chara.setdefault(str(chara_no), []).append({
                "cardId": row.get("cardId"), "rank": row.get("rank"), "rankLevel": rank,
                "name": row.get("cardName") or self.catalog.card_name(row.get("cardId")),
            })
        needle = (query or "").lower()
        rows = []
        for key, meta in self.catalog.data["chara"].items():
            name = self.catalog.chara_name(key)
            if needle and needle not in str(key) and needle not in str(name).lower():
                continue
            cards = sorted(cards_by_chara.get(key) or [], key=lambda item: item["rankLevel"])
            if not cards:
                # 没有任何卡片数据（无法生成合法卡）的角色直接不列出
                continue
            rows.append({
                "charaId": int(key) if str(key).isdigit() else key,
                "name": name,
                "title": meta.get("title"),
                "attribute": meta.get("attribute"),
                "attributeLabel": self.catalog.attribute_label(meta.get("attribute")),
                "owned": key in owned,
                "addable": key not in owned and bool(cards),
                "cards": cards[:5],
                "defaultCard": cards[0] if cards else None,
                "icon": "/assets/cards/%s.png" % (cards[0]["cardId"] if cards else ""),
                "face": "/assets/faces/%s.png" % (cards[0]["cardId"] if cards else ""),
            })
        rows.sort(key=lambda item: (str(item["name"])))
        total = len(rows)
        return {"total": total, "offset": offset, "limit": limit, "rows": rows[offset: offset + limit]}

    def _op_item_set(self, profile, op, _force, extra):
        code = op.get("itemId")
        quantity = _int(op.get("quantity"), "quantity", 0, 2 ** 53 - 1)
        total = op.get("total")
        total = _int(total, "total", 0, 2 ** 53 - 1) if total is not None else None
        board = self.board("item", profile)
        board.set_item(code, quantity, total)
        extra.add("state.userItemList[itemId=%s].quantity" % code)
        return {"itemId": code, "quantity": quantity}
    def _op_item_add(self, profile, op, _force, extra):
        code = op.get("itemId")
        delta = _int(op.get("quantity"), "quantity", -2 ** 53 + 1, 2 ** 53 - 1)
        board = self.board("item", profile)
        board.add_item(code, delta)
        extra.add("state.userItemList[itemId=%s].quantity" % code)
        return {"itemId": code, "delta": delta}
    def _op_item_delete(self, profile, op, _force, extra):
        code = op.get("itemId")
        if not self.board("item", profile).delete_item(code):
            raise ValidationError("没有该道具: %s" % code, code="path_missing")
        extra.add("state.userItemList")
        return {"itemId": code, "deleted": True}
    def _op_gift_set(self, profile, op, _force, extra):
        gift_id = op.get("giftId")
        quantity = _int(op.get("quantity"), "quantity", 0, 2 ** 53 - 1)
        self.board("item", profile).set_gift(gift_id, quantity)
        extra.add("state.userGiftList[giftId=%s].quantity" % gift_id)
        return {"giftId": gift_id, "quantity": quantity}
    # ---- 状态点

    def _op_status_set(self, profile, op, _force, extra):
        status_id = op.get("statusId")
        point = _int(op.get("point"), "point", 0, 2 ** 53 - 1)
        if not status_id:
            raise ValidationError("statusId 必填", code="invalid_value")
        meta = STATUS_META.get(status_id) or {}
        max_id = op.get("maxStatusId") or meta.get("max")
        max_point = op.get("maxPoint")
        max_point = _int(max_point, "maxPoint", 0, 2 ** 53 - 1) if max_point is not None else None
        self.board("status", profile).set_pair(status_id, point, max_id, max_point)
        extra.add("state.userStatusList[statusId=%s].point" % status_id)
        if max_id and max_point is not None:
            extra.add("state.userStatusList[statusId=%s].point" % max_id)
        return {"statusId": status_id, "point": point}
    # ---- 卡片（数值只读，按等级推算）

    def _find_card(self, profile, op):
        rows = profile["state"].get("userCardList") or []
        key = op.get("id") or op.get("userCardId")
        if key:
            for row in rows:
                if row.get("id") == key:
                    return row
        if op.get("cardId") is not None:
            hits = [row for row in rows if str(row.get("cardId")) == str(op.get("cardId"))]
            if len(hits) == 1:
                return hits[0]
        raise ValidationError("找不到卡片: %r" % (key or op.get("cardId"),), code="path_missing")

    def _op_card_add(self, profile, op, _force, extra):
        """新增一张卡。同一角色只能有一张卡（不同星级不可并存，且不支持降星级）。"""
        chara_id = op.get("charaId")
        card_id = op.get("cardId")
        master = self.masters.card(card_id)
        if not master:
            raise ValidationError("卡片 %s 没有基础数值，无法生成合法行" % (card_id,),
                                  code="missing_growth_master")
        if chara_id is not None and str(master.get("charaNo")) != str(chara_id):
            raise ValidationError("卡片 %s 属于角色 %s，不是 %s"
                                  % (card_id, master.get("charaNo"), chara_id), code="card_owner_mismatch")
        owner = profile["state"]["gameUser"]["userId"]
        card_board = self.board("card", profile)
        chara_board = self.board("chara", profile)
        cards = card_board.cards()
        charas = chara_board.all_rows()
        target_chara = master.get("charaNo")

        # 先按角色判重：已经持有该角色任何星级都不允许再来一张
        for row in charas:
            if str(row.get("charaId")) != str(target_chara):
                continue
            owned_card = None
            for card in cards:
                if card.get("id") == row.get("userCardId"):
                    owned_card = card
                    break
            owned_master = self.masters.card((owned_card or {}).get("cardId")) or {}
            try:
                owned_rank = growth.card_max_level(owned_master.get("rank"))
                new_rank = growth.card_max_level(master.get("rank"))
            except growth.GrowthError:
                owned_rank = new_rank = None
            if owned_rank is not None and new_rank is not None and new_rank <= owned_rank:
                raise ValidationError("角色 %s 已持有更高或同星级卡（游戏不支持降星级）" % target_chara,
                                      code="chara_downgrade_blocked")
            raise ValidationError("角色 %s 已经持有卡片；升星需要觉醒流程，未在本编辑器实现" % target_chara,
                                  code="chara_already_owned")

        for row in cards:
            if str(row.get("cardId")) == str(card_id):
                raise ValidationError("这张卡已拥有", code="already_present")

        level = _int(op.get("level", 1), "level", 1, growth.card_max_level(master["rank"]))
        stats = growth.card_stats(master, level)
        stamp = self.stamp()
        card_id_value = str(uuid.uuid4())
        cards.append({
            "id": card_id_value,
            "userId": owner,
            "cardId": master.get("cardId"),
            "displayCardId": master.get("cardId"),
            "level": level,
            "experience": 0,
            "magiaLevel": 1,
            "revision": 0,
            "attack": stats["attack"],
            "defense": stats["defense"],
            "hp": stats["hp"],
            "enabled": True,
            "customized1": False,
            "customized2": False,
            "customized3": False,
            "customized4": False,
            "customized5": False,
            "customized6": False,
            "createdAt": stamp,
        })
        charas.append({
            "userId": owner,
            "charaId": target_chara,
            "userCardId": card_id_value,
            "live2dId": "00",
            "lbItemNum": 0,
            "bondsTotalPt": 0,
            "commandVisualType": "CHARA",
            "commandVisualId": master.get("charaNo"),
            "addendAttack": 0,
            "addendDefense": 0,
            "addendHp": 0,
            "addendAccelBonus": 0,
            "addendBlastBonus": 0,
            "addendChargeBonus": 0,
            "visualizable": True,
            "emotionSkillList": [],
            "createdAt": stamp,
        })
        extra.add("state.userCardList")
        extra.add("state.userCharaList")
        self._sync_forces(profile, self._card_force_sum(stats), extra)

    def _rank_pool(self, chara_id):
        """该角色的星级卡池：[{cardId, rank, order}]，按星级从低到高。

        卡池由主数据决定：每个角色有若干张不同星级的卡，最低星级不一定是 1 星
        （例如 1004 的卡池是 RANK_2..5）。
        """
        pool = []
        for key, row in self.masters.cards.items():
            if str((row or {}).get("charaNo")) != str(chara_id):
                continue
            rank = str(row.get("rank") or "")
            order = Editor._rank_order(rank)
            if order is None:
                continue
            pool.append({"cardId": row.get("cardId") or int(key),
                         "rank": rank, "order": order})
        pool.sort(key=lambda item: item["order"])
        return pool

    def _rank_order(rank):
        """RANK_n -> n。解析不了返回 None。"""
        if not rank or not str(rank).startswith("RANK_"):
            return None
        try:
            return int(str(rank)[5:])
        except ValueError:
            return None

    def _op_card_swap(self, profile, op, _force, extra):
        """升星：照游戏内 session.js 的演化流程（evolution）实现。

        游戏的升星不是改当前卡的 cardId，而是：
          1. 复制一份当前卡作为新卡，换上新星级的 cardId
          2. 新卡等级重置为 1、经验清零、customized1..6 全部 false、数值取新卡白板
          3. 旧卡 enabled = false（保留，不删）
          4. 新卡 push 进 userCardList，userCharaList.userCardId 指向它
          5. gameUser.leaderId 与队伍引用如果指向旧卡，一起改到新卡

        所以「升过的每个星级各留一张卡，只有当前那张 enabled」。
        降星在游戏里不存在，编辑器允许，走的是把指针切回低星那张并让高阶卡失效。
        """
        card_id = op.get("cardId")
        master = self.masters.card(card_id)
        if not master:
            raise ValidationError("卡片 %s 没有基础数值" % (card_id,),
                                  code="missing_growth_master")
        chara_row = None
        for row in profile["state"].get("userCharaList") or []:
            if op.get("userCardId") and row.get("userCardId") == op.get("userCardId"):
                chara_row = row
                break
            if op.get("charaId") is not None and str(row.get("charaId")) == str(op.get("charaId")):
                chara_row = row
                break
        if chara_row is None:
            raise ValidationError("找不到角色", code="path_missing")
        chara_id = chara_row.get("charaId")
        if str(master.get("charaNo")) != str(chara_id):
            raise ValidationError("卡片 %s 不属于角色 %s" % (card_id, chara_id),
                                  code="card_owner_mismatch")

        target_order = Editor._rank_order(str(master.get("rank")))
        if target_order is None:
            raise ValidationError("卡片 %s 的星级无法识别" % card_id,
                                  code="missing_growth_master")
        pool = self._rank_pool(chara_id)
        pool_orders = {item["order"] for item in pool}
        if target_order not in pool_orders:
            raise ValidationError("角色 %s 的卡池里没有 %s 这一档" % (chara_id, master.get("rank")),
                                  code="invalid_value")

        board = self.board("card", profile)
        state = profile["state"]
        cards = board.cards()
        current = None
        for row in cards:
            if row.get("id") == chara_row.get("userCardId"):
                current = row
                break
        if current is None:
            raise ValidationError("该角色没有当前卡片行", code="path_missing")

        current_order = Editor._rank_order(
            str((self.masters.card(current.get("cardId")) or {}).get("rank")))
        if current_order is None:
            raise ValidationError("当前卡的星级无法识别", code="missing_growth_master")

        # 目标星级已经有一张卡：直接把指针切过去（降星或回到升过的星级）
        if target_order <= current_order:
            target = None
            for row in cards:
                if str(row.get("cardId")) != str(master.get("cardId")):
                    continue
                if row is current:
                    target = row
                    break
                if target is None or row.get("enabled") is True:
                    target = row
            if target is None:
                raise ValidationError("卡池里有这一档但存档没有对应卡行", code="path_missing")
            if target is not current:
                delta = self._card_contribution(target) - self._card_contribution(current)
                self._sync_forces(profile, delta, extra)
                current["enabled"] = False
                target["enabled"] = True
            chara_row["userCardId"] = target.get("id")
            self._repoint_card_references(profile, current.get("id"), target.get("id"), extra)
            extra.add("state.userCardList")
            extra.add("state.userCharaList[charaId=%s].userCardId" % chara_id)
            return

        # 升星：照游戏流程，为中间的每一档各建一张卡（逐级演化）
        order_now = current_order
        owner = (state.get("gameUser") or {}).get("userId")
        stamp = self.stamp()
        chain = [item for item in pool
                 if order_now < item["order"] <= target_order]
        prev = current
        for item in chain:
            # 降星后再升回原星级，复用历史实例而非重复创建。
            existing = next((r for r in cards if r.get("cardId") == item["cardId"]), None)
            if existing is not None:
                if existing.get("userId") != owner or existing.get("enabled") is not False:
                    raise ValidationError("目标星级卡归属不明确", code="chara_ambiguous")
                prev["enabled"] = False
                existing["enabled"] = True
                prev = existing
                continue
            new_master = self.masters.card(item["cardId"])
            stats = growth.card_stats(new_master, 1)
            row = {
                "id": str(uuid.uuid4()),
                "cardId": item["cardId"],
                "displayCardId": item["cardId"],
                "level": 1,
                "experience": 0,
                "magiaLevel": prev.get("magiaLevel", 1),
                "revision": prev.get("revision", 0),
                "enabled": True,
                "hp": stats["hp"],
                "attack": stats["attack"],
                "defense": stats["defense"],
            }
            for index in range(1, 7):
                row["customized%d" % index] = False
            if owner:
                row["userId"] = owner
            if stamp:
                row["createdAt"] = stamp
            board.add(row)
            prev["enabled"] = False
            prev = row
        delta = self._card_contribution(prev) - self._card_contribution(current)
        self._sync_forces(profile, delta, extra)
        chara_row["userCardId"] = prev.get("id")
        self._repoint_card_references(profile, current.get("id"), prev.get("id"), extra)
        extra.add("state.userCardList")
        extra.add("state.userCharaList[charaId=%s].userCardId" % chara_id)

    def _repoint_card_references(self, profile, old_id, new_id, extra):
        """把指向旧卡的地方改到新卡：leaderId 与队伍里的 userCardIdN。"""
        if not old_id or not new_id:
            return
        state = profile.get("state") or {}
        game = state.get("gameUser") or {}
        if game.get("leaderId") == old_id:
            game["leaderId"] = new_id
            extra.add("state.gameUser.leaderId")
        touched = False
        for deck in state.get("userDeckList") or []:
            for key, value in list(deck.items()):
                if value != old_id:
                    continue
                if key.startswith("userCardId") or key == "questEpisodeUserCardId":
                    deck[key] = new_id
                    touched = True
        if touched:
            extra.add("state.userDeckList")

    def _op_card_set(self, profile, op, _force, extra):
        card = self._find_card(profile, op)
        current = self._is_current_card(profile, card)
        before = self._card_contribution(card) if current else 0
        self._set_card_field(profile, op, card, extra)
        if current:
            self._sync_forces(profile, self._card_contribution(card) - before, extra)

    def _set_card_field(self, profile, op, card, extra):
        board = self.board("card", profile)
        uid = card.get("id")
        field = op.get("field")
        if field in ("attack", "defense", "hp"):
            # battle.js 对 card.* 只做非负整数与非零校验，不比对等级推算值，
            # 所以允许直接写；要恢复成推算值用 card.restoreStats。
            board.set_field(uid, field, _int(op.get("value"), field, 1, 2 ** 53 - 1))
            extra.add("state.userCardList[id=%s].%s" % (uid, field))
            return
        if field not in ("level", "experience", "magiaLevel", "revision", "displayCardId", "enabled",
                         "customized1", "customized2", "customized3", "customized4",
                         "customized5", "customized6"):
            raise ValidationError("不允许修改卡片字段: %r" % (field,), code="invalid_value")
        if field in ("enabled", "customized1", "customized2", "customized3", "customized4",
                     "customized5", "customized6"):
            board.set_field(uid, field, _bool(op.get("value"), field))
            extra.add("state.userCardList[id=%s].%s" % (uid, field))
            return
        if field == "displayCardId":
            board.set_field(uid, field, _int(op.get("value"), field, 1, 2 ** 53 - 1))
            extra.add("state.userCardList[id=%s].%s" % (uid, field))
            return
        if field == "revision":
            board.set_field(uid, field, _int(op.get("value"), field, 0, 3))
            extra.add("state.userCardList[id=%s].revision" % uid)
            return
        if field == "magiaLevel":
            board.set_field(uid, field, _int(op.get("value"), field, 1, 5))
            extra.add("state.userCardList[id=%s].magiaLevel" % uid)
            return
        master = self.masters.card(card.get("cardId"))
        if not master:
            raise ValidationError(
                "卡片 %s 没有成长数据（数据包内未收录），无法按游戏逻辑推算数值；"
                "等级与经验保持原样" % card.get("cardId"), code="missing_growth_master")
        if field == "level":
            level = _int(op.get("value"), "level", 1, growth.card_max_level(master["rank"]))
            card["level"] = level
            card["experience"] = 0
            card.update(growth.card_stats(master, level))
        else:
            level = _int(card.get("level"), "level", 1, growth.card_max_level(master["rank"]))
            cap = growth.card_experience_cap(level, master["rank"])
            card["experience"] = _int(op.get("value"), "experience", 0,
                                      max(0, cap - 1) if cap else 0)
        for key in ("level", "experience", "attack", "defense", "hp"):
            extra.add("state.userCardList[id=%s].%s" % (uid, key))
    # ---- 离线覆盖区（APK 版 1.7.4 的独立加算方案）
    #
    # 游戏服务端对 canPiece 白板有硬校验（unverified_piece_stats），直接改 piece.attack
    # 之类会让战斗入口报错；APK 版的做法是**不改原值**，另存一份 offlinePieceStats /
    # offlineSpiritStats 覆盖字典，只在编辑器的展示与排序里生效。同理精神强化。

    _FREE_FIELDS = ("hp", "attack", "defense")
    _SPIRIT_SOURCE = {"hp": "addendHp", "attack": "addendAttack", "defense": "addendDefense"}

    @staticmethod
    def _valid_free_value(value):
        return type(value) is int and 0 <= value <= 2147483647

    def _offline_stats(self, row, spirit):
        """原始值 / 覆盖值 / 生效值三段。spirit=True 读 addend*，否则读 piece 自身三值。"""
        original = {k: row.get(self._SPIRIT_SOURCE[k] if spirit else k) or 0 for k in self._FREE_FIELDS}
        raw = row.get("offlineSpiritStats" if spirit else "offlinePieceStats")
        override = ({k: raw[k] for k in self._FREE_FIELDS if k in raw and self._valid_free_value(raw[k])}
                    if isinstance(raw, dict) else {})
        return {"original": original, "override": override, "effective": {**original, **override}}

    @staticmethod
    def _offline_instance(profile, table, key, value):
        if type(value) not in (int, str) or (type(value) is str and not value.strip()):
            raise ValidationError("须指定存档中的实例 ID", code="invalid_instance_id")
        rows = profile["state"].get(table) or []
        matches = [(i, row) for i, row in enumerate(rows) if isinstance(row, dict)
                   and type(row.get(key)) is type(value) and row[key] == value]
        if len(matches) != 1:
            raise ValidationError("实例不存在或不唯一",
                                  code="path_missing" if not matches else "path_ambiguous")
        return matches[0]

    def _change_offline_stats(self, profile, op, extra, spirit, reset):
        table, key, attr = (("userCharaList", "userCardId", "offlineSpiritStats") if spirit else
                            ("userPieceList", "id", "offlinePieceStats"))
        allowed = {"op", key} | ({"restoreBase"} if spirit and reset else set()) | (set() if reset else {"values", "clearFields"})
        if set(op) - allowed:
            raise ValidationError("覆盖请求含未知字段", code="invalid_argument")
        i, row = self._offline_instance(profile, table, key, op.get(key))
        path = "state.%s[%d].%s" % (table, i, attr)
        if reset:
            restore = op.get("restoreBase", False)
            if type(restore) is not bool:
                raise ValidationError("restoreBase 须为布尔值", code="invalid_value")
            if restore:
                self._offline_instance(profile, "userCardList", "id", op[key])
                self._op_card_restoreStats(profile, {"userCardId": op[key]}, False, extra)
            row.pop(attr, None)
        else:
            values, clears = op.get("values", {}), op.get("clearFields", [])
            if (type(values) is not dict or type(clears) is not list or
                (not values and not clears) or
                not all(type(k) is str and k in self._FREE_FIELDS for k in clears) or
                len(set(clears)) != len(clears) or
                set(values) - set(self._FREE_FIELDS) or set(values).intersection(clears)):
                raise ValidationError("设置和清除须填写不同的有效数值字段", code="invalid_argument")
            if not all(self._valid_free_value(v) for v in values.values()):
                raise ValidationError("数值须为 0 到 2147483647 的整数", code="invalid_value")
            existing = row.get(attr, {})
            if (type(existing) is not dict or set(existing) - set(self._FREE_FIELDS) or
                not all(self._valid_free_value(v) for v in existing.values())):
                raise ValidationError("已有覆盖格式异常；请先还原当前对象", code="invalid_stored_override")
            merged = dict(existing)
            for k in clears:
                merged.pop(k, None)
            merged.update(values)
            if merged:
                row[attr] = merged
            else:
                row.pop(attr, None)
            extra.update(path + "." + k for k in list(values) + clears)
        extra.add(path)

    def _op_spirit_statOverride(self, profile, op, _force, extra):
        """精神强化覆盖（不改 addend*）。"""
        self._change_offline_stats(profile, op, extra, True, False)

    def _op_spirit_resetOverrides(self, profile, op, _force, extra):
        self._change_offline_stats(profile, op, extra, True, True)

    def _op_piece_statOverride(self, profile, op, _force, extra):
        """记忆结晶覆盖（不改 piece.attack/defense/hp）。"""
        self._change_offline_stats(profile, op, extra, False, False)

    def _op_piece_resetOverrides(self, profile, op, _force, extra):
        self._change_offline_stats(profile, op, extra, False, True)

    def _op_card_restoreStats(self, profile, op, _force, extra):
        """一键还原白板：按当前等级与成长曲线重算 attack/defense/hp。"""
        card = self._find_card(profile, op)
        master = self.masters.card(card.get("cardId"))
        if not master:
            raise ValidationError("缺少卡片主数据: %s" % card.get("cardId"), code="path_missing")
        computed = self._computed_card_stats(card, master)
        if not computed:
            raise ValidationError("无法按等级推算数值（等级或成长类型异常）", code="stat_restore_failed")
        index = profile["state"]["userCardList"].index(card)
        old_sum = self._card_force_sum(card)
        changed = []
        for key in ("attack", "defense", "hp"):
            value = computed.get(key)
            if value is None:
                continue
            if card.get(key) != value:
                card[key] = value
                changed.append(key)
                extra.add("state.userCardList[%d].%s" % (index, key))
        # 白板回落，总战力同步扣回同样的差值（保持增量不变式为 0）
        if self._is_current_card(profile, card):
            self._sync_forces(profile, self._card_force_sum(card) - old_sum, extra)
        return {"restored": bool(changed), "fields": changed, "stats": computed}

    def _op_card_set_all_levels(self, profile, op, _force, extra):
        level = _int(op.get("level"), "level", 1, 100)
        touched = 0
        skipped = []
        current = {row["userCardId"] for row in self.board("chara", profile).all_rows()}
        delta = 0
        for card in profile["state"].get("userCardList") or []:
            if card.get("id") not in current:
                continue
            master = self.masters.card(card.get("cardId"))
            if not master:
                skipped.append(card.get("cardId"))
                continue
            cap = growth.card_max_level(master["rank"])
            use = min(level, cap)
            before = self._card_force_sum(card)
            card["level"] = use
            card["experience"] = 0
            card.update(growth.card_stats(master, use))
            delta += self._card_force_sum(card) - before
            for key in ("level", "experience", "attack", "defense", "hp"):
                extra.add("state.userCardList[id=%s].%s" % (card.get("id"), key))
            touched += 1
        if not touched:
            raise ValidationError("没有可推算的卡片（缺少成长数据）", code="missing_growth_master")
        self._sync_forces(profile, delta, extra)

    # ---- 角色

    def _op_chara_set(self, profile, op, _force, extra):
        rows = profile["state"].get("userCharaList") or []
        target = None
        for row in rows:
            if op.get("userCardId") and row.get("userCardId") == op.get("userCardId"):
                target = row
                break
            if op.get("charaId") is not None and row.get("charaId") == op.get("charaId"):
                target = row
                break
        if target is None:
            raise ValidationError("找不到角色", code="path_missing")
        field = op.get("field")
        if field in ("addendAttack", "addendDefense", "addendHp", "addendAccelBonus",
                     "addendBlastBonus", "addendChargeBonus"):
            raise ValidationError("角色加成数值不能直接改（由属性强化系统结算）", code="stat_readonly")
        if field not in ("lbItemNum", "bondsTotalPt", "live2dId", "emotionSkillList"):
            raise ValidationError("不允许修改角色字段: %r" % (field,), code="invalid_value")
        if field == "live2dId" or field == "emotionSkillList":
            target[field] = op.get("value")
        else:
            target[field] = _int(op.get("value"), field, 0, 2 ** 53 - 1)
        extra.add("state.userCharaList[userCardId=%s].%s" % (target.get("userCardId"), field))

# ---- 剧情与衣装

    def _story_meta(self, section_id):
        sections = self.stories_catalog().get("sections") or {}
        meta = sections.get(str(section_id))
        if not meta:
            raise ValidationError("没有剧情段 %s" % section_id, code="path_missing")
        return meta

    def _op_story_set(self, profile, op, _force, extra):
        """把一整段剧情（小节 + 它的全部任务）设为通关 / 未通关。"""
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        cleared = _bool(op.get("cleared"), "cleared")
        section_id = _int(op.get("sectionId"), "sectionId", 1)
        meta = self._story_meta(section_id)
        owner_id = meta.get("charaId")
        if owner_id and str(owner_id) != str(chara_row.get("charaId")):
            raise ValidationError("剧情段 %s 属于角色 %s" % (section_id, owner_id),
                                  code="story_owner_mismatch")
        board = self.progress(profile)
        # 条件不满足时不许通关：这正是"解锁了才能改"的规则。
        # 回退不受限制——玩家已经拥有的进度随时可以退。
        if cleared:
            missing = [item for item in board.story_requirements(section_id)
                       if not item["ok"]]
            if missing:
                raise ValidationError(
                    "解锁条件未满足：" + "；".join(item["text"] for item in missing),
                    code="story_locked")
        touched = 0
        # 缺行时补建：玩家点的就是「这段剧情我通了」，缺行正是要补的进度。
        if board.section(section_id) is None and cleared:
            self._section_row_or_create(profile, section_id, op, extra)
            board = self.progress(profile)
        # 战斗清单以依赖图为准：stories_catalog 只收录已解锁的衣装剧情，
        # 玩家还没拥有的那段拿不到 questBattleIds，但玩家点「通了」依然要落地。
        quest_ids = [int(q) for q in (meta.get("questBattleIds") or [])]
        if not quest_ids:
            entry = board.graph.section_sources(section_id).get("characterStory") or {}
            quest_ids = [int(q) for q in (entry.get("quests") or [])]
        if not quest_ids:
            quest_ids = [int(q) for q in board.graph.all_quests_of_section(section_id)]
        # 只改战斗（事实），小节 cleared 与 canPlay 由 sync 推导
        for qid in quest_ids:
            if board.quest(qid) is None and cleared:
                self._quest_row_or_create(profile, qid, op, extra)
                board = self.progress(profile)
            if board.set_quest(int(qid), cleared=cleared):
                touched += 1
        # 主线 / 支线由剧情链推 cleared；角色剧情、衣装剧情不归它管，
        # 它们的 cleared 就是这个入口自己负责的事实，直接写。
        if not board.manages(section_id):
            row = board.section(section_id)
            if row is not None and row.get("cleared") is not bool(cleared):
                row["cleared"] = cleared
                if cleared:
                    row["clearedAt"] = self.stamp()
                elif "clearedAt" in row:
                    row["clearedAt"] = None
                touched += 1
            extra.add("state.userSectionList[sectionId=%s]" % section_id)
        elif cleared:
            self._fill_forward(profile, extra, section_id)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")
        return {"sectionId": section_id, "cleared": cleared, "touched": touched}
    def _costume_entry(self, chara_id, live2d_id):
        rows = (self.costumes_catalog().get("charaCostumes") or {}).get(str(chara_id)) or []
        for row in rows:
            if str(row.get("live2dId")) == str(live2d_id):
                return row
        return None

    def _op_doppel_set(self, profile, op, _force, extra):
        """魔女化身解锁开关：只写 userDoppelList，不改卡片与 magia 等级。"""
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        unlocked = _bool(op.get("unlocked"), "unlocked")
        meta = (self.doppels_catalog().get("charaDoppel") or {}).get(str(chara_row.get("charaId"))) or {}
        doppel_id = meta.get("doppelId")
        if not doppel_id:
            raise ValidationError("角色 %s 没有魔女化身" % chara_row.get("charaId"), code="path_missing")
        board = self.board("chara", profile)
        hits = [row for row in board.cells("doppel", chara_row.get("charaId"))
                if str(row.get("doppelId")) == str(doppel_id)]
        if unlocked:
            if hits:
                raise ValidationError("这个魔女化身已经解锁了", code="already_present")
            board.add_cell("doppel", {
                "userId": profile["state"]["gameUser"]["userId"],
                "charaId": chara_row.get("charaId"),
                "doppelId": int(doppel_id),
                "createdAt": self.stamp(),
            })
            extra.add("state.userDoppelList")
        else:
            if not hits:
                raise ValidationError("这个魔女化身还没解锁", code="path_missing")
            board.drop_cell("doppel", chara_row.get("charaId"), "doppelId", doppel_id)
            extra.add("state.userDoppelList")

    def _op_costume_add(self, profile, op, _force, extra):
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        live2d_id = str(op.get("live2dId"))
        if self._costume_entry(chara_row.get("charaId"), live2d_id) is None:
            raise ValidationError("角色 %s 没有衣装 %s" % (chara_row.get("charaId"), live2d_id),
                                  code="path_missing")
        master_ids = self.live2d_ids(chara_row.get("charaId"))
        if master_ids is not None and live2d_id not in master_ids:
            raise ValidationError(
                "衣装 %s 不在游戏主数据里（客户端读取会失败），不能添加" % live2d_id,
                code="costume_unknown_live2d")
        board = self.board("chara", profile)
        for row in board.cells("costume", chara_row.get("charaId")):
            if str(row.get("live2dId")) == live2d_id:
                raise ValidationError("这件衣装已经拥有了", code="already_present")
        board.add_cell("costume", {
            "userId": profile["state"]["gameUser"]["userId"],
            "charaId": chara_row.get("charaId"),
            "live2dId": live2d_id,
        })
        extra.add("state.userLive2dList")

    def _op_costume_clean(self, profile, op, _force, extra):
        """删掉 userLive2dList 里主数据不存在的衣装（这份存档进不去游戏的常见原因）。"""
        master = self.live2d_master().get("chara") or {}
        rows = profile["state"].get("userLive2dList") or []
        removed = []
        for row in list(rows):
            chara_id = str(row.get("charaId"))
            allowed = master.get(chara_id)
            if allowed is None:
                continue
            if str(row.get("live2dId")) not in allowed:
                rows.remove(row)
                removed.append((row.get("charaId"), row.get("live2dId")))
        if not removed:
            raise ValidationError("没有主数据里不存在的衣装", code="already_present")
        extra.add("state.userLive2dList")

    # ---- 分支活动
    def _op_branch_choice(self, profile, op, _force, extra):
        """选一个分支。

        只写 eventBranchState[eventId].alternatives —— 那是"选过哪条分支"的
        唯一权威字段。pending / lastAlternative 是游戏内部事务状态，不碰。
        选择改变后要重跑推导：新分支可能解锁一批节点，旧状态的节点要收回。
        """
        event_id = _int(op.get("eventId"), "eventId", 1)
        alternative_id = _int(op.get("alternativeId"), "alternativeId", 1)
        cleared = _bool(op.get("cleared", True), "cleared")
        graph = self.chapter_graph
        event = graph.branch_event(event_id)
        if event is None:
            raise ValidationError("没有分支活动 %s 的数据" % event_id,
                                  code="path_missing")
        board = self.progress(profile)
        branch = board.branch()
        if cleared:
            changed, before, after = branch.choose(event_id, alternative_id)
        else:
            changed = branch.unchoose(event_id, alternative_id)
            before = after = branch.alternatives(event_id)
        if changed:
            extra.add("eventBranchState")
            extra.add("eventBranchState[%s]" % event_id)
            extra.add("state.userSectionList")
            extra.add("state.userQuestBattleList")
        return {"eventId": event_id, "alternativeId": alternative_id,
                "cleared": cleared, "changed": changed,
                "alternatives": {str(k): v for k, v in after.items()}}

    def _op_branch_item(self, profile, op, _force, extra):
        """改活动道具数量。

        所有活动都用这一条：活动的兑换券、奖章、钥匙、角色碎片都在
        userItemList 里，改数量就是改那一行的 quantity。
        分支活动的道具额外承担"解锁分部 / 重打消耗"的作用，
        所以改完要重跑推导（道具不足时相关节点会重新上锁）。
        """
        item_id = op.get("itemId")
        if not item_id:
            raise ValidationError("需要 itemId", code="invalid_value")
        quantity = _int(op.get("quantity"), "quantity", 0, 2 ** 53 - 1)
        board = self.progress(profile)
        changed, before, after = board.branch().set_item_quantity(item_id, quantity)
        if changed:
            extra.add("state.userItemList")
            extra.add("state.userItemList[itemId=%s]" % item_id)
        return {"itemId": item_id, "before": before, "after": after,
                "changed": changed}

    def _op_branch_quest(self, profile, op, _force, extra):
        """分支活动里单场战斗的通关状态。

        门控检查是分支活动特有的，状态写入走 ProgressBoard.set_quest，
        和主线、活动关卡共用同一条路径（含「通关即三星」）。
        """
        quest_id = op.get("questBattleId")
        if quest_id is None:
            raise ValidationError("需要 questBattleId", code="invalid_value")
        cleared = _bool(op.get("cleared"), "cleared")
        graph = self.chapter_graph
        event_id = graph.branch_of_quest(quest_id)
        if event_id is None:
            raise ValidationError("%s 不是分支活动的关卡" % quest_id,
                                  code="path_missing")
        board = self.progress(profile)
        branch = board.branch()
        if cleared and not branch.branch_open(int(quest_id)):
            missing = [item["text"] for item in branch.branch_requirements(quest_id)
                       if not item["ok"]]
            raise ValidationError("解锁条件未满足：" + "；".join(missing),
                                  code="branch_locked")
        board.set_quest(int(quest_id), cleared=cleared, create=cleared)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")
        return {"questBattleId": quest_id, "eventId": event_id,
                "cleared": cleared}

    def _op_costume_remove(self, profile, op, _force, extra):
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        live2d_id = str(op.get("live2dId"))
        entry = self._costume_entry(chara_row.get("charaId"), live2d_id) or {}
        if live2d_id == "00" or entry.get("default"):
            raise ValidationError("默认服装不能设为未获取（战斗与剧情都要用它）",
                                  code="costume_default_locked")
        if str(chara_row.get("live2dId")) == live2d_id:
            raise ValidationError("这件衣装正在穿着，先换成别的再取消获取", code="costume_in_use")
        rows = profile["state"].get("userLive2dList") or []
        target = None
        for row in rows:
            if (str(row.get("charaId")) == str(chara_row.get("charaId"))
                    and str(row.get("live2dId")) == live2d_id):
                target = row
                break
        if target is None:
            raise ValidationError("这件衣装还没获取", code="path_missing")
        rows.remove(target)
        extra.add("state.userLive2dList")
        # 衣装没了，它的剧情段也没有存在依据：连带回退并删行
        board = self.progress(profile)
        removed = board.drop_costume_story(int(chara_row.get("charaId")), live2d_id)
        if removed:
            extra.add("state.userSectionList")
            extra.add("state.userQuestBattleList")
        return {"charaId": chara_row.get("charaId"), "live2dId": live2d_id,
                "stories": removed}

    def _op_costume_equip(self, profile, op, _force, extra):
        chara_row = self._find_chara_row(profile, op.get("charaId"))
        live2d_id = str(op.get("live2dId"))
        entry = self._costume_entry(chara_row.get("charaId"), live2d_id)
        if entry is None:
            raise ValidationError("角色 %s 没有衣装 %s" % (chara_row.get("charaId"), live2d_id),
                                  code="path_missing")
        owned = any(str(row.get("charaId")) == str(chara_row.get("charaId"))
                    and str(row.get("live2dId")) == live2d_id
                    for row in self.rows("userLive2dList"))
        if not owned and not (live2d_id == "00" or entry.get("default")):
            raise ValidationError("还没获取这件衣装", code="costume_not_owned")
        if str(chara_row.get("live2dId")) == live2d_id:
            raise ValidationError("已经是这件衣装", code="already_present")
        chara_row["live2dId"] = live2d_id
        extra.add("state.userCharaList[charaId=%s].live2dId" % chara_row.get("charaId"))

    # ---- 记忆结晶

    def _find_piece(self, profile, op):
        rows = profile["state"].get("userPieceList") or []
        if op.get("id"):
            for row in rows:
                if row.get("id") == op.get("id"):
                    return row
        if op.get("pieceId") is not None:
            hits = [row for row in rows if str(row.get("pieceId")) == str(op.get("pieceId"))]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                raise ValidationError("该结晶有多枚，请用 id 指定", code="path_ambiguous")
        raise ValidationError("找不到记忆结晶", code="path_missing")

    def _op_piece_set(self, profile, op, _force, extra):
        piece = self._find_piece(profile, op)
        board = self.board("piece", profile)
        uid = piece.get("id")
        field = op.get("field")
        if field in ("attack", "defense", "hp"):
            # 结晶数值被服务端硬校验（unverified_piece_stats），只能靠等级/突破推算
            raise ValidationError(
                "attack/defense/hp 由等级与突破推算，不能直接改；请改 level / lbCount",
                code="stat_readonly")
        if field not in ("level", "lbCount", "experience", "protect", "archive"):
            raise ValidationError("不允许修改结晶字段: %r" % (field,), code="invalid_value")
        if field == "protect":
            board.set_field(uid, field, _bool(op.get("value"), field))
            extra.add("state.userPieceList[id=%s].protect" % uid)
            return
        if field == "archive":
            board.set_field(uid, field, _int(op.get("value"), field, 0, 2 ** 53 - 1))
            extra.add("state.userPieceList[id=%s].archive" % uid)
            return
        master = self.masters.piece(piece.get("pieceId"))
        if not master:
            raise ValidationError("结晶 %s 没有成长数据，无法推算数值" % piece.get("pieceId"),
                                  code="missing_growth_master")
        lb_count = piece.get("lbCount") or 0
        if field == "lbCount":
            lb_count = _int(op.get("value"), "lbCount", 0, 4)
            board.set_field(uid, "lbCount", lb_count)
        level = piece.get("level")
        cap = growth.piece_max_level(master["rank"], lb_count)
        if field == "level":
            level = _int(op.get("value"), "level", 1, cap)
            board.set_field(uid, "level", level)
            board.set_field(uid, "experience", 0)
        elif field == "experience":
            level = _int(level, "level", 1, cap)
            cap_exp = growth.piece_experience_cap(level, master["rank"], lb_count)
            board.set_field(uid, "experience",
                            _int(op.get("value"), "experience", 0,
                                 max(0, cap_exp - 1) if cap_exp else 0))
        else:
            level = min(_int(level, "level", 1, cap), cap)
            board.set_field(uid, "level", level)
        piece.update(growth.piece_stats(master, piece["level"], lb_count))
        for key in ("level", "experience", "lbCount", "attack", "defense", "hp"):
            extra.add("state.userPieceList[id=%s].%s" % (uid, key))
    def _op_piece_set_all_levels(self, profile, op, _force, extra):
        level = _int(op.get("level"), "level", 1, 50)
        touched = 0
        for piece in profile["state"].get("userPieceList") or []:
            master = self.masters.piece(piece.get("pieceId"))
            if not master:
                continue
            lb = piece.get("lbCount") or 0
            cap = growth.piece_max_level(master["rank"], lb)
            use = min(level, cap)
            piece["level"] = use
            piece["experience"] = 0
            piece.update(growth.piece_stats(master, use, lb))
            for key in ("level", "experience", "attack", "defense", "hp"):
                extra.add("state.userPieceList[id=%s].%s" % (piece.get("id"), key))
            touched += 1
        if not touched:
            raise ValidationError("没有可推算的结晶（缺少成长数据）", code="missing_growth_master")

    def _op_piece_add(self, profile, op, _force, extra):
        piece_id = op.get("pieceId")
        master = self.masters.piece(piece_id)
        if not master:
            raise ValidationError("结晶 %s 没有官方基础数值，无法生成合法行" % (piece_id,),
                                  code="missing_growth_master")
        board = self.board("piece", profile)
        # 记忆结晶可以重复获取：同一 pieceId 允许多枚，每枚有独立的 id 与等级/突破。
        lb_count = _int(op.get("lbCount", 0), "lbCount", 0, 4)
        cap = growth.piece_max_level(master["rank"], lb_count)
        level = _int(op.get("level", 1), "level", 1, cap)
        stats = growth.piece_stats(master, level, lb_count)
        owner = profile["state"]["gameUser"]["userId"]
        row = {
            "id": str(uuid.uuid4()),
            "userId": owner,
            "pieceId": int(piece_id) if str(piece_id).isdigit() else piece_id,
            "level": level,
            "experience": 0,
            "lbCount": lb_count,
            "attack": stats["attack"],
            "defense": stats["defense"],
            "hp": stats["hp"],
            "protect": False,
            "archive": 0,
            "createdAt": self.stamp(),
        }
        board.add(row)
        extra.add("state.userPieceList")
        return row

    # 环彩羽（charaId 1001）是剧情起点，任何存档都必须保留。
    PROTECTED_CHARA_IDS = frozenset({1001})

    # ---- 活动（剧情 / 战斗完成状态）
    #
    # 活动目录来自数据包逐域提取（tools/build_event_catalog.py → data/event-catalog.json），
    # 不依赖存档反推：存档里 177 个活动只留下了 8 个的记录，其余必须靠目录枚举。
    # 完成状态落在三张表：
    #   userSectionList        {sectionId, canPlay, cleared, clearedAt}
    #   userQuestBattleList    {questBattleId, cleared, clearCount, rewardDone, missionStatus1-3}
    #   userQuestAdventureList {adventureId: "101101-1", skipped}

    def event_catalog(self):
        if getattr(self, "_event_catalog_cache", None) is None:
            path = os.path.join(_DATA_DIR, "event-catalog.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._event_catalog_cache = json.load(handle)
            except Exception:
                self._event_catalog_cache = {"events": [], "keys": [], "counts": {}}
        return self._event_catalog_cache

    def _event_state_index(self, profile=None):
        """存档里三张状态表的索引，供活动视图查询。

        编辑事务里必须传 working（profile 参数），否则拿到的是 self.profile 的行，
        修改会绕过事务副本，diff 与回滚都失效。
        """
        state = (profile or self.profile).get("state") or {}
        sections = {}
        for row in state.get("userSectionList") or []:
            sid = row.get("sectionId")
            if sid is not None:
                sections[int(sid)] = row
        quests = {}
        for row in state.get("userQuestBattleList") or []:
            qid = row.get("questBattleId")
            if qid is not None:
                quests[int(qid)] = row
        adventures = {}
        for row in state.get("userQuestAdventureList") or []:
            aid = row.get("adventureId")
            if aid is not None:
                adventures[str(aid)] = row
        return sections, quests, adventures

    def events_view(self, family=None, query=None, only=None, offset=0, limit=500):
        """活动一览：目录全量 + 存档完成度。

        only: uncleared / cleared / untouched（存档里完全没有记录的）
        """
        catalog = self.event_catalog()
        sections, quests, adventures = self._event_state_index()
        rows = []
        for entry in catalog.get("events") or []:
            if family and entry.get("family") != family:
                continue
            sec_ids = [s.get("id") for s in (entry.get("sections") or [])]
            quest_ids = [q.get("id") for q in (entry.get("quests") or [])]
            adv_ids = entry.get("adventures") or []

            sec_done = sum(1 for sid in sec_ids if (sections.get(int(sid)) or {}).get("cleared"))
            quest_done = sum(1 for qid in quest_ids if (quests.get(int(qid)) or {}).get("cleared"))
            adv_done = sum(1 for aid in adv_ids if not (adventures.get(str(aid)) or {}).get("skipped")
                           and adventures.get(str(aid)) is not None)
            touched = bool(sec_done or quest_done or adv_done)

            if only == "cleared" and not (quest_ids and quest_done == len(quest_ids)):
                continue
            if only == "uncleared" and not quest_ids:
                continue
            if only == "uncleared" and quest_done == len(quest_ids):
                continue
            if only == "untouched" and touched:
                continue
            if query:
                needle = query.lower()
                hay = " ".join(str(x) for x in (
                    entry.get("key"), entry.get("name"), entry.get("eventId"),
                    " ".join(g.get("label") or "" for g in entry.get("groups") or []),
                ) if x)
                if needle not in hay.lower():
                    continue

            groups = [g for g in (entry.get("groups") or []) if g.get("label")]
            rows.append({
                "key": entry.get("key"),
                "family": entry.get("family"),
                "eventId": entry.get("eventId"),
                "name": entry.get("name"),
                "start": entry.get("start"),
                "end": entry.get("end"),
                "basis": entry.get("basis"),
                "groups": [g.get("label") for g in groups],
                "sectionCount": len(sec_ids),
                "questCount": len(quest_ids),
                "adventureCount": len(adv_ids),
                "sectionCleared": sec_done,
                "questCleared": quest_done,
                "adventureDone": adv_done,
                "touched": touched,
            })
        rows.sort(key=lambda row: (row.get("start") or "9999", row.get("family") or "",
                                   row.get("eventId") or 0))
        families = {}
        for entry in catalog.get("events") or []:
            fam = entry.get("family")
            families[fam] = families.get(fam, 0) + 1
        return {"rows": rows[offset: offset + limit], "total": len(rows),
                "families": [{"key": k, "count": v} for k, v in sorted(families.items())],
                "catalogTotal": len(catalog.get("events") or []), "counts": catalog.get("counts") or {}}

    def _event_mission_catalog(self):
        """战斗任务条件文本（MCATBIN1 导出），用于把 missionStatusN 翻成可读文本。"""
        if getattr(self, "_event_mission_cache", None) is None:
            path = os.path.join(_DATA_DIR, "quest-meta.json")
            try:
                with open(path, encoding="utf-8") as handle:
                    self._event_mission_cache = json.load(handle)
            except Exception:
                self._event_mission_cache = {"sections": {}, "quests": {}}
        return self._event_mission_cache

    def event_detail(self, key):
        """单个活动详情：按游戏内分组展示小节与战斗，含非线性剧情的分部信息。"""
        catalog = self.event_catalog()
        entry = None
        for row in catalog.get("events") or []:
            if row.get("key") == key:
                entry = row
                break
        if entry is None:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        sections, quests, adventures = self._event_state_index()
        meta = self._event_mission_catalog()
        quest_meta = meta.get("quests") or {}

        def section_row(item):
            sid = int(item.get("id"))
            row = sections.get(sid) or {}
            known = self.catalog.data.get("sections", {}).get(str(sid)) or {}
            return {
                "sectionId": sid,
                "label": item.get("label") or known.get("title") or known.get("area")
                         or ("小节 %d" % sid),
                "note": item.get("note"),
                "group": item.get("group"),
                "cleared": bool(row.get("cleared")),
                "canPlay": bool(row.get("canPlay")),
                "clearedAt": row.get("clearedAt"),
                "present": bool(row),
            }

        def quest_row(item):
            qid = int(item.get("id"))
            row = quests.get(qid) or {}
            extra = quest_meta.get(str(qid)) or {}
            missions = []
            for index in (1, 2, 3):
                status = row.get("missionStatus%d" % index)
                if not status and not row:
                    missions.append(None)
                    continue
                master = ((extra.get("missions") or [])[index - 1] if extra.get("missions")
                          else None) or {}
                missions.append({"status": status, "text": master.get("description")})
            return {
                "questBattleId": qid,
                "label": item.get("label") or ("关卡 %d" % qid),
                "note": item.get("note"),
                "group": item.get("group"),
                "sectionId": item.get("section"),
                "index": item.get("index"),
                "difficulty": item.get("difficulty"),
                "boss": bool(item.get("boss")),
                "cleared": bool(row.get("cleared")),
                "clearCount": int(row.get("clearCount") or 0),
                "rewardDone": bool(row.get("rewardDone")),
                "maxDamage": int(row.get("maxDamage") or 0),
                "present": bool(row),
                "missions": missions,
            }

        def adventure_row(aid):
            row = adventures.get(str(aid)) or {}
            return {"adventureId": str(aid), "present": bool(row),
                    "skipped": bool(row.get("skipped"))}

        def challenge_row(item):
            cid = int(item.get("id"))
            owner = self._challenge_owner(cid)
            row = owner[1] if owner else None
            # 目标次数来自挑战定义（存档行的 count 是另一回事，多数任务恒为 0）
            target = int(item.get("target") or 0)
            cleared = int((row or {}).get("clearedCount") or 0)
            return {
                "challengeId": cid,
                "label": item.get("label") or ("任务 %d" % cid),
                "note": item.get("note"),
                "group": item.get("group"),
                "questBattleId": item.get("quest"),
                "table": owner[0] if owner else None,
                "present": bool(row),
                "clearedCount": cleared,
                "count": target,
                "rowCount": int((row or {}).get("count") or 0),
                "received": bool((row or {}).get("receivedAt")),
                "done": bool(target > 0 and cleared >= target),
            }

        section_rows = [section_row(item) for item in entry.get("sections") or []]
        quest_rows = [quest_row(item) for item in entry.get("quests") or []]
        challenge_rows = [challenge_row(item) for item in entry.get("challenges") or []]
        groups = []
        for group in entry.get("groups") or []:
            label = group.get("label")
            if not label:
                continue
            groups.append({
                "key": group.get("key") or label,
                "label": label,
                "note": group.get("note"),
                "sections": [row for row in section_rows if row.get("group") == label],
                "quests": [row for row in quest_rows if row.get("group") == label],
                "challenges": [row for row in challenge_rows if row.get("group") == label],
            })
        loose = [row for row in quest_rows
                 if not row.get("group") or all(g["label"] != row.get("group") for g in groups)]
        # 登录剧情的分话标题：adventureId -> 「第 N 话」
        titles = entry.get("storyTitles") or {}
        adventure_rows = []
        for index, aid in enumerate(entry.get("adventures") or [], 1):
            row = adventure_row(aid)
            row["title"] = titles.get(aid) or ("第 %d 话" % index)
            row["index"] = index
            adventure_rows.append(row)

        payload = {
            "key": entry.get("key"), "family": entry.get("family"),
            "eventId": entry.get("eventId"), "name": entry.get("name"),
            "start": entry.get("start"), "end": entry.get("end"),
            "basis": entry.get("basis"),
            "groups": groups,
            "ungrouped": loose,
            "sections": section_rows,
            "quests": quest_rows,
            "challenges": challenge_rows,
            "adventures": adventure_rows,
            "adventureMode": entry.get("family") in ("login-story",),
        }
        # 心魔战：组记录（membership）单独一块，字段由引擎维护
        if entry.get("family") == "group-battle" and entry.get("battle"):
            for row in self.heart_state().get("rows") or []:
                if row["eventId"] == entry.get("eventId"):
                    payload["heart"] = row
                    break
        if entry.get("family") == "arena":
            payload["arena"] = self._arena_detail()
        # 分支活动：剧情树 + 选项 + 条件
        if entry.get("eventId") is not None:
            tree = self.branch_detail(int(entry.get("eventId")))
            if tree is not None:
                payload["branch"] = tree
        # 活动道具：所有活动都要有。按 item-groups 的 activityId 关联，
        # 没有关联道具的活动返回空列表（界面显示"这个活动没有专属道具"）。
        if entry.get("eventId") is not None:
            payload["activityItems"] = self.activity_items(int(entry.get("eventId")))
        return payload

    def activity_items(self, event_id):
        """这个活动用到的道具，带名称、图标、当前持有量。

        关联来自 item-groups.json 的 activityId 字段（1139 个道具带这个字段，
        覆盖 471 个活动）。编辑器收录的活动里 153 个能对上。
        """
        groups = self.item_layout().get("items") or {}
        meta = self.catalog.data.get("items") or {}
        rows = []
        for item_id, info in groups.items():
            if info.get("activityId") is None:
                continue
            if int(info["activityId"]) != int(event_id):
                continue
            row_meta = meta.get(item_id) or {}
            base = str(item_id).lower()
            rows.append({
                "itemId": item_id,
                "name": row_meta.get("name") or item_id,
                "unit": row_meta.get("unit"),
                "desc": row_meta.get("desc") or row_meta.get("short"),
                "family": info.get("familyLabel"),
                "group": info.get("groupLabel"),
                "have": self._item_quantity_of(item_id),
                "icon": (self._asset_url("items", base + ".png")
                         or self._asset_url("branch-items", base + ".png")),
            })
        rows.sort(key=lambda r: (r["family"] or "", r["itemId"]))
        return rows

    def _item_quantity_of(self, item_id):
        for row in self.rows("userItemList"):
            if str(row.get("itemId")) == str(item_id):
                try:
                    return int(row.get("quantity") or 0)
                except (TypeError, ValueError):
                    return 0
        return 0

    def branch_detail(self, event_id):
        """分支活动的剧情树，供界面画图与编辑。

        节点按 pointX / pointY 定位，连线来自 connectPointId。
        每个节点给出三样东西：能不能打、缺什么条件、当前选择状态。
        """
        graph = self.chapter_graph
        event = graph.branch_event(event_id)
        if event is None:
            return None
        board = self.progress(self.profile)
        branch = board.branch()
        alternatives = branch.alternatives(event_id)
        quest_rows = {int(r.get("questBattleId")): r
                      for r in self.rows("userQuestBattleList")}
        cleared = {qid for qid, row in quest_rows.items()
                   if row.get("cleared") is True}

        points = {}
        for key, point in (event.get("points") or {}).items():
            quest_id = int(key)
            requirements = branch.branch_requirements(quest_id)
            row = quest_rows.get(quest_id) or {}
            points[str(quest_id)] = {
                "questBattleId": quest_id,
                "pointId": point.get("pointId"),
                "partNo": point.get("partNo"),
                "charaId": point.get("charaId"),
                "title": point.get("title"),
                "x": point.get("x"),
                "y": point.get("y"),
                "branch": point.get("branch"),
                "hidden": point.get("hidden"),
                "connects": point.get("connects") or [],
                "operand": point.get("operand"),
                "storyId": point.get("storyId"),
                "sectionTitle": point.get("sectionTitle"),
                "storyTitle": point.get("storyTitle"),
                "choices": point.get("choices") or [],
                "conditionTexts": point.get("conditionTexts") or [],
                "replay": point.get("replay"),
                "present": bool(row),
                "cleared": quest_id in cleared,
                "open": branch.branch_open(quest_id),
                "requirements": requirements,
                "missing": [item for item in requirements if not item["ok"]],
            }

        # 需要哪些道具：分部门票 + 重打消耗，去重后带上名称、图标与持有量。
        # 界面显示中文名和贴图，ID 只留作内部键。
        item_meta = self.catalog.data.get("items") or {}
        items = {}
        for part in event.get("parts") or []:
            item_id = part.get("itemId")
            if item_id:
                items[item_id] = {"itemId": item_id, "use": "part",
                                  "label": part.get("name"),
                                  "quantity": part.get("count")}
        for point in (event.get("points") or {}).values():
            replay = point.get("replay") or {}
            if replay.get("itemId"):
                items.setdefault(replay["itemId"], {
                    "itemId": replay["itemId"], "use": "replay",
                    "label": None, "quantity": replay.get("quantity"),
                })
        for item in items.values():
            item["have"] = branch._item_quantity(item["itemId"])
            meta = item_meta.get(item["itemId"]) or {}
            item["name"] = meta.get("name") or item["itemId"]
            item["unit"] = meta.get("unit")
            item["desc"] = meta.get("desc") or meta.get("short")
            # 图标先找专用的活动道具图，再退回通用道具图。
            # 有些活动从未在私服开启，客户端里没有它们的贴图——
            # 那时 icon 为 None，界面用文字占位，不显示破图。
            base = str(item["itemId"]).lower()
            item["icon"] = (self._asset_url("branch-items", base + ".png")
                            or self._asset_url("items", base + ".png"))

        return {
            "eventId": event_id,
            "name": event.get("name"),
            "parts": event.get("parts") or [],
            "alternatives": {str(k): v for k, v in alternatives.items()},
            "points": points,
            "items": sorted(items.values(), key=lambda x: x["itemId"]),
        }

    def _tx_snapshot(self):
        """打开存档时的状态快照：重置类操作据此判断「哪些行是自己补出来的」。"""
        snapshot = getattr(self, "_tx_baseline", None)
        if snapshot:
            return snapshot
        if getattr(self, "_session_baseline", None) is None:
            self._session_baseline = copy.deepcopy(self.profile)
        return self._session_baseline

    def _section_owner(self, section_id):
        """该小节在打开存档时是否已存在（用会话基线判断，防止重置留下痕迹）。"""
        baseline = self._tx_snapshot()
        state = (baseline or {}).get("state") or {}
        target = int(section_id)
        for row in state.get("userSectionList") or []:
            if int(row.get("sectionId") or 0) == target:
                return row
        return None

    def _battle_owner(self, quest_id):
        baseline = self._tx_snapshot()
        state = (baseline or {}).get("state") or {}
        target = int(quest_id)
        for row in state.get("userQuestBattleList") or []:
            if int(row.get("questBattleId") or 0) == target:
                return row
        return None

    EVENT_CHALLENGE_TABLES = ("userTotalChallengeList", "userDailyChallengeList",
                              "userLimitedChallengeList", "userDoppelChallengeList")

    def _challenge_owner(self, challenge_id, profile=None):
        """挑战落在四张表之一：按存档实际内容确认，而不是按号段猜。"""
        state = (profile or self.profile).get("state") or {}
        target = int(challenge_id)
        for table in self.EVENT_CHALLENGE_TABLES:
            for row in state.get(table) or []:
                if int(row.get("challengeId") or 0) == target:
                    return table, row
        return None

    def _op_event_challengeSet(self, profile, op, _force, extra):
        """活动任务（挑战）：达成次数与目标次数。

        挑战行不存在时按目标表补齐；表由存档里其余行的归属决定，没有别行可参照时
        才按号段落到 userLimitedChallengeList / userTotalChallengeList。
        """
        key = op.get("key")
        challenge_id = _int(op.get("challengeId"), "challengeId", 1, 2 ** 31 - 1)
        entry = self._event_entry(key) if key else None
        if key and entry is None:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        if entry is not None:
            known = {c.get("id") for c in entry.get("challenges") or []}
            if challenge_id not in known:
                raise ValidationError("%s 里没有任务 %d" % (key, challenge_id),
                                      code="invalid_value")

        table = op.get("table")
        if table is not None and table not in self.EVENT_CHALLENGE_TABLES:
            raise ValidationError("未知的挑战表 %s" % table, code="invalid_value")
        if table is None:
            owner = self._challenge_owner(challenge_id, profile)
            if owner:
                table = owner[0]
            elif "count" in op:
                # 活动任务（带目标次数）只能落 userLimitedChallengeList，
                # userTotalChallengeList 没有 count 字段。
                table = "userLimitedChallengeList"
            else:
                table = "userTotalChallengeList"

        rows = profile["state"].setdefault(table, [])
        row = None
        for item in rows:
            if int(item.get("challengeId") or 0) == challenge_id:
                row = item
                break
        if row is None:
            row = {"userId": profile["state"]["gameUser"]["userId"],
                   "challengeId": challenge_id}
            if table == "userLimitedChallengeList":
                row.update({"clearedCount": 0, "count": 0, "update": False})
            else:
                row.update({"clearedCount": 0})
                if table != "userDoppelChallengeList":
                    row.update({"clearedAt": None, "receivedAt": None})
                else:
                    row.update({"update": False})
            rows.append(row)
            extra.add("state.%s" % table)

        changed = []
        if "clearedCount" in op:
            value = _int(op.get("clearedCount"), "clearedCount", 0, 999999)
            if int(row.get("clearedCount") or 0) != value:
                row["clearedCount"] = value
                changed.append("clearedCount")
        if "count" in op:
            if "count" not in row:
                raise ValidationError("%s 没有 count 字段" % table, code="invalid_argument")
            value = _int(op.get("count"), "count", 0, 999999)
            if int(row.get("count") or 0) != value:
                row["count"] = value
                changed.append("count")
        if "received" in op:
            if "receivedAt" not in row:
                raise ValidationError("%s 没有 receivedAt 字段" % table,
                                      code="invalid_argument")
            value = self.stamp() if op.get("received") else None
            row["receivedAt"] = value
            changed.append("receivedAt")
        if changed:
            extra.add("state.%s" % table)
        return {"challengeId": challenge_id, "table": table, "changed": changed}

    def _event_entry(self, key):
        for row in self.event_catalog().get("events") or []:
            if row.get("key") == key:
                return row
        return None

    def _op_event_questSet(self, profile, op, _force, extra):
        """单个战斗：通关状态、通关次数、奖励领取、三个任务条件。

        状态写入统一走 ProgressBoard.set_quest —— 它是战斗行的唯一写入口，
        「通关即三星」的规则在那里，这里不再自己写一遍。
        """
        key = op.get("key")
        quest_id = _int(op.get("questBattleId"), "questBattleId", 1, 2 ** 31 - 1)
        entry = self._event_entry(key)
        if entry is None and key:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        if entry is not None and quest_id not in {q.get("id") for q in entry.get("quests") or []}:
            raise ValidationError("%s 里没有战斗 %d" % (key, quest_id), code="invalid_value")

        board = self.progress(profile)
        if board.quest(quest_id) is None:
            board.set_quest(quest_id, cleared=False, create=True)
            extra.add("state.userQuestBattleList")

        cleared = bool(op["cleared"]) if "cleared" in op else None
        count = _int(op.get("clearCount"), "clearCount", 0, 999999) \
            if "clearCount" in op else None
        reward = bool(op["rewardDone"]) if "rewardDone" in op else None
        missions = op.get("missions")
        if isinstance(missions, list):
            if len(missions) != 3:
                raise ValidationError("missions 需要 3 项", code="invalid_value")
            checked = []
            for status in missions:
                if status is None:
                    checked.append(None)
                    continue
                value = str(status).upper()
                if value not in ("CLEARED", "NON_CLEAR", "NONE"):
                    raise ValidationError("任务状态只能是 CLEARED / NON_CLEAR / NONE",
                                          code="invalid_value")
                checked.append(value)
            missions = checked
        else:
            missions = None

        board.set_quest(quest_id, cleared=cleared, clear_count=count,
                        reward_done=reward, missions=missions)
        # 通关次数>0 也要算通关（游戏里打过至少一次就是已通）
        if count and cleared is None:
            row = board.quest(quest_id) or {}
            if row.get("cleared") is not True:
                board.set_quest(quest_id, cleared=True)
        extra.add("state.userQuestBattleList")
        return {"questBattleId": quest_id, "changed": []}

    def _op_event_sectionSet(self, profile, op, _force, extra):
        """单个剧情小节：通关状态与可挑战状态。

        小节的 cleared 不是独立开关。游戏在 settlement.js:1413 completeSection()
        里按「该小节的判据战斗全部通关」推导它，单靠写小节行会得到
        「小节已通、里面 0/3 关」这种存档里不可能出现的组合，界面看着就像
        按钮没生效。所以这里改成连动：全通则把该节战斗一起标通（并补首通
        奖励与三条任务条件），回退则一起退回并清零次数。

        canPlay 仍然单独可写：它是「解锁」而不是「进度」。
        """
        key = op.get("key")
        section_id = _int(op.get("sectionId"), "sectionId", 1, 2 ** 31 - 1)
        entry = self._event_entry(key)
        if entry is None and key:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        if entry is not None and section_id not in {s.get("id") for s in entry.get("sections") or []}:
            raise ValidationError("%s 里没有小节 %d" % (key, section_id), code="invalid_value")

        row = self._event_ensure_section(profile, section_id, extra,
                                         can_play=bool(op.get("canPlay", True)))
        stamp = self.stamp()
        changed = []
        battles = 0
        if "cleared" in op:
            value = bool(op.get("cleared"))
            quest_ids = [int(q.get("id")) for q in (entry or {}).get("quests") or []
                         if q.get("section") is not None
                         and int(q.get("section")) == section_id]
            # 该节下的战斗一起动：小节通关 == 这些战斗都通关。
            # 走 ProgressBoard.set_quest（战斗行的唯一写入口），
            # 「通关即三星」以及补建缺行都在那里，这里不再写第二遍。
            if quest_ids:
                board = self.progress(profile)
                for quest_id in quest_ids:
                    if board.quest(quest_id) is None:
                        board.set_quest(quest_id, cleared=False, create=True)
                    before = (board.quest(quest_id) or {}).get("cleared")
                    if bool(before) != value:
                        board.set_quest(quest_id, cleared=value,
                                        clear_count=0 if value is False else None)
                        battles += 1
                extra.add("state.userQuestBattleList")
            if bool(row.get("cleared")) != value:
                row["cleared"] = value
                row["clearedAt"] = stamp if value else None
                if value:
                    row["canPlay"] = True
                changed.append("cleared")
            elif battles:
                changed.append("cleared")
        if "canPlay" in op:
            value = bool(op.get("canPlay"))
            if bool(row.get("canPlay")) != value:
                row["canPlay"] = value
                changed.append("canPlay")
        if changed:
            extra.add("state.userSectionList")
        return {"sectionId": section_id, "changed": changed, "quests": battles}

    def _op_event_groupSet(self, profile, op, _force, extra):
        """按分组批量设置：group 是活动内的分组标签（如「挑战」「HARD」「２部」）。"""
        key = op.get("key")
        entry = self._event_entry(key)
        if entry is None:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        label = op.get("group")
        if not any(g.get("label") == label for g in entry.get("groups") or []):
            raise ValidationError("%s 里没有分组 %s" % (key, label), code="invalid_value")
        value = bool(op.get("cleared"))
        scope = (op.get("scope") or "all").lower()
        if scope not in ("all", "quests", "sections"):
            raise ValidationError("scope 只能是 all / quests / sections", code="invalid_value")

        stamp = self.stamp()
        touched = 0
        if scope in ("all", "sections"):
            for item in entry.get("sections") or []:
                if item.get("group") != label:
                    continue
                row = self._event_ensure_section(profile, item.get("id"), extra)
                if bool(row.get("cleared")) != value:
                    row["cleared"] = value
                    row["clearedAt"] = stamp if value else None
                    if value:
                        row["canPlay"] = True
                    touched += 1
        if scope in ("all", "quests"):
            for item in entry.get("quests") or []:
                if item.get("group") != label:
                    continue
                row = self._event_ensure_battle(profile, item.get("id"), extra)
                if bool(row.get("cleared")) != value:
                    row["cleared"] = value
                    if value:
                        row["clearCount"] = max(1, int(row.get("clearCount") or 0))
                        row["firstClearedAt"] = row.get("firstClearedAt") or stamp
                        row["lastClearedAt"] = stamp
                    else:
                        row["clearCount"] = 0
                        row["rewardDone"] = False
                    touched += 1
        if touched:
            extra.add("state.userSectionList")
            extra.add("state.userQuestBattleList")
        return {"key": key, "group": label, "scope": scope, "changed": touched}

    def _event_ensure_section(self, profile, section_id, extra, can_play=True):
        """活动小节：走进度板块，不再有第二套实现。

        canPlay 不接受写入——行存在即可玩（游戏建行时唯一赋值 true）。
        """
        board = self.progress(profile)
        row = board.section(section_id)
        if row is None:
            row, created = board.store.ensure("userSectionList", "sectionId",
                                              int(section_id),
                                              board._section_template())
            if created:
                getattr(self, "_tx_created_sections", set()).add(int(section_id))
            extra.add("state.userSectionList")
        return _DictRow(row)

    def _event_ensure_battle(self, profile, quest_id, extra):
        board = self.progress(profile)
        row = board.quest(quest_id)
        if row is None:
            board.set_quest(quest_id, cleared=False, create=True)
            row = board.quest(quest_id)
            if row is None:
                # 建行需要显式 cleared，活动逻辑自己设
                board.store.ensure("userQuestBattleList", "questBattleId",
                                   int(quest_id), board._quest_template())
                row = board.quest(quest_id)
            extra.add("state.userQuestBattleList")
        return _DictRow(row)

    # ---- 挑战状态（歼灭战 / 博物馆 / scene0 / 每日任务 / 限定任务 / 魔女化身任务）
    #
    # 这几类活动的完成状态不在 section/battle 表，而在 challenge 表：
    #   userTotalChallengeList    {challengeId, clearedCount, clearedAt, receivedAt}
    #   userDailyChallengeList    同上
    #   userLimitedChallengeList  {challengeId, clearedCount, count, update}
    #   userDoppelChallengeList   {challengeId, clearedCount, clearedAt, receivedAt, update}
    # 直接按行编辑，不依赖 catalog.challenges 的文本覆盖（只有 361 条，不全）。

    # ---- 竞技场
    #
    # 状态横跨两张表，服务端两处都读（offline/src/arena.js 与 arena-progress.js）：
    #   state.userArenaBattle   freeRankArenaPoint / currentFreeRankClassType（由积分推算）
    #                           rankingArenaPoint / 两个 TotalBattleCount / createdAt
    #   state.gameUser          镜像了 freeRankArenaPoint 与 rankingArenaPoint，
    #                           外加连胜、累计胜场、剩余场次、可见性
    # 排名赛每期状态在 profile.localArenaRanking（不存在 = 本期没打过），
    # 战报在 profile.arenaHistory / arenaMatch / arenaLastOpponent / arenaReceipts。

    ARENA_STATE_FIELDS = ("freeRankArenaPoint", "rankingArenaPoint",
                          "currentRankingTotalBattleCount", "currentRankMatchTotalBattleCount")
    ARENA_USER_FIELDS = ("freeRankArenaPoint", "rankingArenaPoint",
                         "numberOfFreeRankConsecutiveWins", "numberOfFreeRankTotalWins",
                         "remainBattleCountOfRanking", "remainReloadCountOfRanking",
                         "eventArenaMissionPoint",
                         "numberOfEventArenaMissionConsecutiveWins")

    def arena_view(self):
        """竞技场：积分 / 段位 / 连胜 / 排名赛每期状态。"""
        holder = self.state.get("userArenaBattle") or {}
        user = self.state.get("gameUser") or {}
        rows = []
        for field in self.ARENA_STATE_FIELDS + ("currentFreeRankClassType",):
            rows.append({"scope": "userArenaBattle", "field": field,
                         "value": holder.get(field),
                         "editable": field in self.ARENA_STATE_FIELDS})
        for field in self.ARENA_USER_FIELDS:
            rows.append({"scope": "gameUser", "field": field,
                         "value": user.get(field),
                         "editable": field in self.ARENA_USER_FIELDS})
        ranking = self.profile.get("localArenaRanking") or {}
        periods = ranking.get("periods") or {}
        return {
            "freeRankArenaPoint": holder.get("freeRankArenaPoint"),
            "currentFreeRankClassType": holder.get("currentFreeRankClassType"),
            "rankingArenaPoint": holder.get("rankingArenaPoint"),
            "currentRankingTotalBattleCount": holder.get("currentRankingTotalBattleCount"),
            "currentRankMatchTotalBattleCount": holder.get("currentRankMatchTotalBattleCount"),
            "createdAt": holder.get("createdAt"),
            "rows": rows,
            "rankingPeriods": [{"eventId": as_int(key),
                                "point": (row or {}).get("point"),
                                "completed": (row or {}).get("completed"),
                                "days": len((row or {}).get("days") or {}),
                                "receipts": len((row or {}).get("receipts") or [])}
                               for key, row in sorted(periods.items(), key=lambda kv: str(kv[0]))],
            "historyCount": len(self.profile.get("arenaHistory") or []),
            "hasMatch": bool(self.profile.get("arenaMatch")),
            "lastOpponent": self.profile.get("arenaLastOpponent"),
        }

    def _arena_detail(self):
        return self.arena_view()

    def _op_arena_set(self, profile, op, _force, extra):
        """竞技场：写 userArenaBattle 与 gameUser 两处，两个积分字段保持同步。

        段位（currentFreeRankClassType）由积分推算，不接受直接写。
        """
        user = profile["state"].get("gameUser")
        holder = profile["state"].get("userArenaBattle")
        if not isinstance(holder, dict):
            holder = profile["state"]["userArenaBattle"] = {
                "userId": (user or {}).get("userId"),
                "freeRankArenaPoint": 0, "currentFreeRankClassType": "FREE_RANK_1",
                "rankingArenaPoint": 0, "currentRankingTotalBattleCount": 0,
                "currentRankMatchTotalBattleCount": 0, "createdAt": self.stamp()}
            extra.add("state.userArenaBattle")
        allowed = {"op", "scope"} | set(self.ARENA_STATE_FIELDS) | set(self.ARENA_USER_FIELDS)
        unknown = set(op) - allowed
        if unknown:
            raise ValidationError("竞技场不支持修改: %s" % ", ".join(sorted(unknown)),
                                  code="invalid_argument")
        if "currentFreeRankClassType" in op:
            raise ValidationError("段位由积分推算，不能直接改", code="invalid_argument")

        scope = (op.get("scope") or "both").lower()
        touched = []
        for field in self.ARENA_STATE_FIELDS:
            if field not in op:
                continue
            value = _int(op.get(field), field, 0, 2 ** 31 - 1)
            holder[field] = value
            extra.add("state.userArenaBattle.%s" % field)
            # 服务端两处都读，两个积分字段必须同步（arena.js 直接赋值两份）
            if scope in ("both", "state") and isinstance(user, dict) and field in self.ARENA_USER_FIELDS:
                user[field] = value
                extra.add("state.gameUser.%s" % field)
            touched.append(field)
        for field in self.ARENA_USER_FIELDS:
            if field not in op or field in ("freeRankArenaPoint", "rankingArenaPoint"):
                continue
            if not isinstance(user, dict):
                raise ValidationError("存档缺少 gameUser", code="path_missing")
            user[field] = _int(op.get(field), field, 0, 2 ** 31 - 1)
            extra.add("state.gameUser.%s" % field)
            touched.append(field)
        if not touched:
            raise ValidationError("没有要修改的竞技场字段", code="empty_ops")
        return {"changed": touched}

    def _op_event_adventureSet(self, profile, op, _force, extra):
        """登录剧情：标记某一话为已看 / 未看。

        游戏侧（offline/src/login-stories.js:73 register）只做一件事：
        userQuestAdventureList 里有这一行就算看过，没行就是没看过。
        行形状 {userId, adventureId, createdAt, skipped}：
          skipped=false 正常看过，true 是玩家点了跳过。
        「未看」= 删行，不是把 skipped 翻成 true——翻 true 仍然算看过。
        """
        key = op.get("key")
        entry = self._event_entry(key)
        if entry is None:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        adventure_id = str(op.get("adventureId") or "").strip()
        if not adventure_id:
            raise ValidationError("缺少 adventureId", code="invalid_argument")
        known = {str(x) for x in entry.get("adventures") or []}
        if known and adventure_id not in known:
            raise ValidationError("%s 里没有剧情 %s" % (key, adventure_id),
                                  code="invalid_value")
        seen = bool(op.get("seen"))
        state = profile["state"]
        uid = (state.get("gameUser") or {}).get("userId")
        rows = state.setdefault("userQuestAdventureList", [])
        matches = [r for r in rows if str(r.get("adventureId")) == adventure_id]
        if len(matches) > 1:
            raise ValidationError("剧情 %s 有重复记录" % adventure_id,
                                  code="duplicate_row")
        if seen:
            if matches:
                row = matches[0]
                if row.get("skipped") is True:
                    row["skipped"] = False
                    extra.add("state.userQuestAdventureList")
                    return {"adventureId": adventure_id, "seen": True, "changed": True}
                return {"adventureId": adventure_id, "seen": True, "changed": False}
            rows.append({"userId": uid, "adventureId": adventure_id,
                         "createdAt": self.stamp(), "skipped": False})
            extra.add("state.userQuestAdventureList")
            return {"adventureId": adventure_id, "seen": True, "changed": True}
        if not matches:
            return {"adventureId": adventure_id, "seen": False, "changed": False}
        rows.remove(matches[0])
        extra.add("state.userQuestAdventureList")
        return {"adventureId": adventure_id, "seen": False, "changed": True}

    # ------------------------------------------------------------ 心魔战（GROUPBATTLE）

    # 引擎按阈值取档，编辑器也只允许写会由阈值重新推算的字段，
    # 所以界面显示值与游戏内一定一致。
    HEART_GRADE_FIELDS = ("totalGp", "totalDamage", "lastDamage", "maxDamage")
    HEART_COUNT_FIELDS = ("remainBattleCount", "takeOverMp", "takeOverChargeCount",
                          "totalBattleCount", "maxUseMagiaCount", "maxUseDoppelCount")

    def heart_state(self):
        """当前存档里的心魔战状态，按游戏内口径整理。

        引擎在 profile.groupBattle（当前期）与 groupBattleStates[期号]
        各存一份同样的 membership；两处都要读，否则切换期后看到的还是上一期。
        """
        profile = self.profile
        catalog = self.event_catalog()
        by_event = {}
        for entry in catalog.get("events") or []:
            if entry.get("family") != "group-battle" or not entry.get("battle"):
                continue
            by_event[int(entry["eventId"])] = entry

        def member_of(event_id):
            holder = profile.get("groupBattle")
            if holder and int(holder.get("eventId") or 0) == event_id:
                return holder, "groupBattle"
            states = profile.get("groupBattleStates") or {}
            holder = states.get(str(event_id))
            if holder:
                return holder, "groupBattleStates.%d" % event_id
            return None, None

        rows = []
        for event_id in sorted(by_event):
            entry = by_event[event_id]
            holder, path = member_of(event_id)
            member = (holder or {}).get("member") or {}
            battle = entry.get("battle") or {}
            # 段位与勋章由阈值反推，和引擎 threshold() 同一套算法
            grade = self._heart_grade(battle.get("gradeLadder") or [],
                                      member.get("totalGp"))
            emblem = self._heart_emblem(battle.get("emblemLadder") or [],
                                        member.get("maxDailyDamage"))
            ladder = battle.get("gradeLadder") or []
            next_gp = None
            for step in ladder:
                if (step.get("gp") or 0) > (member.get("totalGp") or 0):
                    next_gp = step.get("gp")
                    break
            rows.append({
                "eventId": event_id,
                "key": entry.get("key"),
                "name": entry.get("name"),
                "start": entry.get("start"),
                "end": entry.get("end"),
                "battle": battle,
                "joined": holder is not None,
                "path": path,
                "member": member or None,
                "dailyDamage": (holder or {}).get("dailyDamage"),
                "quotaDay": (holder or {}).get("quotaDay"),
                "grade": grade,
                "emblem": emblem,
                "nextGradeGp": next_gp,
                "battles": len(holder and holder.get("history") or []),
                "boss": self._heart_boss(battle, member.get("totalDamage")),
            })
        rows.sort(key=lambda row: (not row["joined"], -int(row["eventId"])))
        return {"rows": rows,
                "joined": [row for row in rows if row["joined"]],
                "quotaDay": self._heart_quota_day()}

    @staticmethod
    def _heart_grade(ladder, gp):
        gp = int(gp or 0)
        best = None
        for step in sorted(ladder, key=lambda x: int(x.get("gp") or 0)):
            if gp >= int(step.get("gp") or 0):
                best = step.get("grade")
        return best

    @staticmethod
    def _heart_emblem(ladder, damage):
        damage = int(damage or 0)
        best = None
        for step in sorted(ladder, key=lambda x: int(x.get("damage") or 0)):
            if damage >= int(step.get("damage") or 0):
                best = step.get("emblem")
        return best

    @staticmethod
    def _heart_boss(battle, total_damage):
        """Boss 当前形态：引擎 bossForDamage() 的同一套算法。

        每击破一次换下一形态，HP 每级递增 bossHpIncrement；
        累计伤害先填满低等级的池子，余下的落在当前这级。
        """
        base = int(battle.get("bossHp") or 0)
        step = int(battle.get("bossHpIncrement") or 0)
        damage = int(total_damage or 0)
        if base <= 0:
            return None

        def spent(count):
            return count * base + step * count * (count - 1) // 2

        low, high = 0, damage // base + 1
        while low + 1 < high:
            mid = (low + high) // 2
            if spent(mid) <= damage:
                low = mid
            else:
                high = mid
        level = int(battle.get("bossLevel") or 1) + low
        max_hp = base + step * low
        return {
            "bossId": battle.get("bossId"),
            "name": battle.get("bossName"),
            "attribute": battle.get("bossAttribute"),
            "level": level,
            "maxHp": max_hp,
            "currentHp": max_hp - (damage - spent(low)),
            "defeated": low,
        }

    def _heart_quota_day(self):
        """引擎的每日配额日：按 dayTerminationTime 的时分切日。"""
        for entry in self.event_catalog().get("events") or []:
            if entry.get("family") != "group-battle" or not entry.get("battle"):
                continue
            raw = (entry["battle"].get("resetTime") or 1600)
            hour, minute = divmod(int(raw), 100)
            now = time.time() * 1000
            return int((now - (hour * 60 + minute) * 60000) // 86400000)
        return None

    # 引擎不允许外部指定段位 / 勋章 / 复活时间 / 事务凭证：
    #   grade      由 group-battle.js:303 threshold(gradeRewardList, totalGp) 反推
    #   maxEmblem  由 group-battle.js:303 threshold(emblemRewardList, maxDailyDamage) 反推
    #   quotaDay   由 group-battle.js:34 quotaDay() 按 dayTerminationTime 算
    #   receipts / history 是幂等重放凭证
    # 所以这里只放行玩家可见的进度量，其余在写入时按引擎公式同步或直接拒绝。
    HEART_SET_FIELDS = ("totalGp", "totalDamage", "lastDamage", "maxDamage",
                        "maxDailyDamage", "remainBattleCount", "takeOverMp",
                        "takeOverChargeCount", "totalBattleCount",
                        "maxUseMagiaCount", "maxUseDoppelCount")

    def _op_heart_set(self, profile, op, _force, extra):
        """心魔战：改玩家可见的进度量，段位与勋章按引擎公式跟着重算。"""
        allowed = {"op", "eventId", "scope"} | set(self.HEART_SET_FIELDS)
        unknown = set(op) - allowed
        if unknown:
            raise ValidationError("心魔战不支持修改: %s" % ", ".join(sorted(unknown)),
                                  code="invalid_argument")
        try:
            event_id = int(op.get("eventId"))
        except (TypeError, ValueError):
            raise ValidationError("缺少活动号", code="invalid_argument")
        catalog = self.event_catalog()
        entry = None
        for row in catalog.get("events") or []:
            if row.get("family") == "group-battle" and int(row.get("eventId") or 0) == event_id:
                entry = row
                break
        if entry is None or not entry.get("battle"):
            raise ValidationError("没有心魔战 %d" % event_id, code="path_missing")
        battle = entry["battle"]

        holder = profile.get("groupBattle")
        if holder and int(holder.get("eventId") or 0) == event_id:
            path = "groupBattle"
        else:
            holder = (profile.get("groupBattleStates") or {}).get(str(event_id))
            path = "groupBattleStates.%d" % event_id
        member = (holder or {}).get("member") if holder else None
        if not isinstance(member, dict):
            raise ValidationError(
                "这份存档还没参加心魔战 %d —— 组记录由游戏在进入活动时建立，"
                "编辑器不伪造 membership" % event_id,
                code="path_missing")

        touched = []
        for field in self.HEART_SET_FIELDS:
            if field not in op:
                continue
            value = _int(op.get(field), field, 0, 2 ** 31 - 1)
            member[field] = value
            extra.add("%s.member.%s" % (path, field))
            touched.append(field)

        # 段位与勋章是 localStorage 里的存量字段，引擎写结果时会重算；
        # 这里同步算一次，避免存档里存着与 GP 不符的旧段位。
        if "totalGp" in op:
            grade = self._heart_grade(battle.get("gradeLadder") or [],
                                      member.get("totalGp"))
            if grade:
                member["grade"] = grade
                extra.add("%s.member.grade" % path)
        if "maxDailyDamage" in op:
            emblem = self._heart_emblem(battle.get("emblemLadder") or [],
                                        member.get("maxDailyDamage"))
            if emblem:
                member["maxEmblem"] = emblem
                extra.add("%s.member.maxEmblem" % path)
            # 当日累计伤害与最高单日伤害同源，两处必须一致，
            # 否则今日勋章与历史勋章会打架。
            if holder.get("dailyDamage") != member.get("maxDailyDamage"):
                holder["dailyDamage"] = member.get("maxDailyDamage")
                extra.add("%s.dailyDamage" % path)
                if path == "groupBattle":
                    extra.add("groupBattle.dailyDamage")
        if not touched:
            raise ValidationError("没有要修改的心魔战字段", code="empty_ops")
        return {"changed": touched}

    def _op_event_clear(self, profile, op, _force, extra):
        """把一个活动的剧情 / 战斗标记通关。

        scope: all（默认，小节+战斗）/ sections（只清剧情）/ quests（只清战斗）
        group: 可选，只处理该分组（分组标签来自游戏数据，如「挑战」「HARD」）
        """
        key = op.get("key")
        scope = (op.get("scope") or "all").lower()
        if scope not in ("all", "sections", "quests"):
            raise ValidationError("scope 只能是 all / sections / quests", code="invalid_value")
        entry = self._event_entry(key)
        if entry is None:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        label = op.get("group")

        # rewardDone 在客户端就是「首通奖励已领」（offline/src/*.js 里所有建行都是
        # rewardDone:false，领取后才置 true）。一键通关应该把它一并置上，否则进游戏
        # 会看到已通关但首通奖励仍可领。
        want_reward = op.get("rewardDone")
        if want_reward is None:
            want_reward = True
        want_missions = op.get("missions") is not False

        stamp = self.stamp()
        touched = 0
        reward_touched = 0
        mission_touched = 0
        if scope in ("all", "sections"):
            for item in entry.get("sections") or []:
                if label and item.get("group") != label:
                    continue
                row = self._event_ensure_section(profile, item.get("id"), extra)
                if not row.get("cleared"):
                    row["cleared"] = True
                    row["clearedAt"] = stamp
                    row["canPlay"] = True
                    extra.add("state.userSectionList")
                    touched += 1
        if scope in ("all", "quests"):
            for item in entry.get("quests") or []:
                if label and item.get("group") != label:
                    continue
                meta = self._event_mission_catalog().get("quests", {}).get(str(item.get("id"))) or {}
                row = self._event_ensure_battle(profile, item.get("id"), extra)
                dirty = False
                if not row.get("cleared"):
                    row["cleared"] = True
                    row["clearCount"] = max(1, int(row.get("clearCount") or 0))
                    # 只在行里本来就有时间戳字段时才写，罕见存档没有这些键
                    if "firstClearedAt" in row and not row.get("firstClearedAt"):
                        row["firstClearedAt"] = stamp
                    if "lastClearedAt" in row:
                        row["lastClearedAt"] = stamp
                    dirty = True
                    touched += 1
                if want_reward and row.get("rewardDone") is not True:
                    row["rewardDone"] = True
                    dirty = True
                    reward_touched += 1
                if want_missions:
                    masters = meta.get("missions") or []
                    for index in (1, 2, 3):
                        field = "missionStatus%d" % index
                        master = masters[index - 1] if len(masters) >= index else None
                        code = (master or {}).get("code")
                        # 没有这条条件的关卡，状态必须是 NONE，不能算达成
                        value = "NONE" if code in (None, "", "NONE") else "CLEARED"
                        if row.get(field) != value:
                            row[field] = value
                            dirty = True
                            mission_touched += 1
                if dirty:
                    extra.add("state.userQuestBattleList")

        challenge_touched = 0
        if op.get("challenges") is not False:
            challenge_touched = self._event_complete_challenges(
                profile, entry, label, extra, stamp,
                claim=op.get("claimChallenges", True))
        return {"key": key, "scope": scope, "group": label, "changed": touched,
                "rewardDone": reward_touched, "missions": mission_touched,
                "challengeRows": challenge_touched}

    def _event_complete_challenges(self, profile, entry, label, extra, stamp,
                                   claim=True, reset=False):
        """活动任务（挑战表）：达成 / 领取 / 回退。

        clearedCount 到位后写 clearedAt；claim 时写 receivedAt（= 已领取）。
        按存档实际落表定位，没有行时才按同类行推断表。
        """
        challenges = entry.get("challenges") or []
        if not challenges:
            return 0
        touched = 0
        for item in challenges:
            if label and item.get("group") != label:
                continue
            challenge_id = int(item.get("id"))
            owner = self._challenge_owner(challenge_id, profile)
            if owner and reset and self._challenge_owner(challenge_id, self._tx_snapshot()) is None:
                # 这一行是本次事务补出来的（原始存档没有），重置时整行删掉
                table = owner[0]
                profile["state"][table] = [
                    r for r in profile["state"].get(table) or []
                    if int(r.get("challengeId") or 0) != challenge_id]
                extra.add("state.%s" % table)
                touched += 1
                continue
            if owner:
                table, row = owner
            elif reset:
                continue
            else:
                table = "userLimitedChallengeList"
                rows = profile["state"].setdefault(table, [])
                row = {"userId": profile["state"]["gameUser"]["userId"],
                       "challengeId": challenge_id, "clearedCount": 0, "count": 0,
                       "update": False}
                rows.append(row)
                extra.add("state.%s" % table)
            dirty = False
            if reset:
                if int(row.get("clearedCount") or 0) != 0:
                    row["clearedCount"] = 0
                    dirty = True
                # 这两个键只在「达成 / 领取」时才该有值。重置就是清掉，
                # 不还原成打开存档时的值——否则打开一份已通关的存档再重置，
                # 任务会停在「已达成」。
                for field in ("clearedAt", "receivedAt"):
                    if field in row:
                        row.pop(field, None)
                        dirty = True
            else:
                # 目标次数取挑战定义（行里的 count 是别的语义，多数任务恒为 0）
                target = int(item.get("target") or 0) or 1
                if int(row.get("clearedCount") or 0) < target:
                    row["clearedCount"] = target
                    dirty = True
                # 服务端：clearedCount >= 目标 时写 clearedAt
                if row.get("clearedAt") != stamp:
                    row["clearedAt"] = stamp
                    dirty = True
                # 领取奖励写 receivedAt
                if claim and row.get("receivedAt") != stamp:
                    row["receivedAt"] = stamp
                    dirty = True
            if dirty:
                extra.add("state.%s" % table)
                touched += 1
        return touched

    def _op_event_reset(self, profile, op, _force, extra):
        """把一个活动的剧情 / 战斗标记未通关（不删行，只翻状态）。"""
        key = op.get("key")
        scope = (op.get("scope") or "all").lower()
        if scope not in ("all", "sections", "quests"):
            raise ValidationError("scope 只能是 all / sections / quests", code="invalid_value")
        entry = self._event_entry(key)
        if entry is None:
            raise ValidationError("没有活动 %s" % key, code="path_missing")
        label = op.get("group")

        sections, quests, _adv = self._event_state_index(profile)
        touched = 0
        section_cleared = set()
        if scope in ("all", "sections"):
            for item in entry.get("sections") or []:
                if label and item.get("group") != label:
                    continue
                sid = int(item.get("id"))
                row = sections.get(sid)
                if row is None:
                    continue
                if self._section_owner(sid) is None:
                    # 这一节是本次事务补出来的（原本存档里没有），重置时删掉
                    profile["state"]["userSectionList"] = [
                        r for r in profile["state"].get("userSectionList") or []
                        if int(r.get("sectionId") or 0) != sid]
                    extra.add("state.userSectionList")
                    touched += 1
                    continue
                # 重置就是清空，不是「退回打开存档时的样子」：
                # 进度类字段一律写成未通关，时间戳键删掉。
                # canPlay 是解锁状态而不是进度，重置不动它——否则会把
                # 本来能打的活动变成打不了。
                dirty = False
                if row.get("cleared") is not False:
                    row["cleared"] = False
                    dirty = True
                if "clearedAt" in row:
                    row.pop("clearedAt", None)
                    dirty = True
                if dirty:
                    touched += 1
                    section_cleared.add(int(item.get("id")))
        if scope in ("all", "quests"):
            for item in entry.get("quests") or []:
                if label and item.get("group") != label:
                    continue
                qid = int(item.get("id"))
                row = quests.get(qid)
                if row is None:
                    continue
                if self._battle_owner(qid) is None:
                    profile["state"]["userQuestBattleList"] = [
                        r for r in profile["state"].get("userQuestBattleList") or []
                        if int(r.get("questBattleId") or 0) != qid]
                    extra.add("state.userQuestBattleList")
                    touched += 1
                    continue
                dirty = False
                # 重置为「没打过」：通关、次数、奖励、伤害、首通时间全部清空。
                # 三个任务条件回到 NON_CLEAR（该条件不存在时才是 NONE，
                # 那是关卡的固有属性，不由重置决定）。
                if row.get("cleared") is not False:
                    row["cleared"] = False
                    dirty = True
                for field, value in (("clearCount", 0), ("rewardDone", False),
                                     ("maxDamage", 0)):
                    if row.get(field) != value:
                        row[field] = value
                        dirty = True
                for field in ("firstClearedAt", "lastClearedAt"):
                    if field in row:
                        row.pop(field, None)
                        dirty = True
                for index in (1, 2, 3):
                    key_name = "missionStatus%d" % index
                    if row.get(key_name) == "NONE":
                        continue        # 关卡本身没有这条条件
                    if row.get(key_name) != "NON_CLEAR":
                        row[key_name] = "NON_CLEAR"
                        dirty = True
                if dirty:
                    touched += 1
        challenge_touched = 0
        if op.get("challenges") is not False:
            challenge_touched = self._event_complete_challenges(
                profile, entry, label, extra, None, claim=False, reset=True)
            # 达成时补出来的时间戳键还原为「不存在」，否则 diff 里会留下痕迹
            for item in entry.get("challenges") or []:
                if label and item.get("group") != label:
                    continue
                owner = self._challenge_owner(int(item.get("id")), self._tx_snapshot())
                if not owner:
                    continue
                _table, row = owner
                for field in ("clearedAt", "receivedAt"):
                    if field in row and row.get(field) is None:
                        row.pop(field, None)
        # 清完状态再把「本次才出现、原档没有」的时间戳键彻底删掉，保证重置能逐字节还原
        for section_id in section_cleared:
            row = sections.get(section_id)
            if row is not None and row.get("clearedAt") is None and "clearedAt" in row:
                row.pop("clearedAt", None)
        if touched:
            extra.add("state.userSectionList")
            extra.add("state.userQuestBattleList")
        return {"key": key, "scope": scope, "group": label, "changed": touched,
                "challengeRows": challenge_touched}

    def _removal_cost(self, profile, target):
        """只扣目标角色的当前卡与精神强化，不能用全员白板覆盖总战力。"""
        charas = self.board("chara", profile)
        all_cards = self.board("card", profile).cards()
        cards = {card["id"]: card for card in all_cards}
        owner = profile["state"]["gameUser"]["userId"]
        if len(cards) != len(all_cards) or target.get("userId", owner) != owner:
            raise ValidationError("目标卡归属不明确", code="chara_ambiguous")
        others = {row["userCardId"] for row in charas.all_rows() if row is not target}
        for card in cards.values():
            master = self.masters.card(card.get("cardId")) or {}
            in_family = str(master.get("charaNo")) == str(target["charaId"])
            if card["id"] == target["userCardId"] and not in_family:
                raise ValidationError("目标角色与卡片不符", code="card_owner_mismatch")
            if in_family and (card.get("userId", owner) != owner or card["id"] in others):
                raise ValidationError("目标星级卡归属不明确", code="chara_ambiguous")
        # 只遍历一次全员精神树，避免为每个角色重复扫描大档。
        spirit = {}
        for node in charas.all_cells("spirit"):
            key = str(node.get("charaEnhancementCellId"))
            cell = self.spirit_catalog()["cells"].get(key) or {}
            cid = str(node["charaId"])
            spirit[cid] = spirit.get(cid, 0) + self._spirit_cell_force(cell)
        known = cost = 0
        for row in charas.all_rows():
            card = cards.get(row["userCardId"])
            if not card:
                raise ValidationError("找不到当前卡片", code="path_missing")
            value = self._card_contribution(card) + spirit.get(str(row["charaId"]), 0)
            known += value
            if row is target:
                cost = value
        total = self.board("forces", profile).total()
        # 旧版添加角色会漏加白板，后续贴素材的增量却已入账。
        # 只在缺额恰好等于目标白板时免扣这一部分。
        base = self._card_force_sum(cards[target["userCardId"]])
        if known - total == base:
            cost -= base
        elif total < known:
            raise ValidationError("已有战力缺额与目标卡不符", code="chara_force_unverified")
        return cost

    def _op_chara_delete(self, profile, op, _force, extra):
        """删除一名魔法少女。

        本 op 只做三件事：定位、守卫、把活交给板块。
        角色板块负责它自己的附属（卡、精神树、属性格、衣装、化身），
        队伍引用与战力由它在内部调用对应板块——这里不出现任何队伍表字段名。
        """
        chara_row = None
        if op.get("charaId") is not None:
            chara_row = self.board("chara", profile).row(op.get("charaId"))
        elif op.get("userCardId") is not None:
            for row in self.board("chara", profile).all_rows():
                if str(row.get("userCardId")) == str(op.get("userCardId")):
                    chara_row = row
                    break
        if chara_row is None:
            raise ValidationError("找不到该魔法少女", code="path_missing")
        chara_id = chara_row.get("charaId")
        if int(chara_id) in self.PROTECTED_CHARA_IDS:
            raise ValidationError("环彩羽是剧情起点角色，不允许删除", code="chara_protected")

        # 剧情要先清：角色板块删完角色行之后，就再也查不到它的剧情归属了。
        # 角色剧情 + 全部衣装剧情一起删——衣装跟着角色消失，衣装剧情也必须一起退。
        board = self.progress(profile)
        stories_removed = board.drop_chara_stories(int(chara_id))
        if stories_removed:
            extra.add("state.userSectionList")
            extra.add("state.userQuestBattleList")

        result = self.board("chara", profile).remove(
            chara_id, protected=self.PROTECTED_CHARA_IDS,
            force_cost=self._removal_cost(profile, chara_row))
        for table in result.get("removed") or []:
            extra.add("state.%s" % table)
        if result.get("peers", {}).get("deck"):
            extra.add("state.userDeckList")
        if "forces" in (result.get("peers") or {}):
            extra.add("state.userTotalForces")
        return {"charaId": chara_id, "removed": result.get("removed"),
                "stories": stories_removed, "peers": result.get("peers")}
    def _card_force_sum_by_uid(uid, cards):
        for row in cards or []:
            if str(row.get("id")) == str(uid):
                return Editor._card_force_sum(row)
        return 0

    def _op_piece_delete(self, profile, op, _force, extra):
        rows = profile["state"].get("userPieceList") or []
        target = self._find_piece(profile, op)
        rows.remove(target)
        extra.add("state.userPieceList")

    # ---- 队伍编成

    def _deck_target(self, profile, op):
        deck_type = op.get("deckType")
        for deck in profile["state"].get("userDeckList") or []:
            if str(deck.get("deckType")) == str(deck_type):
                return deck
        raise ValidationError("找不到队伍: %r" % (deck_type,), code="path_missing")

    def _op_formation_add(self, profile, op, _force, extra):
        formation_id = _int(op.get("formationSheetId"), "formationSheetId", 1)
        if not self.formation_meta(formation_id):
            raise ValidationError("没有阵型 %s" % formation_id, code="path_missing")
        if not self.board("deck", profile).add_formation(formation_id, self.stamp()):
            raise ValidationError("这个阵型已经获取了", code="already_present")
        extra.add("state.userFormationSheetList")

    def _op_formation_remove(self, profile, op, _force, extra):
        formation_id = _int(op.get("formationSheetId"), "formationSheetId", 1)
        for deck in profile["state"].get("userDeckList") or []:
            if str(deck.get("formationSheetId")) == str(formation_id):
                raise ValidationError("阵型 %s 正被「%s」使用，先换掉再取消获取"
                                      % (formation_id, deck.get("name") or deck.get("deckType")),
                                      code="formation_in_use")
        rows = profile["state"].get("userFormationSheetList") or []
        target = None
        for row in rows:
            if str(row.get("formationSheetId")) == str(formation_id):
                target = row
                break
        if target is None:
            raise ValidationError("这个阵型还没获取", code="path_missing")
        rows.remove(target)
        extra.add("state.userFormationSheetList")

    def _op_deck_formation(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        formation_id = _int(op.get("formationSheetId"), "formationSheetId", 1)
        meta = self.formation_meta(formation_id)
        if not meta:
            raise ValidationError("没有阵型 %s" % formation_id, code="path_missing")
        if not self.formation_owned(profile, formation_id):
            raise ValidationError("阵型 %s 还没获取，先获取再用" % formation_id, code="formation_not_owned")
        slots = sorted(meta.get("slots") or [])
        if len(slots) < 5:
            raise ValidationError("阵型 %s 的格子不足 5 个" % formation_id, code="formation_slots_invalid")
        deck["formationSheetId"] = formation_id
        for index in range(1, 5):
            deck["questPositionId%d" % index] = slots[index - 1]
        deck["questPositionHelper"] = slots[4]
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    def _op_deck_helper(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        position = _int(op.get("position"), "position", 1, 9)
        formation_id = deck.get("formationSheetId")
        meta = self.formation_meta(formation_id)
        slots = sorted(meta.get("slots") or [])
        if slots and position not in slots:
            raise ValidationError("阵型 %s 没有第 %s 个格子" % (formation_id, position),
                                  code="deck_position_invalid")
        used = {deck.get("questPositionId%d" % index) for index in range(1, 5)}
        if position in used:
            raise ValidationError("第 %s 个格子已经有上阵角色了" % position, code="deck_position_taken")
        deck["questPositionHelper"] = position
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    @staticmethod
    def _sync_quest_deck_leader(profile, deck, extra):
        # A quest leader must belong to the active team, not the separate support position.
        if not isinstance(deck.get("deckType"), int) or deck["deckType"] >= 20:
            return
        members = [deck["userCardId%d" % i] for i in range(1, 11)
                   if deck.get("userCardId%d" % i)
                   and deck.get("questPositionId%d" % i) in range(1, 10)]
        if deck.get("questEpisodeUserCardId") not in members:
            row = profile["state"]["userDeckList"].index(deck)
            extra.add("state.userDeckList[%d].questEpisodeUserCardId" % row)
            if members:
                deck["questEpisodeUserCardId"] = members[0]
            else:
                deck.pop("questEpisodeUserCardId", None)

    def _op_deck_member(self, profile, op, _force, extra):
        """队伍第 1..4 位可编辑；支援位由好友填充，不在这里。"""
        deck = self._deck_target(profile, op)
        deck_type = deck.get("deckType")
        if not isinstance(deck_type, int) or deck_type >= 20:
            raise ValidationError("这个编成不是玩家队伍，不能编辑", code="deck_not_editable")
        slot = _int(op.get("slot"), "slot", 1, 4)
        user_card_id = op.get("userCardId")
        card = None
        for row in profile["state"].get("userCardList") or []:
            if str(row.get("id")) == str(user_card_id):
                card = row
                break
        if card is None:
            raise ValidationError("找不到卡片: %r" % (user_card_id,), code="path_missing")
        for index in range(1, 5):
            if index != slot and str(deck.get("userCardId%d" % index)) == str(user_card_id):
                raise ValidationError("这张卡已经在队伍里了", code="already_present")
        deck["userCardId%d" % slot] = user_card_id
        for piece_slot in range(1, 6):
            deck.pop("userPieceId%02d%d" % (slot, piece_slot), None)
        position = op.get("position")
        if position is not None:
            position = _int(position, "position", 1, 9)
            formation = self.formation_meta(deck.get("formationSheetId"))
            slots_available = formation.get("slots") or []
            if slots_available and position not in slots_available:
                raise ValidationError("阵型 %s 没有第 %s 个格子"
                                      % (deck.get("formationSheetId"), position),
                                      code="deck_position_invalid")
            for index in range(1, 5):
                if index != slot and deck.get("questPositionId%d" % index) == position:
                    raise ValidationError("第 %s 个格子已经有角色了" % position,
                                          code="deck_position_taken")
            deck["questPositionId%d" % slot] = position
        self._sync_quest_deck_leader(profile, deck, extra)
        extra.add("state.userDeckList[deckType=%s]" % deck_type)

    def _op_deck_removeMember(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        slot = _int(op.get("slot"), "slot", 1, 4)
        if not deck.get("userCardId%d" % slot):
            raise ValidationError("这个位置没有角色", code="path_missing")
        deck.pop("userCardId%d" % slot, None)
        for piece_slot in range(1, 6):
            deck.pop("userPieceId%02d%d" % (slot, piece_slot), None)
        self._sync_quest_deck_leader(profile, deck, extra)
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    def _op_deck_swap(self, profile, op, _force, extra):
        """换位：交换两个槽位在九宫格里的位置（a / b 取 1-4 或 "helper"）。"""
        deck = self._deck_target(profile, op)

        def locate(slot):
            if str(slot).lower() == "helper":
                return "questPositionHelper", None
            index = _int(slot, "slot", 1, 4)
            return "questPositionId%d" % index, index

        key_a, member_a = locate(op.get("a"))
        key_b, member_b = locate(op.get("b"))
        if key_a == key_b:
            raise ValidationError("同一个位置不用换", code="invalid_value")
        # 位置互换：只要两边至少一边有角色就允许，另一边是空位时相当于「把角色挪进空位」
        filled = [member for member in (member_a, member_b)
                  if member is not None and deck.get("userCardId%d" % member)]
        if not filled:
            raise ValidationError("这两位都没有角色", code="deck_member_missing")
        if member_a is not None and member_a not in filled and deck.get(key_a) is None:
            raise ValidationError("第 %s 位还没有角色" % member_a, code="deck_member_missing")
        value_b = deck.get(key_b)
        if member_b is not None and member_b not in filled and value_b is None:
            raise ValidationError("第 %s 位还没有角色" % member_b, code="deck_member_missing")
        value_a = deck.get(key_a)
        deck[key_a], deck[key_b] = value_b, value_a
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    def piece_capacity(self, profile, user_card_id):
        """记忆结晶槽位：初始 1，每次魔力解放（card.revision）+1，最多 4。

        魔力解放消耗命运宝石（userCharaList.lbItemNum），提升的是 card.revision；
        lbItemNum 只是宝石持有数，不是已解放次数。
        """
        card = None
        for row in profile["state"].get("userCardList") or []:
            if str(row.get("id")) == str(user_card_id):
                card = row
                break
        released = int((card or {}).get("revision") or 0)
        return max(1, min(4, 1 + released))

    def _op_deck_piece(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        member = _int(op.get("member"), "member", 1, 4)
        slot = _int(op.get("slot"), "slot", 1, 5)
        instance = op.get("pieceInstanceId") or op.get("id")
        piece = None
        for row in profile["state"].get("userPieceList") or []:
            if str(row.get("id")) == str(instance):
                piece = row
                break
        if piece is None:
            raise ValidationError("找不到记忆结晶: %r" % (instance,), code="path_missing")
        if not deck.get("userCardId%d" % member):
            raise ValidationError("这个位置还没有角色", code="deck_member_missing")
        capacity = self.piece_capacity(profile, deck.get("userCardId%d" % member))
        if slot > capacity:
            raise ValidationError("这个角色最多装备 %d 枚结晶（魔力解放 %d 次），槽 %d 不可用"
                                  % (capacity, capacity - 1, slot), code="piece_slot_locked")
        for other in profile["state"].get("userDeckList") or []:
            for (other_member, other_slot), value in self.deck_piece_slots(other).items():
                if str(value) == str(instance) and not (
                        other is deck and other_member == member and other_slot == slot):
                    raise ValidationError("这枚结晶已经编成在别的队伍或位置",
                                          code="piece_already_equipped")
        deck["userPieceId%02d%d" % (member, slot)] = instance
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    def _op_deck_removePiece(self, profile, op, _force, extra):
        deck = self._deck_target(profile, op)
        member = _int(op.get("member"), "member", 1, 4)
        slot = _int(op.get("slot"), "slot", 1, 5)
        key = "userPieceId%02d%d" % (member, slot)
        if key not in deck:
            raise ValidationError("这个槽位没有结晶", code="path_missing")
        deck.pop(key, None)
        extra.add("state.userDeckList[deckType=%s]" % deck.get("deckType"))

    # ---- 任务 / 章节 / 小节

    def _op_quest_set(self, profile, op, _force, extra):
        quest_id = op.get("questBattleId")
        target = self._quest_row_or_create(profile, quest_id, op, extra)
        base = "state.userQuestBattleList[questBattleId=%s]" % quest_id
        if "cleared" in op:
            cleared = _bool(op["cleared"], "cleared")
            target["cleared"] = cleared
            extra.add(base + ".cleared")
            # 通关即三星：这一仗打完了，mission 是它的结算产物。
            # 条件码为空的（数据里没有这一条）保持 NONE，其余随通关一起置达成。
            for index, code in enumerate(self.chapter_graph.mission_codes(quest_id),
                                         start=1):
                key = "missionStatus%d" % index
                if not code:
                    if target.get(key) != MISSION_NONE:
                        target[key] = MISSION_NONE
                        extra.add("%s.%s" % (base, key))
                    continue
                wanted = MISSION_CLEARED if cleared else MISSION_NOT_CLEAR
                if target.get(key) != wanted:
                    target[key] = wanted
                    extra.add("%s.%s" % (base, key))
            if "clearCount" in target:
                wanted_count = max(1, int(target.get("clearCount") or 0)) if cleared else 0
                if int(target.get("clearCount") or 0) != wanted_count:
                    target["clearCount"] = wanted_count
                    extra.add(base + ".clearCount")
            # 归一化管道：战斗锚点 + 链扩展 + 推导 + 清理，全在 board.apply 里。
            # 这里只负责把 mission 条件码一并写好（三星）。
            board = self.progress(profile)
            board.apply('quest', quest_id, cleared)
            extra.add("state.userSectionList")
            extra.add("state.userQuestBattleList")
            extra.add("state.userChapterList")
        if "clearCount" in op:
            target["clearCount"] = _int(op["clearCount"], "clearCount", 0, 2 ** 53 - 1)
            extra.add(base + ".clearCount")
        if "rewardDone" in op:
            target["rewardDone"] = _bool(op["rewardDone"], "rewardDone")
            extra.add(base + ".rewardDone")
        if "missions" in op:
            for index in range(1, 4):
                if isinstance(op["missions"], dict):
                    raw = op["missions"].get(str(index))
                elif isinstance(op["missions"], (list, tuple)):
                    raw = op["missions"][index - 1]
                else:
                    raw = op["missions"]
                status = _mission_status(raw, "missionStatus%d" % index)
                target["missionStatus%d" % index] = status
                extra.add(base + ".missionStatus%d" % index)

    # ---------------------------------------------------------- 缺行补建
    #
    # 剧情页会把数据包里的全部战斗都列出来（含 present=False）。玩家点「通关」
    # 的意图是「这一关我打过了」，所以缺行时按数据包补齐，而不是报 path_missing。

    def _fill_forward(self, profile, extra, section_id=None, quest_id=None):
        """向前补依赖链。调用时机是「本次事务往通关方向走」。

        归一化之后这一步由 ProgressBoard.chain_to_prerequisites 负责：
        给出锚点小节就把它的整条前置链补通。没给锚点时什么也不做——
        收尾的 sync 会跑完整管道。
        """
        if section_id is None:
            return 0
        board = self.progress(profile)
        filled = board.chain_to_prerequisites(int(section_id), quest_id)
        if filled:
            extra.add("state.userQuestBattleList")
            extra.add("state.userSectionList")
        return filled

    def _quest_row_or_create(self, profile, quest_id, op, extra):
        """取战斗行；存档里还没有就按数据包补齐再返回。"""
        for row in profile["state"].get("userQuestBattleList") or []:
            if str(row.get("questBattleId")) == str(quest_id):
                return row
        graph = self.chapter_graph
        node = graph.dep.quest(quest_id)
        if node is None:
            raise ValidationError("数据包里没有任务 %r" % (quest_id,), code="path_missing")
        board = self.progress(profile)
        stamp = self.stamp()
        row, created = board.store.ensure("userQuestBattleList", "questBattleId",
                                          int(quest_id), board._quest_template())
        if created:
            getattr(self, "_tx_created_quests", set()).add(int(quest_id))
        # 三星条件码以依赖图为准（覆盖全部 10024 条战斗）。
        for index, code in enumerate(graph.mission_codes(quest_id), start=1):
            row["missionStatus%d" % index] = MISSION_NOT_CLEAR if code else MISSION_NONE
        if not row.get("createdAt") and stamp:
            row["createdAt"] = stamp
        extra.add("state.userQuestBattleList[questBattleId=%s]" % quest_id)
        # 战斗行补出来了，它所属的小节也得有行，否则 sync 会把它当空壳删掉
        section_id = node.get("sectionId")
        if section_id is not None:
            self._section_row_or_create(profile, section_id, op, extra)
        return row

    def _section_row_or_create(self, profile, section_id, op, extra):
        """取小节行；存档里还没有就按数据包补齐再返回。"""
        for row in profile["state"].get("userSectionList") or []:
            if str(row.get("sectionId")) == str(section_id):
                return row
        board = self.progress(profile)
        row, created = board.store.ensure("userSectionList", "sectionId",
                                          int(section_id), board._section_template())
        if created:
            getattr(self, "_tx_created_sections", set()).add(int(section_id))
        stamp = self.stamp()
        if not row.get("createdAt") and stamp:
            row["createdAt"] = stamp
        row["canPlay"] = True
        extra.add("state.userSectionList[sectionId=%s]" % section_id)
        return row

    def _op_quest_bulk(self, profile, op, _force, extra):
        """批量改全部战斗。"""
        cleared = _bool(op.get("cleared"), "cleared")
        board = self.progress(profile)
        touched = 0
        for row in list(board.quests()):
            qid = row.get("questBattleId")
            if qid is None:
                continue
            if board.set_quest(int(qid), cleared=cleared):
                touched += 1
        if not touched:
            return {"quests": 0, "already": True}
        extra.add("state.userQuestBattleList")
        return {"quests": touched}
    def _op_section_set(self, profile, op, _force, extra):
        """单个小节的通关状态。

        canPlay 不再接受外部写入：它由「行是否存在」决定（游戏建行即置 true），
        玩家能改的只有 cleared。而 cleared 本身也是推论——由本节战斗是否全通推出，
        所以这里只改战斗。
        """
        section_id = op.get("sectionId")
        if "canPlay" in op:
            raise ValidationError(
                "解锁状态由算法维持，不能单独调节；请改 cleared",
                code="canplay_derived")
        if "cleared" not in op:
            raise ValidationError("需要 cleared", code="invalid_value")
        board = self.progress(profile)
        if board.section(section_id) is None:
            # 存档里没有这一节时按数据包补出来——玩家点的就是「这一节我通了」。
            # 数据包里也没有才拒绝。
            if self.chapter_graph.dep.section(section_id) is None:
                raise ValidationError("数据包里没有小节: %r" % (section_id,),
                                      code="path_missing")
            self._section_row_or_create(profile, section_id, op, extra)
            board = self.progress(profile)
        cleared = _bool(op["cleared"], "cleared")
        # 走归一化管道：整话通关映射到本话最后一关，整话回退映射到第一关。
        outcome = board.apply('section', int(section_id), cleared)
        extra.add("state.userSectionList[sectionId=%s]" % section_id)
        extra.add("state.userQuestBattleList")
        return {"sectionId": section_id, "cleared": cleared,
                "anchor": outcome.get('anchor'),
                "touched": outcome.get('touched', 0)}

    # ============================================================ 剧情一致性
    #
    # 剧情相关状态有三层，只有最底层的「小节 / 战斗」是事实，上面两层都是推论：
    #
    #   userSectionList / userQuestBattleList   事实（玩家真的打过什么）
    #   userChapterList                         推论：整章通关 ⇔ 该章所有小节通关
    #   下一章入口（canPlay）                    推论：本章全通 ⇒ 下一章第一话可玩
    #
    # 所以编辑器的做法是：任何操作只改事实，然后跑一次 reconcile() 把推论重算出来。
    # 推论永远不能被直接写（chapter.set 会拒绝），也就不可能出现「里面有没通关的、
    # 整章却标着已通」。这一节是整个机制的唯一入口。

    def _op_chapter_set(self, profile, op, _force, extra):
        """章节状态不可直接写。

        cleared 只能由「本章所有小节是否通关」推出；要改就改小节，
        章节状态会跟着重算（见 reconcile）。
        """
        chapter_id = op.get("chapterId")
        if chapter_id is None:
            raise ValidationError("需要 chapterId", code="invalid_argument")
        if "cleared" in op:
            raise ValidationError(
                "章节状态由内部小节推导，请改用小节操作（chapter.clear 会连带通关全部小节）",
                code="chapter_state_derived")

    def _op_challenge_set(self, profile, op, _force, extra):
        table = op.get("table")
        groups = {
            "userDailyChallengeList": "challengeId",
            "userLimitedChallengeList": "challengeId",
            "userTotalChallengeList": "challengeId",
            "userDoppelChallengeList": "challengeId",
        }
        if table not in groups:
            raise ValidationError("未知挑战表: %r" % (table,), code="invalid_value")
        key = groups[table]
        challenge_id = op.get("challengeId")
        target = None
        for row in profile["state"].get(table) or []:
            if str(row.get(key)) == str(challenge_id):
                target = row
                break
        if target is None:
            raise ValidationError("找不到挑战记录: %r" % (challenge_id,), code="path_missing")
        base = "state.%s[%s=%s]" % (table, key, challenge_id)
        # 挑战「是否达成」的真正标志是 clearedAt / receivedAt，不是 clearedCount：
        #   missions.js:47   !row.clearedAt -> 永远判未达成
        #   mission-progress.js:25  (clearedAt||receivedAt) 在就按满次数算
        # 所以两个时间戳必须能单独控制。写 true 用当前系统时间，写 false 删键。
        timestamps = ("clearedAt", "receivedAt")
        if "clearedCount" in op:
            target["clearedCount"] = _int(op["clearedCount"], "clearedCount", 0, 2 ** 53 - 1)
            extra.add(base + ".clearedCount")
        if "count" in op:
            target["count"] = _int(op["count"], "count", 0, 2 ** 53 - 1)
            extra.add(base + ".count")
        touched_stamp = False
        for field in timestamps:
            if field not in op:
                continue
            touched_stamp = True
            if op[field]:
                target[field] = self.stamp()
                extra.add(base + "." + field)
            elif field in target:
                target.pop(field, None)
                extra.add(base + "." + field)
        if "clearedCount" not in op and "count" not in op and not touched_stamp:
            raise ValidationError("clearedCount / count / clearedAt / receivedAt 至少要给一个",
                                  code="invalid_value")
        # 次数写正数时补一个达成时间，语义与游戏一致（达成才有时间戳）。
        if target.get("clearedCount") and "clearedAt" not in target:
            target["clearedAt"] = self.stamp()
            extra.add(base + ".clearedAt")

    def _op_quest_mission(self, profile, op, _force, extra):
        """任务行里的单条 mission 标记切换。缺行时同样补建。"""
        quest_id = op.get("questBattleId")
        target = self._quest_row_or_create(profile, quest_id, op, extra)
        index = _int(op.get("index"), "index", 1, 3)
        status = _mission_status(op.get("status"))
        key = "missionStatus%d" % index
        target[key] = status
        extra.add("state.userQuestBattleList[questBattleId=%s].%s" % (quest_id, key))

    def _op_quest_ensure(self, profile, op, _force, extra):
        """把数据包里已实装、但存档还没收录的任务补成合法行。"""
        catalog = self.quest_catalog().get("quests") or {}
        ids = op.get("questBattleIds") or (
            [op.get("questBattleId")] if op.get("questBattleId") is not None else [])
        if not ids:
            raise ValidationError("需要 questBattleId 或 questBattleIds", code="invalid_value")
        cleared = op.get("cleared")
        board = self.progress(profile)
        existing = {str(row.get("questBattleId")) for row in board.quests()}
        added = 0
        for raw_id in ids:
            qid = str(raw_id)
            if qid in existing:
                continue
            meta = catalog.get(qid) or {}
            missions = self._catalog_missions(meta)
            status = []
            for item in missions:
                if not item["code"]:
                    status.append(MISSION_NONE)
                elif cleared is True:
                    status.append(MISSION_CLEARED)
                elif cleared is False:
                    status.append(MISSION_NOT_CLEAR)
                else:
                    status.append(MISSION_NOT_CLEAR)
            row, _created = board.store.ensure(
                "userQuestBattleList", "questBattleId", int(qid), board._quest_template())
            row["missionStatus1"] = status[0]
            row["missionStatus2"] = status[1]
            row["missionStatus3"] = status[2]
            if cleared is True:
                row["cleared"] = True
                row["clearCount"] = 1
            existing.add(qid)
            added += 1
        if not added:
            raise ValidationError("这些战斗的存档行已经存在", code="already_present")
        extra.add("state.userQuestBattleList")
        return {"added": added}
    def _op_section_ensure(self, profile, op, _force, extra):
        """把数据包里已实装、但存档还没收录的小节补成合法行。"""
        ids = op.get("sectionIds") or (
            [op.get("sectionId")] if op.get("sectionId") is not None else [])
        if not ids:
            raise ValidationError("需要 sectionId 或 sectionIds", code="invalid_value")
        can_play = op.get("canPlay")
        cleared = op.get("cleared")
        board = self.progress(profile)
        existing = {str(row.get("sectionId")) for row in board.sections()}
        added = 0
        for raw_id in ids:
            sid = str(raw_id)
            if sid in existing:
                continue
            row, created = board.store.ensure(
                "userSectionList", "sectionId",
                int(sid) if sid.isdigit() else sid, board._section_template())
            if created:
                getattr(self, "_tx_created_sections", set()).add(int(sid))
            if row is not None and cleared is True:
                # cleared 是推论：把它落到战斗上，不要直接写小节字段
                for qid in board.graph.quests_of_section(int(sid)):
                    board.set_quest(int(qid), cleared=True)
            existing.add(sid)
            added += 1
        if not added:
            raise ValidationError("这些小节的存档行已经存在", code="already_present")
        extra.add("state.userSectionList")
        return {"added": added}
    def _op_section_bulk(self, profile, op, _force, extra):
        """批量改全部小节。canPlay 由算法维持，不接受写入。"""
        if "canPlay" in op:
            raise ValidationError(
                "解锁状态由算法维持，不能单独调节；请改 cleared",
                code="canplay_derived")
        cleared = _bool(op.get("cleared"), "cleared")
        board = self.progress(profile)
        touched = 0
        for row in list(board.sections()):
            sid = row.get("sectionId")
            if sid is None:
                continue
            for qid in board.graph.quests_of_section(int(sid)):
                if board.set_quest(int(qid), cleared=cleared):
                    touched += 1
        if not touched:
            # 全部小节已经是目标状态：这是幂等成功，不是错误
            return {"sections": 0, "already": True}
        if cleared:
            self._fill_forward(profile, extra)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")
        return {"sections": touched}
    def _op_chapter_bulk(self, profile, op, _force, extra):
        """批量改章节 = 批量改战斗，章节状态随后由 sync 推导。"""
        cleared = _bool(op.get("cleared"), "cleared")
        board = self.progress(profile)
        touched = 0
        for cid in board.graph.dep.chapter_ids():
            for sid in board.graph.sections_of(cid):
                for qid in board.graph.all_quests_of_section(sid):
                    if board.set_quest(int(qid), cleared=cleared):
                        touched += 1
        if not touched:
            raise ValidationError("这些战斗已经是目标状态", code="already_present")
        if cleared:
            self._fill_forward(profile, extra)
        extra.add("state.userSectionList")
        extra.add("state.userQuestBattleList")
        return {"quests": touched}

    def _op_challenge_clear(self, profile, op, _force, extra):
        table = op.get("table")
        groups = {
            "userDailyChallengeList": "challengeId",
            "userLimitedChallengeList": "challengeId",
            "userTotalChallengeList": "challengeId",
            "userDoppelChallengeList": "challengeId",
        }
        if table not in groups:
            raise ValidationError("未知挑战表: %r" % (table,), code="invalid_value")
        key = groups[table]
        by_target = bool(op.get("byTarget"))
        # stamp 决定补哪个时间戳：
        #   None        只补 clearedAt（默认，"达成"）
        #   'clearedAt' 补达成时间
        #   'receivedAt' 补领取时间，并连带补达成时间——游戏里领取前必须先达成
        #               （missions.js:47 没有 clearedAt 就判未达成）
        stamp = op.get("stamp")
        if stamp not in (None, "clearedAt", "receivedAt"):
            raise ValidationError("stamp 只能是 clearedAt / receivedAt",
                                  code="invalid_value")
        catalog = self.challenge_catalog()
        count = op.get("clearedCount")
        count = 1 if count is None else _int(count, "clearedCount", 0, 2 ** 53 - 1)
        touched = 0
        for row in profile["state"].get(table) or []:
            value = count
            if by_target:
                master = catalog.get(str(row.get(key))) or {}
                target = master.get("count")
                if not isinstance(target, int):
                    continue
                value = target
            base = "state.%s[%s=%s]" % (table, key, row.get(key))
            row["clearedCount"] = value
            extra.add(base + ".clearedCount")
            # 清零必须连完成标志一起清：这三个字段里真正决定「是否达成」的是
            # clearedAt / receivedAt（missions.js:47），只把次数写 0 是无效的。
            if value > 0:
                now = self.stamp()
                # 达成时间：没有就补上（已有历史时间戳则保留，那是真实记录）
                if "clearedAt" not in row:
                    row["clearedAt"] = now
                    extra.add(base + ".clearedAt")
                # 领取时间：全部领取时才写，且必须先有达成（这里上面已经补过）
                if stamp == "receivedAt" and "receivedAt" not in row:
                    row["receivedAt"] = now
                    extra.add(base + ".receivedAt")
            else:
                for field in ("clearedAt", "receivedAt"):
                    if field in row:
                        row.pop(field, None)
                        extra.add(base + "." + field)
            touched += 1
        if not touched:
            raise ValidationError("没有挑战行", code="path_missing")

    # ---- 扭蛋

    def _op_gacha_set(self, profile, op, _force, extra):
        field = op.get("field")
        if field not in ("totalCount", "dailyCount", "weeklyCount", "monthlyCount", "count", "paid"):
            raise ValidationError("不允许修改扭蛋字段: %r" % (field,), code="invalid_value")
        value = _int(op.get("value"), field, 0, 2 ** 53 - 1)
        touched = 0
        if op.get("gachaKindId") is not None:
            for row in profile["state"].get("userGachaKindList") or []:
                if str(row.get("gachaKindId")) == str(op["gachaKindId"]):
                    row[field] = value
                    extra.add("state.userGachaKindList[%d].%s" % (profile["state"]["userGachaKindList"].index(row), field))
                    touched += 1
        if op.get("gachaGroupId") is not None:
            for row in profile["state"].get("userGachaGroupList") or []:
                if str(row.get("gachaGroupId")) == str(op["gachaGroupId"]):
                    row[field] = value
                    extra.add("state.userGachaGroupList[%d].%s" % (profile["state"]["userGachaGroupList"].index(row), field))
                    touched += 1
        if op.get("all"):
            for row in profile["state"].get("userGachaKindList") or []:
                row[field] = value
                extra.add("state.userGachaKindList[%d].%s" % (profile["state"]["userGachaKindList"].index(row), field))
                touched += 1
            for row in profile["state"].get("userGachaGroupList") or []:
                if field in row:
                    row[field] = value
                    extra.add("state.userGachaGroupList[%d].%s" % (profile["state"]["userGachaGroupList"].index(row), field))
                    touched += 1
        if not touched:
            raise ValidationError("没有匹配的扭蛋行", code="path_missing")

    # ---- 容量

    def _op_capacity_set(self, profile, op, _force, extra):
        value = _int(op.get("value"), "cardCapacity", 1, 9999)
        profile["state"]["gameUser"]["cardCapacity"] = value
        extra.add("state.gameUser.cardCapacity")

    # ------------------------------------------------------------ 保存

    def save(self, out_path, label=None):
        return self.archive.save(out_path, profile=self.profile, label=label)

    def diff_summary(self):
        before = jsjson.dumps(self.archive.profile)
        after = jsjson.dumps(self.profile)
        return {"changed": before != after, "beforeBytes": jsjson.utf8_len(before),
                "afterBytes": jsjson.utf8_len(after),
                "paths": diff_paths(self.archive.profile, self.profile)[:200]}


_MISSING = object()
