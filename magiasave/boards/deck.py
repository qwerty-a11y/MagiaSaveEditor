"""队伍板块：只管队伍里的引用关系，不碰角色或卡片本身。"""


class DeckBoard:
    TABLES = {"deck": "userDeckList", "formation": "userFormationSheetList"}

    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    # ---- 读
    def decks(self):
        return self.store.rows(self.TABLES["deck"])

    def deck(self, deck_type):
        return self.store.find(self.TABLES["deck"], "deckType", deck_type)

    def references_of(self, card_id):
        """哪些队伍位引用了这张卡。"""
        target = str(card_id)
        hits = []
        for deck in self.decks():
            for key, value in deck.items():
                if key.startswith("userCardId") and value is not None and str(value) == target:
                    hits.append((deck.get("deckType"), key))
        return hits

    # ---- 写（只处理引用，不删角色）
    def drop_card_references(self, card_ids):
        """把指向这些卡片的队伍位清空，返回清掉的格子数。"""
        targets = {str(x) for x in card_ids}
        cleared = 0
        for deck in self.decks():
            for key in list(deck.keys()):
                if not key.startswith("userCardId"):
                    continue
                value = deck.get(key)
                if value is not None and str(value) in targets:
                    deck[key] = None
                    cleared += 1
        return cleared

    def clear_slot(self, deck_type, position_field):
        deck = self.deck(deck_type)
        if deck is None or deck.get(position_field) is None:
            return False
        deck[position_field] = None
        return True
