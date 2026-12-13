import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from utils import Season, draw_recipients, load_state, save_state


class DrawTests(unittest.TestCase):
    participants = ("first_friend", "second_friend", "third_friend", "fourth_friend")

    def test_draw_forms_one_ring_and_respects_exclusions(self):
        first, second, *_ = self.participants
        forbidden = frozenset((first, second))
        season = Season(2027, ZoneInfo("UTC"), self.participants, frozenset((forbidden,)))

        for _ in range(20):
            state = draw_recipients(season)
            sender = first
            visited = set()
            for _ in self.participants:
                visited.add(sender)
                recipient = state[sender]["recipient"]
                self.assertNotEqual(frozenset((sender, recipient)), forbidden)
                sender = recipient
            self.assertEqual(sender, first)
            self.assertEqual(visited, set(self.participants))

    def test_draw_reports_impossible_exclusions(self):
        first, second, third, fourth = self.participants
        exceptions = frozenset(
            frozenset((sender, recipient))
            for sender in (first, second)
            for recipient in (third, fourth)
        )
        season = Season(2027, ZoneInfo("UTC"), self.participants, exceptions)

        with self.assertRaisesRegex(ValueError, "жеребьёвка невозможна"):
            draw_recipients(season)


class StorageTests(unittest.TestCase):
    season = Season(2027, ZoneInfo("UTC"), ("first_friend", "second_friend"), frozenset())

    def test_running_draw_again_preserves_wishes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "2027.json"
            state = draw_recipients(self.season)
            save_state(path, state, create=True)
            state["first_friend"]["gift"] = "Книга"
            save_state(path, state)

            with self.assertRaises(FileExistsError):
                save_state(path, draw_recipients(self.season), create=True)

            with patch.object(Season, "state_path", path):
                self.assertEqual(load_state(self.season), state)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_old_draw_keeps_wishes_and_normalizes_usernames(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "2027.json"
            legacy_state = {
                "First_Friend": {"recipient": "Second_Friend", "gift": "Книга"},
                "Second_Friend": {"recipient": "First_Friend"},
            }
            save_state(path, legacy_state, create=True)

            with patch.object(Season, "state_path", path):
                state = load_state(self.season)
            self.assertEqual(state["first_friend"], {"recipient": "second_friend", "gift": "Книга"})

    def test_load_rejects_broken_ring(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "2027.json"
            state = {
                "first_friend": {"recipient": "first_friend"},
                "second_friend": {"recipient": "second_friend"},
            }
            save_state(path, state, create=True)

            with patch.object(Season, "state_path", path):
                with self.assertRaisesRegex(ValueError, "один круг"):
                    load_state(self.season)
