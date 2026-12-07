"""事实层门面：小节 / 战斗两类记录的唯一写入口。"""


class Row:
    __slots__ = ("_store", "_data", "_kind")

    def __init__(self, store, data, kind):
        self._store = store
        self._data = data
        self._kind = kind

    def get(self, key, default=None):
        return self._data.get(key, default)

    def __getitem__(self, key):
        return self._data[key]

    def __setitem__(self, key, value):
        self.set(key, value)

    def __contains__(self, key):
        return key in self._data

    def keys(self):
        return self._data.keys()

    def items(self):
        return self._data.items()

    def raw(self):
        return self._data

    def set(self, key, value):
        if key in self._data and self._data.get(key) == value:
            return False
        self._data[key] = value
        self._store.touch(self._kind, key)
        return True

    def update(self, values):
        changed = False
        for key, value in values.items():
            changed |= self.set(key, value)
        return changed

    def drop(self, key):
        if key not in self._data:
            return False
        del self._data[key]
        self._store.touch(self._kind, key)
        return True


class ProgressStore:
    SECTION = "section"
    QUEST = "quest"
    _KEYS = {SECTION: ("userSectionList", "sectionId"),
             QUEST: ("userQuestBattleList", "questBattleId")}

    def __init__(self, state, stamp=None):
        self._state = state
        self._stamp = stamp
        self.dirty = False
        self._touched = set()
        self.baseline = None

    def touch(self, kind, field=None):
        self.dirty = True
        if field is not None:
            self._touched.add((kind, str(field)))

    @property
    def touched_fields(self):
        return set(self._touched)

    def reset_dirty(self):
        self.dirty = False
        self._touched.clear()

    def _table(self, kind, create=False):
        table = self._KEYS[kind][0]
        rows = self._state.get(table)
        if rows is None:
            if not create:
                return []
            rows = self._state[table] = []
            self.touch(kind)
        return rows

    def _key_field(self, kind):
        return self._KEYS[kind][1]

    def index(self, kind):
        key_field = self._key_field(kind)
        out = {}
        for data in self._table(kind):
            key = data.get(key_field)
            if key is not None:
                out[int(key)] = Row(self, data, kind)
        return out

    def ids(self, kind):
        key_field = self._key_field(kind)
        return {int(row.get(key_field)) for row in self._table(kind)
                if row.get(key_field) is not None}

    def find(self, kind, ident):
        key_field = self._key_field(kind)
        target = int(ident)
        for data in self._table(kind):
            if int(data.get(key_field) or 0) == target:
                return Row(self, data, kind)
        return None

    def ensure(self, kind, ident, prefix=None):
        found = self.find(kind, ident)
        if found is not None:
            return found
        key_field = self._key_field(kind)
        data = {key_field: int(ident)}
        data.update(prefix or {})
        self._table(kind, create=True).append(data)
        self.touch(kind, key_field)
        return Row(self, data, kind)

    def drop(self, kind, ident):
        key_field = self._key_field(kind)
        target = int(ident)
        rows = self._table(kind)
        keep = [row for row in rows if int(row.get(key_field) or 0) != target]
        if len(keep) == len(rows):
            return False
        self._state[self._KEYS[kind][0]] = keep
        self.touch(kind, key_field)
        return True

    def mark_cleared(self, kind, ident, cleared, stamp=None):
        row = self.find(kind, ident)
        if row is None:
            if not cleared:
                return False
            row = self.ensure(kind, ident)
        changed = row.set("cleared", bool(cleared))
        if cleared:
            if "canPlay" in row:
                changed |= row.set("canPlay", True)
            if kind == self.QUEST and "clearCount" in row:
                changed |= row.set("clearCount", max(1, int(row.get("clearCount") or 0)))
            stamp = stamp or self._stamp
            if "firstClearedAt" in row and not row.get("firstClearedAt") and stamp:
                changed |= row.set("firstClearedAt", stamp)
            if "lastClearedAt" in row and stamp:
                changed |= row.set("lastClearedAt", stamp)
        elif kind == self.QUEST and "clearCount" in row:
            changed |= row.set("clearCount", 0)
        return changed

    def all_of(self, kind):
        key_field = self._key_field(kind)
        return [Row(self, data, kind) for data in self._table(kind)
                if data.get(key_field) is not None]

