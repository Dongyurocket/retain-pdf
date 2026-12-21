from __future__ import annotations

import json
import re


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
        json.loads(repaired)
        return repaired
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        repaired = _normalize_loose_json_text(text)
        if repaired.startswith("{") and repaired.endswith("}"):
            json.loads(repaired)
            return repaired
        raise ValueError("Model response does not contain a JSON object.")
    candidate = text[start : end + 1]
    try:
        json.loads(candidate)
        return candidate
    except json.JSONDecodeError:
        escaped = _escape_latex_backslashes(candidate)
        try:
            json.loads(escaped)
            return escaped
        except json.JSONDecodeError:
            repaired = _normalize_loose_json_text(candidate)
            try:
                json.loads(repaired)
                return repaired
            except json.JSONDecodeError:
                escaped_repaired = _escape_latex_backslashes(repaired)
                try:
                    json.loads(escaped_repaired)
                    return escaped_repaired
                except json.JSONDecodeError:
                    return repaired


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


def _escape_latex_backslashes(text: str) -> str:
    return re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", text or "")
