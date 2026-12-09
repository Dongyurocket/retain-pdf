import pytest

from retainpdf_translation_agent_engine.agent_flow import _review_option


@pytest.mark.parametrize("options,expected", [
    ({}, True), ({"review": False}, False), ({"review": True}, True),
    ({"review": "false"}, False), ({"review": "off"}, False),
    ({"review": "split"}, "split"), ({"review": "rewrite"}, "rewrite"),
    ({"review": "tickets"}, "tickets"),
    ({"review": True, "split_review": True}, "split"),
    ({"review": True, "split_review": False}, "tickets"),
    ({"review": False, "split_review": True}, False),
])
def test_review_boolean_enum_and_legacy_split_options(options, expected):
    assert _review_option(options) == expected
