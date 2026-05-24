import unittest
from src.html_utils import (
    build_telegram_html_style_instruction,
    build_telegram_html_system_prompt,
    sanitize_for_telegram_html,
)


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

    def test_unmatched_closing_supported_tag_is_dropped(self):
        inp = "Bad close </tg-spoiler> here"
        out = sanitize_for_telegram_html(inp)
        self.assertNotIn('</tg-spoiler>', out)
        self.assertNotIn('&lt;/tg-spoiler&gt;', out)

    def test_malformed_tag_from_ticket_is_escaped(self):
        inp = "<b>Text</b> and <i-fail-safe closed</i>"
        out = sanitize_for_telegram_html(inp)
        self.assertIn('&lt;i-fail-safe closed&lt;/i&gt;', out)
        self.assertNotIn('<i-fail-safe closed</i>', out)

    def test_prompt_helpers_reference_supported_tags(self):
        system_prompt = build_telegram_html_system_prompt("Monday, May 03, 2026")
        style_prompt = build_telegram_html_style_instruction()

        for prompt in (system_prompt, style_prompt):
            self.assertIn('strictly based on the accepted tags', prompt)
            self.assertIn('Treat Telegram HTML as a strict grammar', prompt)
            self.assertIn('<blockquote expandable>', prompt)
            self.assertIn('<tg-spoiler>', prompt)
            self.assertIn('tg://user?id=', prompt)
            # Telegram docs include a custom emoji tag; prompts should
            # reference that tag as part of the allowlist (sanitizer may
            # still drop invalid emoji IDs at send time).
            self.assertIn('<tg-emoji', prompt)

    def test_tg_emoji_tag_is_collapsed_to_plain_emoji(self):
        inp = 'سلام دوست من! <tg-emoji emoji="😊">'
        out = sanitize_for_telegram_html(inp)
        self.assertIn('😊', out)
        self.assertNotIn('<tg-emoji', out)

    def test_br_dash_sequence_normalized(self):
        inp = 'اولین خط<br>— ادامه متن'
        out = sanitize_for_telegram_html(inp)
        # Expect newline + em-dash normalization and no literal <br> left
        self.assertIn('\n— ', out)
        self.assertNotIn('&lt;br&gt;', out)

    def test_latex_arrow_replaced(self):
        inp = 'گودل $\\rightarrow$ فیزیک'
        out = sanitize_for_telegram_html(inp)
        self.assertIn('→', out)
        # Dollar signs should be removed by normalization
        self.assertNotIn('$', out)

    def test_hr_converted_to_separator(self):
        inp = 'اولین بخش<hr>دومین بخش'
        out = sanitize_for_telegram_html(inp)
        self.assertIn('\n—\n', out)
        self.assertNotIn('<hr', out)

    def test_unmatched_generic_closing_tag_escaped(self):
        inp = 'متن قبل </b> متن بعد'
        out = sanitize_for_telegram_html(inp)
        self.assertNotIn('&lt;/b&gt;', out)
        self.assertNotIn('</b>', out)

    def test_invalid_link_href_is_stripped(self):
        inp = 'بازدید کنید: <a href="javascript:alert(1)">here</a>'
        out = sanitize_for_telegram_html(inp)
        self.assertNotIn('<a href="javascript:alert(1)"', out)
        self.assertNotIn('&lt;a href', out)
        self.assertIn('here', out)

    def test_misnested_supported_tags_are_repaired(self):
        inp = 'A <b>bold <i>italics</b> tail</i>'
        out = sanitize_for_telegram_html(inp)
        self.assertEqual(out, 'A <b>bold <i>italics</i></b> tail')

    def test_ticket_orphan_bold_close_is_dropped(self):
        inp = (
            'یکی از جدیدترین موضوعات در CyberInsider</b> '
            'در مورد «بهره\u200cبرداری» است.'
        )
        out = sanitize_for_telegram_html(inp)
        self.assertIn('CyberInsider', out)
        self.assertNotIn('</b>', out)
        self.assertNotIn('&lt;/b&gt;', out)

    def test_valid_tg_user_link_is_preserved(self):
        inp = '<a href="tg://user?id=123456789">Inline mention</a>'
        out = sanitize_for_telegram_html(inp)
        self.assertEqual(out, inp)

    def test_pre_code_language_class_is_preserved(self):
        inp = '<pre><code class="language-python">print(1)</code></pre>'
        out = sanitize_for_telegram_html(inp)
        self.assertEqual(out, inp)


if __name__ == '__main__':
    unittest.main()
