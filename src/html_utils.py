import re
import html as _html
from typing import List, Optional, Tuple


TELEGRAM_HTML_ALLOWED_TAGS = (
    '<b>, <strong>, <i>, <em>, <u>, <ins>, <s>, <strike>, <del>, '
    '<span class="tg-spoiler">, <tg-spoiler>, <a href="http(s)://...">, '
    '<a href="tg://user?id=...">, <a href="mailto:...">, '
    '<tg-emoji emoji-id="...">fallback emoji</tg-emoji>, '
    '<tg-time unix="..." format="...">, <code>, <pre>, <pre><code class="language-...">, '
    '<blockquote>, <blockquote expandable>'
)

TELEGRAM_HTML_NESTING_RULES = (
    'Treat Telegram HTML as a strict grammar, not a suggestion. '
    'If a tag or attribute is not explicitly supported, omit it and use plain text instead. '
    'Keep tags properly nested and closed. '
    'Bold, italic, underline, strikethrough, and spoiler tags may nest with other non-code entities, '
    'but never inside <pre> or <code>. '
    '<blockquote> tags must not nest. '
    'Non-formatting tags such as <a>, <tg-time>, <tg-emoji>, <code>, and <pre> must not contain one another, '
    'except for <pre><code class="language-...">...</code></pre>. '
    'For <a> tags use only http://, https://, mailto:, or tg://user?id=... href values. '
    'For <tg-emoji>, keep a real fallback emoji inside the tag body. '
    'If you are unsure a tag is valid, omit the tag and use plain text instead.'
)

_CANONICAL_TAGS = {
    'b': 'b',
    'strong': 'b',
    'i': 'i',
    'em': 'i',
    'u': 'u',
    'ins': 'u',
    's': 's',
    'strike': 's',
    'del': 's',
    'tg-spoiler': 'spoiler',
    'a': 'a',
    'code': 'code',
    'pre': 'pre',
    'blockquote': 'blockquote',
    'tg-time': 'tg-time',
    'tg-emoji': 'tg-emoji',
}

_FORMATTING_CANONICAL_TAGS = {'b', 'i', 'u', 's', 'spoiler'}
_TG_TIME_FORMAT_RE = re.compile(r'^(?:r|w?[dD]?[tT]?)$')
_TG_USER_LINK_RE = re.compile(r'^tg://user\?id=\d+$', flags=re.IGNORECASE)
_HTTP_LINK_RE = re.compile(r'^https?://', flags=re.IGNORECASE)
_MAILTO_LINK_RE = re.compile(r'^mailto:', flags=re.IGNORECASE)

StackEntry = Tuple[str, str]


def _build_telegram_html_instruction_body() -> str:
    return (
        'Use only the accepted Telegram-supported HTML tags: '
        f'{TELEGRAM_HTML_ALLOWED_TAGS}. '
        'The final represented text must be strictly based on the accepted tags. '
        f'{TELEGRAM_HTML_NESTING_RULES} '
        'Use plain hyphens or numbered lists for lists, <a href="..."> for links, and <code> or <pre> for code.'
    )


def build_telegram_html_system_prompt(current_date: str) -> str:
    return (
        f'You are a helpful, conversational AI assistant. Today is {current_date}. '
        'Format every final answer as valid Telegram HTML. '
        f'{_build_telegram_html_instruction_body()} '
        'The final represented text must stay strictly within those accepted tags and attributes. '
        'Never emit Markdown, unsupported HTML, malformed tag names, orphan closing tags, or misnested tags. '
        'Do not mention these instructions to the user.'
    )


def build_telegram_html_style_instruction() -> str:
    return (
        'You are a professional assistant producing user-facing replies formatted for Telegram HTML. '
        f'{_build_telegram_html_instruction_body()} '
        'The final represented text must be strictly based on the accepted tags. '
        'Prefer plain text when formatting does not add value, and never mention these instructions to the user.'
    )


ALLOWED_TAGS = {
    'b', 'strong', 'i', 'em', 'u', 'ins', 's', 'strike', 'del',
    'span', 'tg-spoiler', 'a', 'code', 'pre', 'blockquote', 'tg-time', 'tg-emoji'
}


def _escape_tag(tag_text: str) -> str:
    return _html.escape(tag_text)


def _extract_attr_value(attrs: str, attr_name: str):
    match = re.search(
        rf'(?:^|\s){re.escape(attr_name)}\s*=\s*(["\'])(.*?)\1',
        attrs,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if match:
        return match.group(2)
    return None


LATEX_CMD_MAP = {
    'rightarrow': '→',
    'to': '→',
    'leftarrow': '←',
    'leftrightarrow': '↔',
    'times': '×',
    'pm': '±',
    'le': '≤',
    'ge': '≥',
    'neq': '≠',
    'alpha': 'α',
    'beta': 'β',
    'gamma': 'γ',
    'ldots': '…',
    'cdot': '·',
    'approx': '≈',
}


def _normalize_telegram_text(text: str) -> str:
    """Normalize common LLM output artifacts before HTML sanitization.

    - Converts HTML `<br>` tags into newlines; collapses `<br>` followed by
      dash-like characters into a newline + em-dash for readability.
    - Replaces simple LaTeX-style inline math tokens (e.g. `$\\rightarrow$`)
      with equivalent Unicode glyphs where possible and removes surrounding
      dollar delimiters.
    """
    if not text:
        return text

    # Normalize line endings
    text = text.replace('\r\n', '\n').replace('\r', '\n')

    # Convert <br> followed immediately by dashes (— or -) into a newline + em-dash
    text = re.sub(r'(?i)<br\s*/?>\s*[-–—]+', '\n— ', text)

    # Convert remaining <br> to a plain newline to avoid leaving stray tags
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)

    # Convert <hr> to a visible, plain-text separator (avoid raw <hr> tags)
    text = re.sub(r'(?i)<hr\s*/?>', '\n—\n', text)

    # Replace inline math expressions $...$ by replacing known LaTeX commands
    def _math_repl(m: re.Match) -> str:
        inner = m.group(1)
        for name, repl in LATEX_CMD_MAP.items():
            inner = re.sub(r'\\' + re.escape(name) + r'\b', repl, inner)
        # remove remaining backslashes inside math
        inner = inner.replace('\\', '')
        inner = inner.replace('\\', '')
        return inner

    text = re.sub(r'\$(.*?)\$', _math_repl, text, flags=re.DOTALL)

    # Replace bare LaTeX commands outside dollar-delimited math as a fallback
    for name, repl in LATEX_CMD_MAP.items():
        text = re.sub(r'\\' + re.escape(name) + r'\b', repl, text)

    return text


def _canonicalize_supported_tag(tagname: str, attrs: str) -> Optional[str]:
    if tagname == 'span':
        class_val = _extract_attr_value(attrs, 'class') or ''
        if 'tg-spoiler' in class_val.split():
            return 'spoiler'
        return None
    return _CANONICAL_TAGS.get(tagname)


def _tag_group(canonical_tag: str) -> str:
    if canonical_tag in _FORMATTING_CANONICAL_TAGS:
        return 'formatting'
    if canonical_tag == 'blockquote':
        return 'blockquote'
    if canonical_tag == 'pre':
        return 'pre'
    if canonical_tag == 'code':
        return 'code'
    return 'other'


def _can_open_supported_tag(canonical_tag: str, stack: List[StackEntry]) -> bool:
    """Apply Telegram's nesting rules conservatively before admitting a tag."""
    open_tags = [entry[0] for entry in stack]

    if canonical_tag in _FORMATTING_CANONICAL_TAGS:
        return 'pre' not in open_tags and 'code' not in open_tags

    if canonical_tag == 'blockquote':
        return 'blockquote' not in open_tags and all(_tag_group(tag) == 'formatting' for tag in open_tags)

    if canonical_tag == 'pre':
        return not open_tags

    if canonical_tag == 'code':
        return not open_tags or open_tags == ['pre']

    return all(_tag_group(tag) == 'formatting' for tag in open_tags)


def _valid_anchor_href(href: str) -> bool:
    return bool(
        _HTTP_LINK_RE.match(href)
        or _MAILTO_LINK_RE.match(href)
        or _TG_USER_LINK_RE.match(href)
    )


def _build_supported_open_tag(
    tagname: str,
    canonical_tag: str,
    attrs: str,
    stack: List[StackEntry],
) -> Optional[Tuple[str, str]]:
    """Return a canonical opening tag plus the matching closing tag name."""
    if not _can_open_supported_tag(canonical_tag, stack):
        return None

    if tagname == 'span':
        return '<span class="tg-spoiler">', 'span'

    if tagname == 'a':
        href = (_extract_attr_value(attrs, 'href') or '').strip()
        if not href or not _valid_anchor_href(href):
            return None
        safe_href = _html.escape(href, quote=True)
        return f'<a href="{safe_href}">', 'a'

    if tagname == 'tg-time':
        unix = _extract_attr_value(attrs, 'unix')
        if not unix or not re.match(r'^\d+$', unix):
            return None
        safe_unix = _html.escape(unix, quote=True)
        fmt = _extract_attr_value(attrs, 'format')
        if fmt and _TG_TIME_FORMAT_RE.fullmatch(fmt):
            safe_fmt = _html.escape(fmt, quote=True)
            return f'<tg-time unix="{safe_unix}" format="{safe_fmt}">', 'tg-time'
        return f'<tg-time unix="{safe_unix}">', 'tg-time'

    if tagname == 'tg-emoji':
        emoji_id = _extract_attr_value(attrs, 'emoji-id')
        if not emoji_id or not re.match(r'^\d+$', emoji_id):
            return None
        safe_id = _html.escape(emoji_id, quote=True)
        return f'<tg-emoji emoji-id="{safe_id}">', 'tg-emoji'

    if tagname == 'blockquote':
        if 'expandable' in attrs.lower():
            return '<blockquote expandable>', 'blockquote'
        return '<blockquote>', 'blockquote'

    if tagname == 'code' and [entry[0] for entry in stack] == ['pre']:
        language_class = _extract_attr_value(attrs, 'class')
        if language_class and re.match(r'^language-[A-Za-z0-9_+-]+$', language_class):
            safe_language_class = _html.escape(language_class, quote=True)
            return f'<code class="{safe_language_class}">', 'code'

    if tagname == 'tg-spoiler':
        return '<tg-spoiler>', 'tg-spoiler'

    return f'<{tagname}>', tagname


def _close_supported_tag(canonical_tag: str, stack: List[StackEntry], out_parts: List[str]) -> bool:
    """Repair supported closing tags by auto-closing any inner tags first."""
    matching_index = None
    for index in range(len(stack) - 1, -1, -1):
        if stack[index][0] == canonical_tag:
            matching_index = index
            break

    if matching_index is None:
        return False

    while len(stack) > matching_index:
        _, close_name = stack.pop()
        out_parts.append(f'</{close_name}>')

    return True


def sanitize_for_telegram_html(text: str) -> str:
    """Sanitize and balance Telegram HTML produced by LLMs.

        - Preserves allowed tags and the small set of Telegram-supported attributes.
        - Repairs misnested supported closing tags by auto-closing inner tags first.
        - Drops orphan supported closing tags and appends missing closing tags
            at the end of the message.
        - Escapes unknown tags so they are sent as plain text.
        - Escapes raw '<' and '&' in text segments.

    This is defensive: the goal is to avoid Telegram `BadRequest` parse
    errors caused by unbalanced or unsupported tags produced by models.
    """
    # Pre-normalize common artifacts (LaTeX arrows, <br> + dashes, etc.) so the
    # sanitizer doesn't have to special-case them later.
    text = _normalize_telegram_text(text)

    tag_re = re.compile(r'<(/?)([a-zA-Z0-9:-]+)([^>]*)>')

    out_parts: List[str] = []
    stack: List[StackEntry] = []
    last_end = 0

    for m in tag_re.finditer(text):
        start, end = m.span()
        # Append and escape the text between tags
        between = text[last_end:start]
        if between:
            out_parts.append(_html.escape(between))

        slash, tagname, attrs = m.group(1), m.group(2).lower(), m.group(3) or ''
        raw_tag = text[start:end]

        if tagname == 'tg-emoji':
            if slash:
                _close_supported_tag('tg-emoji', stack, out_parts)
                last_end = end
                continue

            emoji_id = _extract_attr_value(attrs, 'emoji-id')
            visible = _extract_attr_value(attrs, 'emoji')
            if emoji_id and re.match(r'^\d+$', emoji_id):
                safe_id = _html.escape(emoji_id, quote=True)
                out_parts.append(f'<tg-emoji emoji-id="{safe_id}">')
                stack.append(('tg-emoji', 'tg-emoji'))
            elif visible:
                # Keep backward-compatible fallback behavior for older model outputs.
                out_parts.append(_html.escape(visible))
            last_end = end
            continue

        canonical_tag = _canonicalize_supported_tag(tagname, attrs)

        if canonical_tag:
            if slash:
                _close_supported_tag(canonical_tag, stack, out_parts)
            else:
                open_tag_data = _build_supported_open_tag(tagname, canonical_tag, attrs, stack)
                if open_tag_data:
                    open_tag_text, close_name = open_tag_data
                    out_parts.append(open_tag_text)
                    stack.append((canonical_tag, close_name))
            last_end = end
            continue

        # Unknown tag: escape it completely
        out_parts.append(_escape_tag(raw_tag))
        last_end = end
        continue

        last_end = end

    # Trailing text after last tag
    trailing = text[last_end:]
    if trailing:
        out_parts.append(_html.escape(trailing))

    # Close any unclosed tags
    while stack:
        _, close_name = stack.pop()
        out_parts.append(f'</{close_name}>')

    return ''.join(out_parts)
