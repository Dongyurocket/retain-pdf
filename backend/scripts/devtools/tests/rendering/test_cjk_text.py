import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.rendering.layout.inline_content.core.cjk_text import NBSP
from services.rendering.layout.inline_content.core.cjk_text import normalize_cjk_markdown
from services.rendering.layout.inline_content.mode_router import build_item_render_markdown


def test_chinese_prose_normalizes_spacing_punctuation_and_footnote_markers() -> None:
    source = (
        '图 1、表 2 中速度为 10 m/s；(固定)「引文」'
        '（Bloomfield，2010），汉…字。\n- 列表项\n'
        '刚度”。 $^{1}$ 力场'
    )
    result = normalize_cjk_markdown(source)

    assert f"图{NBSP}1" in result
    assert f"表{NBSP}2" in result
    assert f"10{NBSP}m/s" in result
    assert "（固定）“引文”" in result
    assert "(Bloomfield, 2010)" in result
    assert "汉……字" in result
    assert "\n• 列表项" in result
    assert "刚度”。$^{1}$力场" in result


def test_math_urls_markdown_links_code_and_latin_only_text_remain_unchanged() -> None:
    source = (
        "图 1 中使用 $a + b$ 与 $$x = 1$$。"
        "URL https://example.com/a-b，"
        "链接 [图 2](https://example.com/a-b)，"
        "代码 `图 3 (固定) $x$`。"
    )
    result = normalize_cjk_markdown(source)

    assert "$a + b$" in result
    assert "$$x = 1$$" in result
    assert "https://example.com/a-b，" in result
    assert "[图 2](https://example.com/a-b)" in result
    assert "`图 3 (固定) $x$`" in result
    assert f"图{NBSP}1" in result

    latin = 'English "quotes" (unchanged) ... https://example.com/a-b'
    assert normalize_cjk_markdown(latin) == latin


def test_mode_router_applies_cjk_rules_without_rewriting_direct_math_or_urls() -> None:
    rendered = build_item_render_markdown(
        {"math_mode": "direct_typst"},
        "图 1 中有 $a + b$ 和 $$x = 1$$；https://example.com/a-b",
        [],
    )

    assert f"图{NBSP}1" in rendered
    assert "$a + b$" in rendered
    assert "$$x = 1$$" in rendered
    assert "https://example.com/a-b" in rendered


def test_cjk_extension_b_to_g_characters_measure_as_full_width_han() -> None:
    from services.rendering.layout.chinese_body_fit import estimate_chinese_body_lines
    from services.rendering.layout.text_tokens import TextTokenKind
    from services.rendering.layout.text_tokens import iter_text_tokens

    # 23pt line width, 10pt font size: 4 BMP Han chars take 2 lines; 4 Ext-B chars (𠮷 U+20BB7) must also take 2 lines.
    bmp_lines, _ = estimate_chinese_body_lines(23.0, "吉吉吉吉", None, 10.0)
    ext_b_lines, _ = estimate_chinese_body_lines(23.0, "𠮷𠮷𠮷𠮷", None, 10.0)
    ext_g_lines, _ = estimate_chinese_body_lines(23.0, "\U00030000\U00030000\U00030000\U00030000", None, 10.0)
    assert bmp_lines == 2
    assert ext_b_lines == 2
    assert ext_g_lines == 2
    assert [tok.kind for tok in iter_text_tokens("吉𠮷\U00030000")] == [
        TextTokenKind.ZH_CHAR,
        TextTokenKind.ZH_CHAR,
        TextTokenKind.ZH_CHAR,
    ]
