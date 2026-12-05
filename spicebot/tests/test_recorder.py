import json
import unittest

from tools.recorder import GameTracker, filter_bot_lines, game_folder_name


def st(phase, tick=0, name="g1", map_id=1, owners=None):
    owners = owners or {}
    return {"gameName": name, "mapId": map_id, "phase": phase, "tick": tick,
            "stores": [{"id": i, "owner": owners.get(i)} for i in (1, 2, 3)]}


class GameTrackerTest(unittest.TestCase):
    def test_first_state_opens_game(self):
        t = GameTracker()
        self.assertEqual(t.update(st("LOBBY"), 0.0), ["new_game", "snapshot"])

    def test_identical_state_no_action(self):
        t = GameTracker()
        t.update(st("LOBBY"), 0.0)
        self.assertEqual(t.update(st("LOBBY"), 1.0), [])

    def test_phase_change_snapshot(self):
        t = GameTracker()
        t.update(st("LOBBY"), 0.0)
        self.assertEqual(t.update(st("AUCTION"), 1.0), ["snapshot"])

    def test_owner_change_in_auction_snapshot(self):
        t = GameTracker()
        t.update(st("AUCTION"), 0.0)
        self.assertEqual(t.update(st("AUCTION", owners={1: "x"}), 1.0), ["snapshot"])

    def test_new_tick_snapshot(self):
        t = GameTracker()
        t.update(st("PLAYING", 3), 0.0)
        self.assertEqual(t.update(st("PLAYING", 4), 1.0), ["snapshot"])

    def test_finished_once(self):
        t = GameTracker()
        t.update(st("PLAYING", 9), 0.0)
        self.assertEqual(t.update(st("FINISHED", 10), 1.0), ["snapshot", "finished"])
        self.assertEqual(t.update(st("FINISHED", 10), 2.0), [])

    def test_new_game_on_name_change(self):
        t = GameTracker()
        t.update(st("FINISHED", 10), 0.0)
        self.assertEqual(t.update(st("LOBBY", 0, name="g2"), 1.0), ["new_game", "snapshot"])

    def test_new_game_on_lobby_after_finished_same_name(self):
        t = GameTracker()
        t.update(st("PLAYING", 9), 0.0)
        t.update(st("FINISHED", 10), 1.0)
        self.assertEqual(t.update(st("LOBBY", 0), 2.0), ["new_game", "snapshot"])

    def test_new_game_on_lobby_after_cancelled_game(self):
        t = GameTracker()
        t.update(st("PLAYING", 5), 0.0)
        self.assertEqual(t.update(st("LOBBY", 0), 1.0), ["new_game", "snapshot"])

    def test_started_mid_game_flag(self):
        t = GameTracker()
        t.update(st("PLAYING", 40), 0.0)
        self.assertTrue(t.joined_mid_game)
        t2 = GameTracker()
        t2.update(st("LOBBY"), 0.0)
        self.assertFalse(t2.joined_mid_game)


class UnnamedStateTest(unittest.TestCase):
    def test_idle_server_opens_nothing(self):
        t = GameTracker()
        self.assertEqual(t.update(st("LOBBY", name=None), 0.0), [])

    def test_finished_without_name_closes_current_game(self):
        t = GameTracker()
        t.update(st("PLAYING", 29, name="local-1"), 0.0)
        self.assertEqual(t.update(st("FINISHED", 30, name=None), 1.0), ["snapshot", "finished"])

    def test_next_named_game_after_unnamed_finish(self):
        t = GameTracker()
        t.update(st("PLAYING", 29, name="local-1"), 0.0)
        t.update(st("FINISHED", 30, name=None), 1.0)
        self.assertEqual(t.update(st("LOBBY", 0, name="local-2"), 2.0), ["new_game", "snapshot"])


class FilterBotLinesTest(unittest.TestCase):
    def test_keeps_only_window_and_skips_invalid(self):
        lines = [json.dumps({"t": 5.0, "kind": "a"}), "not json", json.dumps({"t": 15.0, "kind": "b"}),
                 json.dumps({"kind": "no t"}), json.dumps({"t": 25.0, "kind": "c"})]
        out = filter_bot_lines(lines, 10.0, 20.0)
        self.assertEqual([json.loads(x)["kind"] for x in out], ["b"])


class FolderNameTest(unittest.TestCase):
    def test_name_is_safe(self):
        name = game_folder_name(0.0, "Runda 1/final")
        self.assertTrue(name.endswith("_Runda_1_final"))
        self.assertNotIn("/", name)
        self.assertTrue(game_folder_name(0.0, None).endswith("_game"))


if __name__ == "__main__":
    unittest.main()
