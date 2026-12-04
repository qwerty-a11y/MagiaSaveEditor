"""养成状态板块：状态点（AP/BP 等）与它们的上限行。

状态点表 userStatusList 每行是 {statusId, point}，上限是另一行（statusId 更大）。
本模块只管这两件事。
"""

STATUS_TABLE = "userStatusList"
STATUS_KEY = "statusId"


class StatusBoard:
    def __init__(self, store, stamp=None, peers=None):
        self.store = store
        self.stamp = stamp
        self.peers = peers or {}

    def rows(self):
        return self.store.rows(STATUS_TABLE)

    def row(self, status_id):
        return self.store.find(STATUS_TABLE, STATUS_KEY, status_id)

    def point(self, status_id):
        row = self.row(status_id)
        return int(row.get("point") or 0) if row else 0

    def _template(self):
        user = self.store.state.get("gameUser") or {}
        data = {"point": 0, "checkedAt": self.stamp, "createdAt": self.stamp}
        if user.get("userId"):
            data["userId"] = user["userId"]
        return data

    def set_point(self, status_id, point):
        row = self.row(status_id)
        if row is None:
            row, _ = self.store.ensure(STATUS_TABLE, STATUS_KEY, status_id, self._template())
        if int(row.get("point") or 0) == int(point):
            return False
        row["point"] = int(point)
        return True

    def set_pair(self, status_id, point, max_status_id=None, max_point=None):
        """同时设当前值与上限值。返回改动条数。"""
        touched = 0
        if self.set_point(status_id, point):
            touched += 1
        if max_status_id and max_point is not None:
            if self.set_point(max_status_id, max_point):
                touched += 1
        return touched
