import re
import html as _html
from typing import List


ALLOWED_TAGS = {
    'b', 'strong', 'i', 'em', 'u', 'ins', 's', 'strike', 'del',
    'span', 'tg-spoiler', 'a', 'code', 'pre', 'blockquote', 'tg-time', 'tg-emoji'
}


def _escape_tag(tag_text: str) -> str:
    return _html.escape(tag_text)


def sanitize_for_telegram_html(text: str) -> str:
    """Sanitize and balance Telegram HTML produced by LLMs.

    - Preserves allowed tags and their attributes.
    - Escapes unknown tags so they are sent as plain text.
    - Ensures opening tags have matching closing tags; appends missing
      closing tags at the end of the message.
    - Escapes raw '<' and '&' in text segments.

    This is defensive: the goal is to avoid Telegram `BadRequest` parse
    errors caused by unbalanced or unsupported tags produced by models.
    """
    tag_re = re.compile(r'<(/?)([a-zA-Z0-9:-]+)([^>]*)>')

    out_parts: List[str] = []
    stack: List[str] = []
    last_end = 0

    for m in tag_re.finditer(text):
        start, end = m.span()
        # Append and escape the text between tags
        between = text[last_end:start]
        if between:
            out_parts.append(_html.escape(between))

        slash, tagname, attrs = m.group(1), m.group(2).lower(), m.group(3) or ''
        raw_tag = text[start:end]

        # Allow span only when it is used as spoiler class
        if tagname == 'span':
            if 'tg-spoiler' not in attrs:
                out_parts.append(_escape_tag(raw_tag))
                last_end = end
                continue

        if tagname not in ALLOWED_TAGS:
            # Escape unknown tags
            out_parts.append(_escape_tag(raw_tag))
            last_end = end
            continue

        if slash:  # closing tag
            if stack and stack[-1] == tagname:
                stack.pop()
                out_parts.append(raw_tag)
            else:
                # Unmatched closing tag — escape it to avoid parse errors
                out_parts.append(_escape_tag(raw_tag))
        else:  # opening tag
            # Accept tag and push onto stack (we assume non-self-closing)
            stack.append(tagname)
            out_parts.append(raw_tag)

        last_end = end

    # Trailing text after last tag
    trailing = text[last_end:]
    if trailing:
        out_parts.append(_html.escape(trailing))

    # Close any unclosed tags
    while stack:
        tn = stack.pop()
        out_parts.append(f'</{tn}>')

    return ''.join(out_parts)
