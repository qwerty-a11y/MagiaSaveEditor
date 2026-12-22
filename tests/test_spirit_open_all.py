"""Regression for the character editor's single-transaction Spirit action.

Uses only synthetic data; no player save, networking or client required.
Run: python -B tests/test_spirit_open_all.py
"""
import copy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from magiasave.model import Editor
from magiasave.server import Session, Handler


def example():
    state = {
        "gameUser": {"userId": "owner", "riche": 9071},
        "userCharaList": [], "userCardList": [], "userCharaEnhancementCellList": [],
        "userSectionList": [], "userQuestBattleList": [], "userChapterList": [],
        "userTotalForces": {"userId": "owner", "totalForces": 0},
        "userGiftList": [], "userItemList": [],
    }
    profile = {"formatVersion": 1, "kind": "new", "state": state}
    return Editor(SimpleNamespace(template="new", profile=profile))


class SpiritOpenAll(unittest.TestCase):
    def test_batch_and_undo(self):
        for cid in [1106, 2101, 2202]:
            with self.subTest(charaId=cid):
                ed = example()
                ed.apply([{"op": "chara.add", "charaId": n} for n in [cid, 1001]])
                view = ed.spirit_view(cid)
                nodes = [n for n in view["nodes"] if n["type"] != "START"]
                self.assertEqual(len(nodes), 100 if cid == 1106 else 109)
                single = {"op": "spirit.open", "charaId": cid}
                ed.apply([dict(single, cellId=nodes[0]["cellId"])])
                before = copy.deepcopy(ed.profile)
                other = ed.spirit_view(1001)
                missing = [n["cellId"] for n in ed.spirit_view(cid)["nodes"] if not n["opened"]]
                session = Session()
                session.editor = ed
                handler = SimpleNamespace(session=session)
                ops = [dict(single, cellIds=missing)]
                Handler.api_edit(handler, {"ops": ops})
                self.assertEqual(len(session.undo_stack), 1)
                self.assertTrue(all(n["opened"] for n in ed.spirit_view(cid)["nodes"]))
                self.assertEqual(ed.spirit_view(1001), other)
                for name in ("gameUser", "userGiftList", "userItemList", "userCardList"):
                    self.assertEqual(ed.state[name], before["state"][name])
                self.assertTrue(ed.apply(ops)["noop"])
                Handler.api_undo(handler)
                self.assertEqual(ed.profile, before)


if __name__ == "__main__":
    unittest.main()
