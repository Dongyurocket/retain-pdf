from __future__ import annotations


def continuation_reading_order(items: list[dict]) -> list[dict]:
    """Order interleaved two-column blocks left-to-right, top-to-bottom per column.

    This returns a copy so OCR order remains available to rendering and tracing.
    Full-width and non-column blocks delimit a run.
    """
    ordered: list[dict] = []
    run: list[dict] = []

    def flush() -> None:
        ordered.extend(
            sorted(
                run,
                key=lambda item: (
                    0 if item.get("layout_zone") == "left_column" else 1,
                    item["bbox"][1],
                    item["bbox"][0],
                ),
            )
        )
        run.clear()

    for item in items:
        if run and item.get("page_idx") != run[0].get("page_idx"):
            flush()
        bbox = item.get("bbox", [])
        if (
            item.get("layout_mode") == "double"
            and item.get("layout_zone") in {"left_column", "right_column"}
            and isinstance(bbox, list)
            and len(bbox) == 4
        ):
            run.append(item)
        else:
            flush()
            ordered.append(item)
    flush()
    return ordered


__all__ = ["continuation_reading_order"]
