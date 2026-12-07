"""交叉黑盒测试：以 UI 入口为基准，比较 master 与重构分支的行为。

设计
----
同一份存档、同一串「前端会发出的请求」，分别打到两个版本的服务上，比较：

  1. 只读接口：状态码 + 响应形状（长度 / 关键状态位）
  2. 编辑操作：状态码 + 错误码（含故意非法的用例）
  3. 落盘后各表内容指纹

B 分支（重构）新增的接口/表用 KNOWN_NEW 显式列出，报告里单列，不计回归；
时间戳 / uuid / revision 这类必然不同的值在比较前剔除。

用法
----
    python tools/cross_blackbox.py --a <A目录> --b <B目录> --save <存档> [--out 报告]
"""

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

READ_ENDPOINTS = [
    ("概览", "/api/overview?diff=0"),
    ("资源", "/api/view/status"),
    ("道具", "/api/view/items?limit=50"),
    ("道具-分类", "/api/view/items-families"),
    ("道具-时间线", "/api/view/items-timelines"),
    ("魔法少女", "/api/view/charas?limit=50"),
    ("记忆结晶", "/api/view/pieces?limit=50"),
    ("队伍", "/api/view/decks"),
    ("阵型", "/api/view/formations"),
    ("章节", "/api/view/chapters"),
    ("挑战", "/api/view/challenges"),
    ("素材", "/api/view/gifts"),
    ("任务树", "/api/view/quests-tree"),
    ("小节树", "/api/view/section-tree"),
]

# B 分支新增的接口（A 里没有），不算回归
KNOWN_NEW_ENDPOINTS = {
    "/api/view/arena",
    "/api/view/events?limit=20",
    "/api/view/items-groups?family=all",
}

EDIT_CASES = [
    ("道具-设值", {"ops": [{"op": "item.set", "itemId": "YELL", "quantity": 4321}]}),
    ("道具-加值", {"ops": [{"op": "item.add", "itemId": "YELL", "quantity": -21}]}),
    ("货币-riche", {"ops": [{"op": "money.set", "kind": "riche", "value": 98765}]}),
    ("礼物-设值", {"ops": [{"op": "gift.set", "giftId": 401, "quantity": 77}]}),
    ("状态点", {"ops": [{"op": "status.set", "statusId": "ACP", "point": 55}]}),
    ("玩家昵称", {"ops": [{"op": "player.set", "field": "loginName", "value": "abtest"}]}),
    ("玩家简介", {"ops": [{"op": "player.set", "field": "comment", "value": "hello"}]}),
    ("卡片等级", {"ops": [{"op": "card.set", "field": "level", "value": 1}]}),
    ("卡片魔力", {"ops": [{"op": "card.set", "field": "magiaLevel", "value": 1}]}),
    ("结晶等级", {"ops": [{"op": "piece.set", "field": "level", "value": 2}]}),
    ("结晶突破", {"ops": [{"op": "piece.set", "field": "lbCount", "value": 1}]}),
    ("角色羁绊", {"ops": [{"op": "chara.set", "field": "bondsTotalPt", "value": 3000}]}),
    ("拒绝-改结晶攻击", {"ops": [{"op": "piece.set", "field": "attack", "value": 1}]}),
    ("拒绝-改身份", {"ops": [{"op": "user.set", "field": "id", "value": "x"}]}),
    ("拒绝-未知op", {"ops": [{"op": "nope.op"}]}),
    ("拒绝-空操作", {"ops": []}),
]

VOLATILE = ("createdAt", "clearedAt", "firstClearedAt", "lastClearedAt",
            "receivedAt", "checkedAt", "updatedAt", "userQuestBattleResultId")


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class Server:
    def __init__(self, root, save, label):
        self.root = os.path.abspath(root)
        self.save = save
        self.label = label
        self.port = free_port()
        self.proc = None

    def __enter__(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = self.root
        self.proc = subprocess.Popen(
            [sys.executable, "launcher.py", "--port", str(self.port),
             "--host", "127.0.0.1", "--no-browser", "--archive", self.save],
            cwd=self.root, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + 45
        while time.time() < deadline:
            if self.proc.poll() is not None:
                err = self.proc.stderr.read().decode("utf-8", "replace")[-800:]
                raise SystemExit("[%s] 启动失败:\n%s" % (self.label, err))
            try:
                self.get("/api/status")
                return self
            except Exception:
                time.sleep(0.4)
        raise SystemExit("[%s] 启动超时" % self.label)

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def get(self, path):
        with urllib.request.urlopen(self._url(path), timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def post(self, body, path="/api/edit"):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self._url(path), data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(raw)
            except Exception:
                return exc.code, {"raw": raw[:200]}

    def save_as(self, path):
        return self.post({"path": path}, "/api/save")

    def dump_state(self):
        value = self.get("/api/raw?path=state")
        return (value or {}).get("value") or {}


def shape(payload):
    if not isinstance(payload, dict):
        return {"type": type(payload).__name__}
    out = {}
    for key in ("ok", "total", "loaded", "dirty", "noop", "code"):
        if key in payload:
            out[key] = payload[key]
    for key in ("rows", "families", "groups", "parts", "changed"):
        value = payload.get(key)
        if isinstance(value, list):
            out["%s.len" % key] = len(value)
    return out


def normalize(value):
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in sorted(value.items()) if k not in VOLATILE}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def table_digest(state):
    out = {}
    for table, rows in sorted(state.items()):
        blob = json.dumps(normalize(rows), sort_keys=True,
                          ensure_ascii=False).encode("utf-8")
        out[table] = hashlib.sha1(blob).hexdigest()[:12]
    return out


def run_reads(a_server, b_server, report):
    report.append("=== [1] 只读接口 ===")
    same = 0
    expected = []
    fails = []
    for page, path in READ_ENDPOINTS:
        results = {}
        for server in (a_server, b_server):
            try:
                results[server.label] = (200, shape(server.get(path)))
            except urllib.error.HTTPError as exc:
                results[server.label] = (exc.code, {"code": str(exc.reason)})
            except Exception as exc:
                results[server.label] = ("EXC", {"code": str(exc)[:60]})
        a_result, b_result = results["A"], results["B"]
        if a_result == b_result:
            same += 1
            continue
        if path in KNOWN_NEW_ENDPOINTS and a_result[0] != 200:
            expected.append("%s %s" % (page, path))
        else:
            fails.append((page, path, a_result, b_result))
    report.append("  一致 %d / %d" % (same, len(READ_ENDPOINTS)))
    for item in expected:
        report.append("  [B 新增] %s" % item)
    for page, path, a_result, b_result in fails:
        report.append("  [差异] %s %s  A=%r  B=%r" % (page, path, a_result, b_result))
    return fails


def run_edits(a_server, b_server, report):
    report.append("")
    report.append("=== [2] 编辑操作（状态码 + 错误码）===")
    same = 0
    fails = []
    for label, body in EDIT_CASES:
        a_code, a_body = a_server.post(body)
        b_code, b_body = b_server.post(body)
        a_out = (a_code, (a_body or {}).get("code") if isinstance(a_body, dict) else None)
        b_out = (b_code, (b_body or {}).get("code") if isinstance(b_body, dict) else None)
        if a_out == b_out:
            same += 1
        else:
            fails.append((label, a_out, b_out))
            report.append("  [差异] %-14s A=%r  B=%r" % (label, a_out, b_out))
    report.append("  一致 %d / %d" % (same, len(EDIT_CASES)))
    return fails


def run_state(a_server, b_server, work, report):
    report.append("")
    report.append("=== [3] 落盘后各表内容 ===")
    a_server.save_as(os.path.join(work, "out_a.zip"))
    b_server.save_as(os.path.join(work, "out_b.zip"))
    state_a = a_server.dump_state()
    state_b = b_server.dump_state()
    digest_a, digest_b = table_digest(state_a), table_digest(state_b)
    tables = sorted(set(digest_a) | set(digest_b))
    diff = [t for t in tables if digest_a.get(t) != digest_b.get(t)]
    report.append("  表 %d 张，内容不同 %d 张" % (len(tables), len(diff)))
    for table in diff:
        a_rows = state_a.get(table)
        b_rows = state_b.get(table)
        la = len(a_rows) if isinstance(a_rows, list) else "-"
        lb = len(b_rows) if isinstance(b_rows, list) else "-"
        report.append("    %-34s A=%s行 B=%s行" % (table, la, lb))
    return diff, state_a, state_b


def describe_table_diff(state_a, state_b, table, report, limit=5):
    """对差异表给出可读说明：多/少了哪些键。"""
    a_rows = state_a.get(table)
    b_rows = state_b.get(table)
    if not isinstance(a_rows, list) or not isinstance(b_rows, list):
        report.append("      （非列表，跳过细项）")
        return
    key_field = None
    for candidate in ("sectionId", "questBattleId", "chapterId", "charaId",
                      "id", "itemId", "giftId", "statusId", "deckType"):
        if a_rows and candidate in a_rows[0]:
            key_field = candidate
            break
    if key_field is None:
        report.append("      （找不到主键，跳过细项）")
        return
    a_keys = {str(r.get(key_field)) for r in a_rows}
    b_keys = {str(r.get(key_field)) for r in b_rows}
    only_a = sorted(a_keys - b_keys)[:limit]
    only_b = sorted(b_keys - a_keys)[:limit]
    if only_a:
        report.append("      A 独有 %d 个，例 %s" % (len(a_keys - b_keys), only_a))
    if only_b:
        report.append("      B 独有 %d 个，例 %s" % (len(b_keys - a_keys), only_b))
    if not only_a and not only_b:
        # 键相同：逐字段比较，报出前几处
        index_b = {str(r.get(key_field)): r for r in b_rows}
        shown = 0
        for row in a_rows:
            key = str(row.get(key_field))
            other = index_b.get(key) or {}
            norm_a = normalize(row)
            norm_b = normalize(other)
            if norm_a == norm_b:
                continue
            fields = sorted(set(norm_a) | set(norm_b))
            for field in fields:
                if norm_a.get(field) == norm_b.get(field):
                    continue
                report.append("      %s=%s 字段 %s: A=%r B=%r"
                              % (key_field, key, field,
                                 norm_a.get(field), norm_b.get(field)))
                shown += 1
                break
            if shown >= limit:
                break


def main(argv=None):
    parser = argparse.ArgumentParser(description="交叉黑盒测试")
    parser.add_argument("--a", required=True)
    parser.add_argument("--b", required=True)
    parser.add_argument("--save", required=True)
    parser.add_argument("--out")
    parser.add_argument("--work")
    parser.add_argument("--cases", default="all",
                        choices=["all", "reads", "edits", "state"])
    args = parser.parse_args(argv)

    work = args.work or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "_work", "cross")
    os.makedirs(work, exist_ok=True)

    report = ["交叉黑盒测试",
              "  A = %s" % os.path.abspath(args.a),
              "  B = %s" % os.path.abspath(args.b),
              "  存档 = %s" % os.path.abspath(args.save), ""]

    read_fails = []
    edit_fails = []
    diff_tables = []
    state_a = state_b = {}
    with Server(args.a, args.save, "A") as a_server, \
            Server(args.b, args.save, "B") as b_server:
        if args.cases in ("all", "reads"):
            read_fails = run_reads(a_server, b_server, report)
        if args.cases in ("all", "edits"):
            edit_fails = run_edits(a_server, b_server, report)
        if args.cases in ("all", "state"):
            diff_tables, state_a, state_b = run_state(a_server, b_server, work, report)
        if diff_tables:
            report.append("")
            report.append("  差异表细项:")
            for table in diff_tables:
                report.append("    · %s" % table)
                describe_table_diff(state_a, state_b, table, report)

    report.append("")
    report.append("=== 结论 ===")
    report.append("  只读接口回归: %d" % len(read_fails))
    report.append("  编辑操作回归: %d" % len(edit_fails))
    report.append("  内容不同的表: %d" % len(diff_tables))
    regressions = len(read_fails) + len(edit_fails)
    report.append("  判定: %s" % ("通过" if regressions == 0 and not diff_tables
                                  else "有回归"))

    text = "\n".join(report)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return 0 if not (read_fails or edit_fails or diff_tables) else 1


if __name__ == "__main__":
    sys.exit(main())
