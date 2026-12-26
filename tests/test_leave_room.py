import queue
import unittest

from server import app as app_mod


class TestHostLeaves(unittest.TestCase):
    def setUp(self):
        _, created = app_mod.handle_action({"type": "create_room", "gameId": "great-minds", "clientId": "leave-host"})
        self.code = created["code"]
        app_mod.handle_action({"type": "join_room", "code": self.code, "clientId": "leave-p1", "name": "Bela"})
        # Both still have an open stream: the host's one closes only some time after leaving.
        app_mod.subscribers[self.code] = [("leave-host", queue.Queue()), ("leave-p1", queue.Queue())]

    def tearDown(self):
        app_mod.subscribers.pop(self.code, None)
        app_mod.rooms.pop(self.code, None)

    def test_another_player_becomes_host_at_once(self):
        app_mod.handle_action({"type": "leave_room", "code": self.code, "clientId": "leave-host"})
        self.assertEqual(app_mod.rooms[self.code]["hostId"], "leave-p1")

    def test_a_player_becomes_host_before_a_screen_or_someone_who_left(self):
        others = [(f"leave-screen{i}", queue.Queue()) for i in range(20)]
        app_mod.subscribers[self.code][1:1] = others
        app_mod.handle_action({"type": "join_room", "code": self.code, "clientId": "leave-p2", "name": "Chen"})
        app_mod.subscribers[self.code].append(("leave-p2", queue.Queue()))
        app_mod.handle_action({"type": "leave_room", "code": self.code, "clientId": "leave-p1"})
        app_mod.handle_action({"type": "leave_room", "code": self.code, "clientId": "leave-host"})
        self.assertEqual(app_mod.rooms[self.code]["hostId"], "leave-p2")

    def test_a_screen_becomes_host_when_no_player_is_left(self):
        app_mod.handle_action({"type": "leave_room", "code": self.code, "clientId": "leave-p1"})
        app_mod.subscribers[self.code] = [("leave-host", queue.Queue()), ("leave-screen", queue.Queue())]
        app_mod.handle_action({"type": "leave_room", "code": self.code, "clientId": "leave-host"})
        self.assertEqual(app_mod.rooms[self.code]["hostId"], "leave-screen")

    def test_host_stays_when_a_player_leaves(self):
        app_mod.handle_action({"type": "leave_room", "code": self.code, "clientId": "leave-p1"})
        self.assertEqual(app_mod.rooms[self.code]["hostId"], "leave-host")


if __name__ == "__main__":
    unittest.main()
