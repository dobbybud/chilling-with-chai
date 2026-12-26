"""The stylesheet only keeps rules for screens that still exist."""

import pathlib
import re
import unittest

STYLES = pathlib.Path(__file__).resolve().parent.parent / "public" / "styles.css"


class TestStyles(unittest.TestCase):
    def test_creator_studio_rules_are_gone(self):
        css = STYLES.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\.(?:studio|cs|proposal)-[\w-]+", css), [])
        self.assertEqual(css.count("{"), css.count("}"))


if __name__ == "__main__":
    unittest.main()
