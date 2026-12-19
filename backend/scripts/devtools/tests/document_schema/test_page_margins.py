from services.document_schema.page_margins import protect_page_margins
from services.document_schema.provider_adapters.paddle.payload_reader import iter_page_specs
from services.document_schema.provider_adapters.paddle.relations import classify_page_blocks
from services.translation.services.continuation.rules import eligible


def test_source_page_controls_first_block():
    blocks = [{"block_label": "text", "block_content": "Authors"},
              {"block_label": "doc_title", "block_content": "Article"},
              {"block_label": "paragraph_title", "block_content": "Introduction"}]
    assert classify_page_blocks(blocks)[0][1] == "metadata"
    layout = {"prunedResult": {"parsing_res_list": blocks}}
    pages = iter_page_specs({"layoutParsingResults": [layout, layout], "_source_pages": [5, 8]})
    assert [page["metadata"]["source_page_index"] for page in pages] == [4, 7]
    assert all(page["blocks"][0]["sub_type"] == "body" for page in pages)
    assert classify_page_blocks(blocks, page_index=None)[0][1] == "body"
    blocks[0]["block_content"] = "正文" * 40
    assert classify_page_blocks(blocks)[0][1] == "body"


def test_margin_policy_and_vertical_prose():
    pages = []
    for i in range(4):
        blocks = [{"sub_type": "body", "text": text, "bbox": box, "policy": {"translate": True}}
                  for text, box in [(f"Fluid Dynamics {i}", [90, 10, 370, 26]),
                                    ("https://doi.org/10.1234/a", [8, 30, 20, 680]),
                                    ("竖排正文", [27, 30, 40, 680]),
                                    ("Table 2", [90, 30, 370, 48])]]
        pages.append({"width": 600, "height": 800, "blocks": blocks})
    protect_page_margins({"pages": pages})
    for page in pages:
        assert [b["policy"]["translate"] for b in page["blocks"]] == [False, False, True, True]
    assert not eligible({"policy_translate": False, "protected_source_text": "a body paragraph"})
