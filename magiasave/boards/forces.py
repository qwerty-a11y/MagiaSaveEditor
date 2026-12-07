"""战力板块：`userTotalForces.totalForces` 是累计值，按增量维护。

本模块只提供「算一张卡的贡献」与「按增量加」，不决定什么时候加——
那是角色/卡片板块的事。
"""


class ForcesBoard:
    TABLE = "userTotalForces"

    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    def total(self):
        return (self.store.state.get(self.TABLE) or {}).get("totalForces", 0)

    @staticmethod
    def card_sum(card):
        if not card:
            return 0
        return sum(int(card.get(k) or 0) for k in ("attack", "defense", "hp"))

    def add(self, delta):
        holder = self.store.state.get(self.TABLE)
        if holder is None or not delta:
            return False
        holder["totalForces"] = int(holder.get("totalForces") or 0) + int(delta)
        return True

    def recompute(self):
        """按当前持有角色重算一次（删除类操作后调用；平时用增量）。"""
        cards = {str(r.get("id")): r for r in self.store.rows("userCardList")}
        total = 0
        for chara in self.store.rows("userCharaList"):
            total += self.card_sum(cards.get(str(chara.get("userCardId"))))
        holder = self.store.state.get(self.TABLE)
        if holder is None:
            return 0
        holder["totalForces"] = total
        return total
