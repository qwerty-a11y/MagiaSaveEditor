"""卡片与结晶板块。

卡片和结晶都是「养成对象」：一行一个实例（id 是 uuid 或递增 id），带 level/lbCount 等
成长字段。它们的数值由成长公式推算，不直接写（避免和公式打架），所以本模块只提供
「合法地设等级 / 突破 / 标记位」这些动作。
"""

CARD_TABLE = "userCardList"
CARD_KEY = "id"
PIECE_TABLE = "userPieceList"
PIECE_KEY = "id"

# 卡片：等级/突破/标记类字段 + 白板数值（服务端对 card.* 只做强校验以外的约束，
# 所以白板允许直接写，写的时候由 model 负责同步 userTotalForces）
CARD_FIELDS = ("level", "experience", "magiaLevel", "revision", "displayCardId",
               "enabled", "customized1", "customized2", "customized3", "customized4",
               "customized5", "customized6", "attack", "defense", "hp")
PIECE_FIELDS = ("level", "experience", "lbCount", "protect", "archive",
                "attack", "defense", "hp")


class CardBoard:
    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    def cards(self):
        return self.store.rows(CARD_TABLE)

    def card(self, card_uid):
        return self.store.find(CARD_TABLE, CARD_KEY, card_uid)

    def of_chara(self, chara_row):
        if not chara_row:
            return None
        return self.card(chara_row.get("userCardId"))

    def find(self, card_uid=None, card_id=None):
        if card_uid is not None:
            row = self.card(card_uid)
            if row is not None:
                return row
        if card_id is not None:
            hits = [r for r in self.cards() if str(r.get("cardId")) == str(card_id)]
            if len(hits) == 1:
                return hits[0]
        return None

    def set_field(self, card_uid, field, value):
        row = self.card(card_uid)
        if row is None or field not in CARD_FIELDS:
            return False
        if row.get(field) == value:
            return False
        row[field] = value
        return True

    def add(self, row):
        self.store.state.setdefault(CARD_TABLE, []).append(row)
        return row

    def remove(self, card_uid):
        return self.store.remove(CARD_TABLE, CARD_KEY, card_uid)


class PieceBoard:
    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    def pieces(self):
        return self.store.rows(PIECE_TABLE)

    def piece(self, instance_id):
        return self.store.find(PIECE_TABLE, PIECE_KEY, instance_id)

    def find(self, instance_id=None, piece_id=None):
        if instance_id is not None:
            row = self.piece(instance_id)
            if row is not None:
                return row
        if piece_id is not None:
            hits = [r for r in self.pieces() if str(r.get("pieceId")) == str(piece_id)]
            if len(hits) == 1:
                return hits[0]
        return None

    def set_field(self, instance_id, field, value):
        row = self.piece(instance_id)
        if row is None or field not in PIECE_FIELDS:
            return False
        if row.get(field) == value:
            return False
        row[field] = value
        return True

    def add(self, row):
        self.store.state.setdefault(PIECE_TABLE, []).append(row)
        return row

    def remove(self, instance_id):
        return self.store.remove(PIECE_TABLE, PIECE_KEY, instance_id)
