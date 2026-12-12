"""Regression tests for the operations wired to the story detail buttons."""
import copy
import os
import sys
import unittest
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from magiasave.model import Editor
from magiasave.errors import ValidationError


class SectionDetail(unittest.TestCase):
    def setUp(self):
        state = {
            "gameUser": {"userId": "owner"}, "userTotalForces": {"userId": "owner", "totalForces": 0},
            "userCharaList": [], "userCardList": [], "userCharaEnhancementCellList": [],
            "userChapterList": [], "userSectionList": [], "userQuestBattleList": [],
        }
        profile = {"formatVersion": 1, "kind": "new", "state": state}
        self.editor = Editor(SimpleNamespace(template="new", profile=profile))

    def edit(self, name, sid=102204, **args):
        return self.editor.apply([dict(op=name, sectionId=sid, **args)])

    def board(self):
        return self.editor.progress(self.editor.profile)

    def test_unlock_stops_before_requested_section(self):
        self.edit("story.unlock")
        b = self.board()
        self.assertTrue(b.section(102203)["cleared"])
        self.assertFalse(b.section(102204)["cleared"])
        self.assertTrue(b.section(102204)["canPlay"])
        self.assertNotIn(1022041, b.cleared_quests())
        self.assertIsNone(b.section(102301))

    def test_unlock_keeps_partial_win(self):
        self.edit("story.unlock")
        self.edit("quest.set", questBattleId=1022041, cleared=True)
        self.edit("story.unlock")
        self.assertIn(1022041, self.board().cleared_quests())
        self.assertNotIn(1022042, self.board().cleared_quests())

    def test_clear_and_revert(self):
        self.edit("section.clear", cleared=True)
        b = self.board()
        self.assertTrue(b.chapter_row(22)["cleared"])
        self.assertTrue(b.section(102301)["canPlay"])
        self.assertIn(1022049, b.cleared_quests())
        self.assertNotIn(10220451, b.cleared_quests())
        self.edit("section.clear", cleared=False)
        b = self.board()
        self.assertTrue(b.section(102203)["cleared"])
        self.assertFalse(b.chapter_row(22)["cleared"])
        self.assertFalse(b.section(102204)["cleared"])
        self.assertNotIn(1022041, b.cleared_quests())
        self.assertIsNone(b.section(102301))

    def test_relock_and_unlock(self):
        self.edit("section.clear", cleared=True)
        self.edit("story.lock")
        b = self.board()
        self.assertIsNone(b.section(102204))
        self.assertIsNone(b.section(102301))
        self.assertIsNone(b.quest(1022041))
        self.assertFalse(b.chapter_row(22)["cleared"])
        self.assertIn(1022037, b.cleared_quests())
        self.assertNotIn(1022038, b.cleared_quests())
        self.edit("story.unlock")
        self.assertTrue(self.board().section(102203)["cleared"])
        self.assertFalse(self.board().section(102204)["cleared"])

    def test_prerequisites_at_merge(self):
        self.edit("story.unlock", 101914)
        b = self.board()
        for sid in (101913, 101917):
            self.assertTrue(b.section(sid)["cleared"])
        self.assertFalse(b.section(101914)["cleared"])

    def test_root_lock_rejected(self):
        before = copy.deepcopy(self.editor.profile)
        with self.assertRaises(ValidationError):
            self.edit("story.lock", 101101)
        self.assertEqual(self.editor.profile, before)

    def test_invalid_is_atomic(self):
        before = copy.deepcopy(self.editor.profile)
        with self.assertRaises(ValidationError):
            self.editor.apply([dict(op="story.unlock", sectionId=102204),
                               dict(op="section.clear", sectionId=99999999, cleared=True)])
        self.assertEqual(self.editor.profile, before)


if __name__ == "__main__":
    unittest.main()
