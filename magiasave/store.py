"""最底层：存档内容的读写。

这一层只回答「表里有什么」，不懂任何业务规则：
  - 不判断角色是否可删
  - 不推导章节状态
  - 不校验数值合法性

需要业务判断的，一律交给上层的板块模块。有了它，上层模块可以互相调用对方的
公开方法，而不必各自伸手去掏裸 dict。
"""


class StateStore:
    """按表面积读写 state。

    `rows(table)` 返回底层 dict 列表（可写），`find` 返回单行，
    `ensure` 建行。这里没有任何记脏、推导或校验。
    """

    def __init__(self, state):
        self.state = state

    # ---- 读
    def rows(self, table):
        value = self.state.get(table)
        if value is None:
            return []
        return value

    def find(self, table, key_field, key_value):
        for row in self.rows(table):
            if str(row.get(key_field)) == str(key_value):
                return row
        return None

    def index(self, table, key_field):
        out = {}
        for row in self.rows(table):
            key = row.get(key_field)
            if key is not None:
                out[str(key)] = row
        return out

    def ids(self, table, key_field):
        return {row.get(key_field) for row in self.rows(table)
                if row.get(key_field) is not None}

    # ---- 写
    def ensure(self, table, key_field, key_value, template=None):
        found = self.find(table, key_field, key_value)
        if found is not None:
            return found, False
        row = dict(template or {})
        row[key_field] = key_value
        self.state.setdefault(table, []).append(row)
        return row, True

    def remove(self, table, key_field, key_value):
        rows = self.state.get(table)
        if not rows:
            return False
        keep = [row for row in rows if str(row.get(key_field)) != str(key_value)]
        if len(keep) == len(rows):
            return False
        self.state[table] = keep
        return True

    def remove_where(self, table, predicate):
        rows = self.state.get(table)
        if not rows:
            return 0
        keep = [row for row in rows if not predicate(row)]
        removed = len(rows) - len(keep)
        if removed:
            self.state[table] = keep
        return removed

    # ---- 标量
    def get(self, table, key, default=None):
        return (self.state.get(table) or {}).get(key, default)

    def set(self, table, key, value):
        holder = self.state.get(table)
        if holder is None:
            holder = self.state[table] = {}
        if holder.get(key) == value:
            return False
        holder[key] = value
        return True

    def holder(self, table):
        return self.state.get(table) or {}
