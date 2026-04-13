import unittest
from src.html_utils import sanitize_for_telegram_html


class TestHtmlUtils(unittest.TestCase):
    def test_closes_unmatched_tg_spoiler(self):
        inp = "Here is a spoiler: <tg-spoiler>secret text"
        out = sanitize_for_telegram_html(inp)
        # should now contain a closing tag for tg-spoiler
        self.assertIn('</tg-spoiler>', out)

    def test_escapes_unknown_tags(self):
        inp = "Text with <unknown>bad</unknown> tag"
        out = sanitize_for_telegram_html(inp)
        self.assertNotIn('<unknown>', out)
        self.assertIn('&lt;unknown&gt;', out)

    def test_unmatched_closing_escaped(self):
        inp = "Bad close </tg-spoiler> here"
        out = sanitize_for_telegram_html(inp)
        self.assertIn('&lt;/tg-spoiler&gt;', out)


if __name__ == '__main__':
    unittest.main()
