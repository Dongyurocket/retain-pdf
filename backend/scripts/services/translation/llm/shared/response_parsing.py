from __future__ import annotations

import json
import re

from services.pipeline_shared.direct_typst_math import is_currency_dollar


_JSON_KEY_PREFIX_RE = re.compile(r'^\s*"translations"\s*:', re.DOTALL)
_TAGGED_ITEM_BLOCK_RE = re.compile(
    r"<<<ITEM\s+item_id=(?P<item_id>[^\s>]+)(?:\s+decision=(?P<decision>[A-Za-z_-]+))?\s*>>>\s*"
    r"(?P<content>.*?)"
    r"\s*<<<END>>>",
    re.DOTALL,
)
_PROTOCOL_SHELL_HINT_RE = re.compile(
    r'(?:'
    r'["“]translated_text["”]\s*[:：]'
    r'|["“]translations["”]\s*[:：]'
    r'|["“]item_id["”]\s*[:：]'
    r'|["“]decision["”]\s*[:：]'
    r'|```(?:json)?\b'
    r'|<<<ITEM\b'
    r'|<<<END>>>'
    r')',
    re.IGNORECASE,
)


_HEX4_RE = re.compile(r"^[0-9a-fA-F]{4}")
_ASCII_WORD_PREFIX_RE = re.compile(r"^([A-Za-z]+)")
_DIGIT_LATEX_OPEN_RE = re.compile(r"^\d(?:[\d,]*\d)?(?:\.\d+)?\\")
_PROSE_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_LATEX_CMD_TOKEN_RE = re.compile(r"\\[A-Za-z]+")
_LATEX_R_MATH_COMMANDS = frozenset(
    {
        "rangle",
        "rbrace",
        "rbrack",
        "rcases",
        "rceil",
        "ref",
        "rfloor",
        "rgroup",
        "rhd",
        "rho",
        "right",
        "rightarrow",
        "rightarrowtail",
        "rightharpoondown",
        "rightharpoonup",
        "rightleftarrows",
        "rightleftharpoons",
        "rightrightarrows",
        "rightsquigarrow",
        "rightthreetimes",
        "risingdotseq",
        "rlap",
        "rm",
        "rmoustache",
        "root",
        "rtimes",
        "rule",
        "rvert",
    }
)
_LATEX_T_COMMANDS = frozenset(
    {
        "tab",
        "tag",
        "tan",
        "tanh",
        "tau",
        "tbinom",
        "tensor",
        "text",
        "textbf",
        "textit",
        "textrm",
        "textsc",
        "textsf",
        "textstyle",
        "texttt",
        "textup",
        "tfrac",
        "therefore",
        "theta",
        "thickapprox",
        "thicksim",
        "thinspace",
        "tilde",
        "times",
        "tiny",
        "to",
        "top",
        "trans",
        "triangle",
        "triangledown",
        "triangleleft",
        "triangleq",
        "triangleright",
        "tt",
        "twoheadleftarrow",
        "twoheadrightarrow",
    }
)
_LATEX_N_MATH_COMMANDS = frozenset(
    {
        "nabla",
        "napprox",
        "natural",
        "ncong",
        "ne",
        "neg",
        "neq",
        "newline",
        "ngeq",
        "ngtr",
        "ni",
        "nleftarrow",
        "nleq",
        "nless",
        "nmid",
        "noindent",
        "nonumber",
        "norm",
        "not",
        "notin",
        "nparallel",
        "nrightarrow",
        "nsim",
        "nsubseteq",
        "nsupseteq",
        "nu",
    }
)
_LATEX_N_UNAMBIGUOUS_COMMANDS = frozenset(
    {
        "nabla",
        "napprox",
        "ncong",
        "neq",
        "ngeq",
        "ngtr",
        "nleftarrow",
        "nleq",
        "nless",
        "nmid",
        "noindent",
        "nonumber",
        "notin",
        "nparallel",
        "nrightarrow",
        "nsim",
        "nsubseteq",
        "nsupseteq",
    }
)
_UNEXPECTED_CONTROL_CHAR_RE = re.compile(r"[\x08\x0c]")


def _contains_unexpected_control_chars(value: object) -> bool:
    if isinstance(value, str):
        return bool(_UNEXPECTED_CONTROL_CHAR_RE.search(value))
    if isinstance(value, list):
        return any(_contains_unexpected_control_chars(item) for item in value)
    if isinstance(value, dict):
        return any(
            _contains_unexpected_control_chars(k) or _contains_unexpected_control_chars(v)
            for k, v in value.items()
        )
    return False


def _validate_and_return_json(candidate: str) -> str:
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        repaired = _escape_latex_backslashes(candidate)
        parsed_repaired = json.loads(repaired)
        if _contains_unexpected_control_chars(parsed_repaired):
            raise ValueError("Model JSON response contains corrupted control characters from unescaped LaTeX backslashes.")
        return repaired

    repaired = _escape_latex_backslashes(candidate)
    if repaired != candidate:
        try:
            parsed_repaired = json.loads(repaired)
        except json.JSONDecodeError:
            parsed_repaired = None
        else:
            if not _contains_unexpected_control_chars(parsed_repaired):
                return repaired
    if _contains_unexpected_control_chars(parsed):
        raise ValueError("Model JSON response contains corrupted control characters from unescaped LaTeX backslashes.")
    return candidate


def extract_json_text(content: str) -> str:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    if not text.startswith("{") and re.match(r'^\s*["“]translations["”]\s*[:：]', text):
        repaired = _normalize_loose_json_text(text)
        return _validate_and_return_json(repaired)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        repaired = _normalize_loose_json_text(text)
        if repaired.startswith("{") and repaired.endswith("}"):
            return _validate_and_return_json(repaired)
        raise ValueError("Model response does not contain a JSON object.")
    candidate = text[start : end + 1]
    try:
        return _validate_and_return_json(candidate)
    except (json.JSONDecodeError, ValueError):
        escaped = _escape_latex_backslashes(candidate)
        try:
            parsed = json.loads(escaped)
            if not _contains_unexpected_control_chars(parsed):
                return escaped
        except json.JSONDecodeError:
            pass
        repaired = _normalize_loose_json_text(candidate)
        try:
            return _validate_and_return_json(repaired)
        except (json.JSONDecodeError, ValueError):
            escaped_repaired = _escape_latex_backslashes(repaired)
            try:
                parsed = json.loads(escaped_repaired)
                if not _contains_unexpected_control_chars(parsed):
                    return escaped_repaired
            except json.JSONDecodeError:
                pass
            raise ValueError("Model JSON response contains unrecoverable syntax or LaTeX escape corruption.")


def extract_single_item_translation_text(content: str, item_id: str) -> str:
    text = (content or "").strip()
    if not text:
        return ""

    tagged_matches = list(_TAGGED_ITEM_BLOCK_RE.finditer(text))
    if tagged_matches:
        for match in tagged_matches:
            if (match.group("item_id") or "").strip() == item_id:
                return (match.group("content") or "").strip()
        if len(tagged_matches) == 1:
            return (tagged_matches[0].group("content") or "").strip()

    try:
        payload = json.loads(extract_json_text(text))
    except Exception:
        if _PROTOCOL_SHELL_HINT_RE.search(text):
            raise
        return text

    if isinstance(payload, dict) and "translated_text" in payload:
        return unwrap_translation_shell(str(payload.get("translated_text", "") or "").strip(), item_id=item_id)

    translations = payload.get("translations", [])
    if not isinstance(translations, list):
        return text
    for item in translations:
        if str(item.get("item_id", "") or "").strip() == item_id:
            return unwrap_translation_shell(str(item.get("translated_text", "") or "").strip(), item_id=item_id)
    if len(translations) == 1:
        return unwrap_translation_shell(str(translations[0].get("translated_text", "") or "").strip(), item_id=item_id)
    return text


def unwrap_translation_shell(text: str, item_id: str = "") -> str:
    current = str(text or "").strip()
    for _ in range(3):
        if not current or "translated_text" not in current or "{" not in current:
            return current
        try:
            payload = json.loads(extract_json_text(current))
        except Exception:
            return current
        if isinstance(payload, dict):
            if "translated_text" in payload:
                next_text = str(payload.get("translated_text", "") or "").strip()
                if next_text == current:
                    return current
                current = next_text
                continue
            translations = payload.get("translations", [])
            if isinstance(translations, list):
                for item in translations:
                    if not isinstance(item, dict):
                        continue
                    if item_id and str(item.get("item_id", "") or "").strip() == item_id:
                        next_text = str(item.get("translated_text", "") or "").strip()
                        if next_text == current:
                            return current
                        current = next_text
                        break
                else:
                    if len(translations) != 1 or not isinstance(translations[0], dict):
                        return current
                    next_text = str(translations[0].get("translated_text", "") or "").strip()
                    if next_text == current:
                        return current
                    current = next_text
                continue
        return current
    return current


def _normalize_loose_json_text(text: str) -> str:
    normalized_chars: list[str] = []
    in_string = False
    smart_string = False
    smart_key = False
    escaped = False
    source = (text or "").strip()
    for index, char in enumerate(source):
        if in_string:
            normalized_chars.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
                smart_string = False
            elif smart_string and char in {"”", "’"}:
                following = source[index + 1 :].lstrip()
                key_close = smart_key and following.startswith((":", "："))
                value_close = following.startswith((",", "}", "]"))
                if key_close or value_close:
                    normalized_chars[-1] = '"'
                    in_string = False
                    smart_string = False
                    smart_key = False
            continue
        if char == '"':
            normalized_chars.append(char)
            in_string = True
            smart_string = False
            smart_key = False
        elif char in "“”„‟‘’‚‛":
            normalized_chars.append('"')
            in_string = True
            smart_string = char in "“„‟‘‚‛"
            previous = source[:index].rstrip()[-1:] or ""
            smart_key = previous in {"{", ","}
        elif char == "：":
            normalized_chars.append(":")
        else:
            normalized_chars.append(char)
    normalized = "".join(normalized_chars).strip()
    if _JSON_KEY_PREFIX_RE.match(normalized):
        normalized = "{" + normalized + "}"
    return normalized


def _is_escaped_at(text: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _is_known_latex_whitespace_escape(raw_str: str, backslash_pos: int) -> bool:
    if backslash_pos + 1 >= len(raw_str):
        return False
    nxt = raw_str[backslash_pos + 1]
    word_match = _ASCII_WORD_PREFIX_RE.match(raw_str[backslash_pos + 1 :])
    cmd_lower = word_match.group(1).lower() if word_match else ""
    if nxt == "n":
        return cmd_lower in _LATEX_N_MATH_COMMANDS
    if nxt == "r":
        return cmd_lower in _LATEX_R_MATH_COMMANDS
    if nxt == "t":
        return cmd_lower in _LATEX_T_COMMANDS
    return False


def _decode_json_string_for_math_scan(raw_str: str) -> tuple[str, dict[int, int]]:
    r"""Build a decoded view of a JSON string literal for currency/math delimiter analysis.

    Valid JSON escapes (`\\`, `\"`, `\/`, `\n`, `\r`, `\t`, `\uXXXX`) are decoded so
    `is_currency_dollar` sees real line breaks, tabs, and escaped `\$`. Unambiguous
    corrupted LaTeX escapes (`\b<letters>`, `\f<letters>`, or invalid JSON escapes) keep
    their leading backslash so digit-leading formulas like `$2\frac{1}{2}$` remain math.
    """
    decoded_chars: list[str] = []
    raw_to_dec: dict[int, int] = {}
    length = len(raw_str)
    pos = 0
    while pos < length:
        ch = raw_str[pos]
        if ch != "\\":
            raw_to_dec[pos] = len(decoded_chars)
            decoded_chars.append(ch)
            pos += 1
            continue
        if pos + 1 >= length:
            decoded_chars.append("\\")
            pos += 1
            continue
        nxt = raw_str[pos + 1]
        if nxt == "\\":
            decoded_chars.append("\\")
            pos += 2
        elif nxt == '"':
            decoded_chars.append('"')
            pos += 2
        elif nxt == "/":
            decoded_chars.append("/")
            pos += 2
        elif nxt == "n":
            decoded_chars.append("\n")
            pos += 2
        elif nxt == "r":
            decoded_chars.append("\r")
            pos += 2
        elif nxt == "t":
            decoded_chars.append("\t")
            pos += 2
        elif nxt == "u" and _HEX4_RE.match(raw_str[pos + 2 : pos + 6]):
            decoded_chars.append(chr(int(raw_str[pos + 2 : pos + 6], 16)))
            pos += 6
        elif nxt in {"b", "f"}:
            word_match = _ASCII_WORD_PREFIX_RE.match(raw_str[pos + 1 :])
            if word_match and len(word_match.group(1)) >= 2:
                decoded_chars.append("\\")
                decoded_chars.append(nxt)
            else:
                decoded_chars.append("\b" if nxt == "b" else "\f")
            pos += 2
        else:
            decoded_chars.append("\\")
            decoded_chars.append(nxt)
            pos += 2
    return "".join(decoded_chars), raw_to_dec


def _find_inline_math_close_in_json_string(
    raw_str: str,
    open_pos: int,
    decoded_text: str,
    raw_to_dec: dict[int, int],
) -> int:
    """Return the index of the closing `$` for an inline math span, or -1 if none."""
    length = len(raw_str)
    cursor = open_pos + 1
    while cursor < length:
        ch = raw_str[cursor]
        if ch == "\\":
            if cursor + 1 >= length:
                return -1
            nxt = raw_str[cursor + 1]
            if nxt in {"n", "r"} and not _is_known_latex_whitespace_escape(raw_str, cursor):
                return -1
            cursor += 2
            continue
        if ch in "\r\n":
            return -1
        if ch == "$":
            dec_pos = raw_to_dec.get(cursor, -1)
            if dec_pos >= 0 and _is_escaped_at(decoded_text, dec_pos):
                cursor += 1
                continue
            if cursor + 1 < length and raw_str[cursor + 1] == "$" and raw_str[cursor - 1].isspace():
                # Whitespace before `$$` indicates a display math opener, not an inline closer.
                cursor += 2
                continue
            if dec_pos >= 0 and is_currency_dollar(decoded_text, dec_pos):
                # Never pair an inline math opener with a currency amount like `$200`.
                cursor += 1
                continue
            if raw_str[open_pos + 1 : cursor].strip():
                return cursor
            return -1
        cursor += 1
    return -1


def _digit_currency_opens_corrupted_latex(
    raw_str: str,
    open_pos: int,
    decoded_text: str,
    raw_to_dec: dict[int, int],
) -> int:
    """Handle narrow digit-leading formulas with corrupted `\\t`/`\\r`/`\\n` commands (e.g. `$2\\theta$`)."""
    match = _DIGIT_LATEX_OPEN_RE.match(raw_str[open_pos + 1 :])
    if match is None:
        return -1
    bs_pos = open_pos + 1 + match.end() - 1
    if not _is_known_latex_whitespace_escape(raw_str, bs_pos):
        return -1
    word_match = _ASCII_WORD_PREFIX_RE.match(raw_str[bs_pos + 1 :])
    cmd_word = word_match.group(1) if word_match else ""
    if cmd_word.lower() == "text":
        after_cmd = raw_str[bs_pos + 1 + len(cmd_word) :]
        if not after_cmd.startswith("{"):
            return -1
    close_pos = _find_inline_math_close_in_json_string(raw_str, open_pos, decoded_text, raw_to_dec)
    if close_pos < 0:
        return -1
    inside = raw_str[open_pos + 1 : close_pos]
    stripped = _LATEX_CMD_TOKEN_RE.sub(" ", inside)
    if len(_PROSE_WORD_RE.findall(stripped)) >= 2:
        return -1
    return close_pos


def _find_math_ranges_in_json_string(raw_str: str) -> list[tuple[int, int]]:
    """Return `(start, end)` raw-index ranges of reliable `$...$` / `$$...$$` spans inside a JSON string."""
    if "$" not in raw_str:
        return []
    decoded_text, raw_to_dec = _decode_json_string_for_math_scan(raw_str)
    ranges: list[tuple[int, int]] = []
    length = len(raw_str)
    pos = 0
    while pos < length:
        ch = raw_str[pos]
        if ch == "\\":
            pos += 2
            continue
        if ch != "$":
            pos += 1
            continue
        dec_pos = raw_to_dec.get(pos, -1)
        if dec_pos >= 0 and _is_escaped_at(decoded_text, dec_pos):
            pos += 1
            continue
        if pos + 1 < length and raw_str[pos + 1] == "$":
            cursor = pos + 2
            found_close = -1
            while cursor + 1 < length:
                if raw_str[cursor] == "\\":
                    cursor += 2
                    continue
                if raw_str[cursor] == "$" and raw_str[cursor + 1] == "$":
                    close_dec = raw_to_dec.get(cursor, -1)
                    if close_dec < 0 or not _is_escaped_at(decoded_text, close_dec):
                        found_close = cursor
                        break
                cursor += 1
            if found_close >= 0:
                ranges.append((pos, found_close + 2))
                pos = found_close + 2
                continue
            pos += 2
            continue

        if dec_pos >= 0 and is_currency_dollar(decoded_text, dec_pos):
            close_pos = _digit_currency_opens_corrupted_latex(raw_str, pos, decoded_text, raw_to_dec)
            if close_pos >= 0:
                ranges.append((pos, close_pos + 1))
                pos = close_pos + 1
                continue
            pos += 1
            continue

        close_pos = _find_inline_math_close_in_json_string(raw_str, pos, decoded_text, raw_to_dec)
        if close_pos >= 0:
            ranges.append((pos, close_pos + 1))
            pos = close_pos + 1
            continue
        pos += 1
    return ranges


def _escape_json_string_literal(raw_str: str) -> str:
    """Repair unescaped LaTeX backslashes inside a single JSON string literal body."""
    if "\\" not in raw_str:
        return raw_str
    math_ranges = _find_math_ranges_in_json_string(raw_str)
    math_idx = 0
    out: list[str] = []
    length = len(raw_str)
    index = 0
    while index < length:
        ch = raw_str[index]
        if ch != "\\":
            out.append(ch)
            index += 1
            continue
        if index + 1 >= length:
            out.append("\\\\")
            index += 1
            continue

        while math_idx < len(math_ranges) and math_ranges[math_idx][1] <= index:
            math_idx += 1
        in_math = (
            math_idx < len(math_ranges)
            and math_ranges[math_idx][0] < index < math_ranges[math_idx][1]
        )

        nxt = raw_str[index + 1]
        if nxt == "\\":
            # Already escaped backslash: preserve pair intact.
            out.append("\\\\")
            index += 2
            continue
        if nxt in {'"', "/"}:
            out.append("\\" + nxt)
            index += 2
            continue
        if nxt == "u":
            if _HEX4_RE.match(raw_str[index + 2 : index + 6]):
                out.append("\\u")
            else:
                out.append("\\\\u")
            index += 2
            continue

        word_match = _ASCII_WORD_PREFIX_RE.match(raw_str[index + 1 :])
        cmd_word = word_match.group(1) if word_match else ""
        cmd_lower = cmd_word.lower()

        if nxt in {"b", "f"}:
            # Backspace/form-feed never legitimately precede letters in translation JSON;
            # they come from unescaped LaTeX commands like \beta, \bar, \begin, \frac, \forall.
            if len(cmd_word) >= 2:
                out.append("\\\\" + nxt)
            else:
                out.append("\\" + nxt)
            index += 2
            continue

        if nxt == "r":
            # Preserve CRLF (\r\n) and prose carriage returns (including between currency
            # amounts like `$100.\rNext quote is $200.`); only repair known LaTeX \r* math
            # commands inside reliable math context.
            if in_math and cmd_lower in _LATEX_R_MATH_COMMANDS:
                out.append("\\\\r")
            else:
                out.append("\\r")
            index += 2
            continue

        if nxt == "t":
            # Preserve prose tabs (including `\text` outside math or between currency prices);
            # only repair known LaTeX \t* commands inside reliable math context.
            if in_math and cmd_lower in _LATEX_T_COMMANDS:
                out.append("\\\\t")
            else:
                out.append("\\t")
            index += 2
            continue

        if nxt == "n":
            # Preserve prose newlines (including `\neq = 1` outside math or between currency prices);
            # only repair known LaTeX math commands inside reliable math context.
            if in_math and cmd_lower in _LATEX_N_MATH_COMMANDS:
                out.append("\\\\n")
            else:
                out.append("\\n")
            index += 2
            continue

        # Any other backslash escape (e.g. \alpha, \sum, \{, \_, \,) is invalid JSON -> escape it.
        out.append("\\\\" + nxt)
        index += 2
    return "".join(out)


def _escape_latex_backslashes(text: str) -> str:
    """Repair unescaped LaTeX backslashes inside JSON string literals without corrupting valid JSON escapes or prose."""
    source = text or ""
    if "\\" not in source:
        return source
    out: list[str] = []
    length = len(source)
    index = 0
    while index < length:
        ch = source[index]
        if ch != '"':
            out.append(ch)
            index += 1
            continue
        # Scan to the matching closing quote of this JSON string literal.
        str_start = index + 1
        cursor = str_start
        while cursor < length:
            c = source[cursor]
            if c == "\\":
                cursor += 2
                continue
            if c == '"':
                break
            cursor += 1
        raw_str = source[str_start:cursor]
        out.append('"')
        out.append(_escape_json_string_literal(raw_str))
        if cursor < length:
            out.append('"')
            index = cursor + 1
        else:
            index = length
    return "".join(out)
