"""魔法少女板块。

只负责「角色本身」与它的直接附属（角色行、卡片、强化格、精神树、属性强化格、
衣装、魔女化身）。凡是别人家的数据（队伍引用、总战力汇总）都不由这里处理——
需要清理时调用对应板块的公开方法，自己的职责到此为止。

这样删除一个角色时，本模块不出现任何队伍表的字段名。
"""


class CharaBoard:
    """角色板块。构造时拿到低级存储与「其他板块」的引用。"""

    TABLES = {
        "chara": "userCharaList",
        "card": "userCardList",
        "spirit": "userCharaEnhancementCellList",
        "attribute": "userCharaAtbEnhancementCellList",
        "costume": "userLive2dList",
        "doppel": "userDoppelList",
    }

    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    # ---- 读
    def row(self, chara_id):
        return self.store.find(self.TABLES["chara"], "charaId", chara_id)

    def all_rows(self):
        return self.store.rows(self.TABLES["chara"])

    def card_of(self, chara_row):
        if not chara_row:
            return None
        return self.store.find(self.TABLES["card"], "id", chara_row.get("userCardId"))

    def exists(self, chara_id):
        return self.row(chara_id) is not None

    def appearance(self):
        """该存档拥有的角色与已获得的衣装。给剧情板块判定剧情行是否该存在。

        返回 (owned_chara_ids, worn) —— worn 是 {(charaId, live2dId)} 集合。
        """
        owned = set()
        for row in self.all_rows():
            chara_id = row.get("charaId")
            if chara_id is not None and row.get("userId"):
                owned.add(int(chara_id))
        worn = set()
        for row in self.store.rows(self.TABLES["costume"]):
            chara_id, live2d = row.get("charaId"), row.get("live2dId")
            if chara_id is not None and live2d is not None:
                worn.add((int(chara_id), str(live2d)))
        return owned, worn

    # ---- 写
    def set_field(self, chara_id, field, value):
        row = self.row(chara_id)
        if row is None:
            return False
        if row.get(field) == value:
            return False
        row[field] = value
        return True

    def all_cells(self, kind):
        return self.store.rows(self.TABLES[kind])

    def cells(self, kind, chara_id):
        """某一类附属（spirit / attribute / costume / doppel）的行。"""
        target = str(chara_id)
        return [r for r in self.all_cells(kind) if str(r.get("charaId")) == target]

    def add_cell(self, kind, row):
        """往附属表加一行。"""
        table = self.TABLES[kind]
        self.store.state.setdefault(table, []).append(row)
        return row

    def drop_cells(self, kind, chara_id):
        """删掉某角色的全部该类附属，返回删除条数。"""
        table = self.TABLES[kind]
        target = str(chara_id)
        return self.store.remove_where(table, lambda r: str(r.get("charaId")) == target)

    def drop_cell(self, kind, chara_id, key_field, key_value):
        """删掉某角色的一条特定附属（例如某个精神树节点）。"""
        table = self.TABLES[kind]
        target = str(chara_id)
        rows = self.store.state.get(table) or []
        keep = [r for r in rows
                if not (str(r.get("charaId")) == target
                        and str(r.get(key_field)) == str(key_value))]
        removed = len(rows) - len(keep)
        if removed:
            self.store.state[table] = keep
        return removed

    def _cards_of_chara(self, chara_id):
        """这个角色名下的全部卡（含升星前留下的低星卡）。"""
        out = []
        for row in self.store.rows(self.TABLES['card']):
            master = self.masters.card(row.get('cardId')) if getattr(self, 'masters', None) else None
            no = (master or {}).get('charaNo')
            if no is not None and int(no) == int(chara_id):
                out.append(row.get('id'))
        return out

    def remove(self, chara_id, protected=(), force_cost=None):
        """删除角色及其直接附属。

        返回 `{"removed": [...], "peers": {...}}`：`removed` 是本模块清掉的表，
        `peers` 是交给别的板块处理的事项（本模块不关心它们怎么实现）。
        """
        if str(chara_id) in {str(x) for x in protected}:
            raise PermissionError("chara_protected")
        row = self.row(chara_id)
        if row is None:
            return {"removed": [], "peers": {}}

        card_ids = []
        user_card_id = row.get("userCardId")
        if user_card_id is not None:
            card_ids.append(user_card_id)

        removed = []
        # 本板块直接附属：按 charaId / userCardId 清
        for key in ("spirit", "attribute"):
            n = self.store.remove_where(
                self.TABLES[key],
                lambda r, cid=str(chara_id): str(r.get("charaId")) == cid)
            if n:
                removed.append(self.TABLES[key])
        n = self.store.remove_where(
            self.TABLES["costume"],
            lambda r, cid=str(chara_id): str(r.get("charaId")) == cid)
        if n:
            removed.append(self.TABLES["costume"])
        n = self.store.remove_where(
            self.TABLES["doppel"],
            lambda r, cid=str(chara_id): str(r.get("charaId")) == cid)
        if n:
            removed.append(self.TABLES["doppel"])

        # 卡片归本板块管。一个角色可能有多张卡：升星后低星的那几张
        # 会留在 userCardList 里，但 userCharaList 只记当前星级的 userCardId。
        # 删角色时要把这个角色的卡全清掉，否则会留下没有主人的孤儿卡。
        for card_id in card_ids:
            if self.store.remove(self.TABLES['card'], 'id', card_id):
                if self.TABLES['card'] not in removed:
                    removed.append(self.TABLES['card'])
        for card_id in self._cards_of_chara(chara_id):
            if card_id in card_ids:
                continue
            if self.store.remove(self.TABLES['card'], 'id', card_id):
                card_ids.append(card_id)
            if self.TABLES['card'] not in removed:
                removed.append(self.TABLES['card'])
        # 角色行最后删
        if self.store.remove(self.TABLES["chara"], "charaId", chara_id):
            removed.append(self.TABLES["chara"])

        # 不属于本板块的事，交给别人
        peers = {}
        for name in ("deck", "forces"):
            board = self.peers.get(name)
            if board is None:
                continue
            if name == "deck":
                peers[name] = board.drop_card_references(card_ids)
            elif name == "forces":
                if force_cost is None:
                    peers[name] = board.recompute()
                else:
                    # 仅扣目标角色已计入的贡献，保留其余来源的加成。
                    board.add(-force_cost)
                    peers[name] = board.total()
        return {"removed": removed, "peers": peers, "cardIds": card_ids}
