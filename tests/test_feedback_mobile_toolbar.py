"""The Open Requests search, sort and refresh row fits a phone screen (issue #226)."""

import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "public" / "feedback.css").read_text(encoding="utf-8")


class TestFeedbackMobileToolbar(unittest.TestCase):
    def test_sort_menu_is_not_stretched_to_full_width(self):
        # phone.css loads later and gives .text-input width:100%, so one class is not enough here.
        self.assertIn(".fb-board-search-row .fb-sort-select {\n  width: auto;\n}", CSS)

    def test_search_takes_its_own_row_on_phones(self):
        phone = CSS.split("@media (max-width: 440px) {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("flex-wrap: wrap;", phone)
        self.assertIn("flex-basis: 100%;", phone)


if __name__ == "__main__":
    unittest.main()
