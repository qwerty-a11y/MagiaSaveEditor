"""道具与礼物板块。

道具表 userItemList、礼物表 userGiftList。这两张表结构相同（都是一行一个 id + quantity），
但语义不同：道具是玩家资源，礼物是养成素材。放在一个板块里因为它们共享同一套
「按 id 取行、加减数量」的逻辑。
"""

ITEM_TABLE = "userItemList"
ITEM_KEY = "itemId"
GIFT_TABLE = "userGiftList"
GIFT_KEY = "giftId"


class ItemBoard:
    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    # ---- 读
    def item(self, code):
        return self.store.find(ITEM_TABLE, ITEM_KEY, code)

    def gift(self, gift_id):
        return self.store.find(GIFT_TABLE, GIFT_KEY, gift_id)

    def items(self):
        return self.store.rows(ITEM_TABLE)

    def gifts(self):
        return self.store.rows(GIFT_TABLE)

    def amount(self, code):
        row = self.item(code)
        return int(row.get("quantity") or 0) if row else 0

    # ---- 写
    def _template(self):
        user = self.store.state.get("gameUser") or {}
        data = {"quantity": 0, "total": 0, "environmentId": "COMMON"}
        if user.get("userId"):
            data["userId"] = user["userId"]
        if self.stamp:
            data["createdAt"] = self.stamp
        return data

    def set_item(self, code, quantity, total=None):
        row = self.item(code)
        if row is None:
            row, _ = self.store.ensure(ITEM_TABLE, ITEM_KEY, code, self._template())
        changed = False
        if int(row.get("quantity") or 0) != int(quantity):
            row["quantity"] = int(quantity)
            changed = True
        if total is not None and int(row.get("total") or 0) != int(total):
            row["total"] = int(total)
            changed = True
        return changed

    def add_item(self, code, delta):
        row = self.item(code)
        if row is None:
            row, _ = self.store.ensure(ITEM_TABLE, ITEM_KEY, code, self._template())
        current = int(row.get("quantity") or 0)
        target = max(0, current + int(delta))
        if target == current:
            return False
        row["quantity"] = target
        return True

    def delete_item(self, code):
        return self.store.remove(ITEM_TABLE, ITEM_KEY, code)

    def set_gift(self, gift_id, quantity):
        row = self.gift(gift_id)
        if row is None:
            row, _ = self.store.ensure(GIFT_TABLE, GIFT_KEY, gift_id, self._template())
        if int(row.get("quantity") or 0) == int(quantity):
            return False
        row["quantity"] = int(quantity)
        return True

    # ---- 货币（gameUser.riche 与几种「本质是道具」的货币）
    def money(self, kind):
        if kind == "riche":
            return int((self.store.state.get("gameUser") or {}).get("riche") or 0)
        return self.amount(kind)

    def set_money(self, kind, amount):
        if kind == "riche":
            user = self.store.state.get("gameUser")
            if user is None:
                return False
            if int(user.get("riche") or 0) == int(amount):
                return False
            user["riche"] = int(amount)
            return True
        return self.set_item(kind, amount)
