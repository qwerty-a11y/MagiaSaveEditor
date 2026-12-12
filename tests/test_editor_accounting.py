"""编辑器操作回归：只用合成内存档，不读外部玩家存档。"""

import copy
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from magiasave.errors import ValidationError  # noqa: E402
from magiasave.model import Editor  # noqa: E402


def make_editor():
    state = {
        "gameUser": {"userId": "owner"},
        "userCharaList": [], "userCardList": [], "userCharaEnhancementCellList": [],
        "userSectionList": [], "userQuestBattleList": [], "userChapterList": [],
        "userTotalForces": {"userId": "owner", "totalForces": 0},
    }
    profile = {"formatVersion": 1, "kind": "new", "state": state}
    return Editor(SimpleNamespace(template="new", profile=profile))


class EditorAccounting(unittest.TestCase):
    def setUp(self):
        self.editor = make_editor()

    def edit(self, name, **args):
        return self.editor.apply([dict(op=name, **args)])

    def total(self):
        return self.editor.state["userTotalForces"]["totalForces"]

    def add(self, level=1):
        self.edit("chara.add", charaId=2001, level=level)
        return self.editor.state["userCharaList"][-1]["userCardId"]

    def test_add_level_customize_delete(self):
        # 其他来源的战力既不丢失，也不计入新卡。
        self.editor.state["userTotalForces"]["totalForces"] = 73
        uid = self.add()
        self.assertEqual(self.total(), 73 + 8914)
        self.edit("card.set", id=uid, field="level", value=80)
        self.assertEqual(self.total(), 73 + 32088)
        for _ in range(2):
            self.edit("awake.slot", userCardId=uid, targets=[1, 2], value=True)
            self.assertEqual(self.total(), 73 + 32088 + 400)
        self.edit("chara.delete", userCardId=uid)
        self.assertEqual(self.total(), 73)

    def test_active_card_switch_and_bulk_level(self):
        uid = self.add(80)
        self.edit("card.set", id=uid, field="revision", value=2)
        self.edit("card.set", id=uid, field="magiaLevel", value=3)
        self.edit("card.set", id=uid, field="customized1", value=True)
        self.assertEqual(self.total(), 32088 + 1600 + 200)
        self.edit("card.swap", charaId=2001, cardId=20015)
        self.assertEqual(self.total(), 10111 + 1600)
        high = self.editor.state["userCharaList"][0]["userCardId"]
        self.edit("card.swap", charaId=2001, cardId=20014)
        self.assertEqual(self.total(), 32088 + 1600 + 200)
        self.edit("card.swap", charaId=2001, cardId=20015)
        self.assertEqual(self.editor.state["userCharaList"][0]["userCardId"], high)
        self.assertEqual(len(self.editor.state["userCardList"]), 2)
        self.edit("card.set", id=uid, field="revision", value=3)
        self.edit("awake.slot", userCardId=uid, targets=[2], value=True)
        self.assertEqual(self.total(), 10111 + 1600)
        self.edit("card.set_all_levels", level=40)
        low, active = self.editor.state["userCardList"]
        self.assertEqual(low["level"], 80)
        self.assertEqual(self.total(), active["attack"] + active["hp"] + active["defense"] + 1600)
        self.edit("chara.delete", userCardId=high)
        self.assertEqual(self.editor.state["userCardList"], [])
        self.assertEqual(self.total(), 0)

    def test_stats_and_spirit_deltas(self):
        uid = self.add()
        before = self.total()
        self.edit("card.set", id=uid, field="attack", value=1509)
        self.assertEqual(self.total(), before + 1)
        self.edit("card.restoreStats", id=uid)
        self.assertEqual(self.total(), before)
        for _ in range(2):
            self.edit("spirit.open", charaId=2001, cellId=47102)
            self.assertEqual(self.total(), before + 52 + 188)
        self.edit("spirit.close", charaId=2001, all=True)
        self.assertEqual(self.total(), before)
        self.edit("spirit.open", charaId=2001, cellId=47102)
        self.edit("chara.delete", userCardId=uid)
        self.assertEqual(self.total(), 0)

    def test_old_uncredited_card_keeps_other_cards(self):
        self.edit("chara.add", charaId=1001)
        uid = self.add(80)
        self.editor.state["userTotalForces"]["totalForces"] = 5103
        self.edit("awake.slot", userCardId=uid, targets=[1, 2], value=True)
        self.edit("chara.delete", userCardId=uid)
        self.assertEqual(self.total(), 5103)

    def test_inconsistent_total_does_not_remove_cards(self):
        uid = self.add()
        self.editor.state["userTotalForces"]["totalForces"] = 8913
        before = copy.deepcopy(self.editor.profile)
        with self.assertRaises(ValidationError) as caught:
            self.edit("chara.delete", userCardId=uid)
        self.assertEqual(caught.exception.code, "chara_force_unverified")
        self.assertEqual(self.editor.profile, before)

    def test_foreign_history_stays_intact(self):
        self.add()
        self.edit("card.swap", charaId=2001, cardId=20015)
        self.editor.state["userCardList"][0]["userId"] = "other"
        before = copy.deepcopy(self.editor.profile)
        with self.assertRaises(ValidationError) as caught:
            self.edit("chara.delete", charaId=2001)
        self.assertEqual(caught.exception.code, "chara_ambiguous")
        self.assertEqual(self.editor.profile, before)

    def test_chapter_clear_binds_new_rows_only(self):
        self.editor.state["userChapterList"].append(
            {"chapterId": 11, "cleared": False, "userId": "keep"})
        self.edit("chapter.clear", chapterId=14, cleared=True)
        rows = {r["chapterId"]: r for r in self.editor.state["userChapterList"]}
        self.assertEqual(rows[11]["userId"], "keep")
        for index in (12, 13, 14):
            self.assertEqual(rows[index].get("userId"), "owner")
        before = copy.deepcopy(self.editor.state["userChapterList"])
        self.edit("chapter.clear", chapterId=14, cleared=True)
        self.assertEqual(self.editor.state["userChapterList"], before)

    def test_missing_owner_is_atomic(self):
        self.editor.state["gameUser"]["userId"] = "  "
        before = copy.deepcopy(self.editor.profile)
        with self.assertRaises(ValidationError) as caught:
            self.edit("chapter.clear", chapterId=14, cleared=True)
        self.assertEqual(caught.exception.code, "missing_chapter_owner")
        self.assertEqual(self.editor.profile, before)


if __name__ == "__main__":
    unittest.main()
