import unittest
from pathlib import Path

PUBLIC = Path(__file__).resolve().parent.parent / "public"


class HostNextBarTests(unittest.TestCase):
    def test_result_screens_mark_the_hosts_button_only(self):
        for name, count in (
            ("room.js", 3),
            ("most-likely.js", 1),
            ("mind-dial.js", 1),
            ("starshot-view.js", 1),
            ("imposter.js", 1),
        ):
            source = (PUBLIC / name).read_text(encoding="utf-8")
            self.assertEqual(source.count('${room.isHost ? " host-next" : ""}'), count, name)

    def test_phone_styles_pin_the_button_and_leave_room_under_the_page(self):
        css = (PUBLIC / "phone.css").read_text(encoding="utf-8")
        self.assertIn(".view-root:has(.host-next)", css)
        rule = css.split("\n  .host-next {", 1)[1].split("}", 1)[0]
        self.assertIn("position: fixed", rule)


if __name__ == "__main__":
    unittest.main()
