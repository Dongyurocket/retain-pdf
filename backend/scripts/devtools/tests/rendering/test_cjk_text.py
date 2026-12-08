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
