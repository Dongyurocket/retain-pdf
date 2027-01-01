from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from services.rendering.layout.model.models import RenderPageSpec


@dataclass(frozen=True)
class RenderPageMap:
    source_page_indices: list[int]

    @classmethod
    def from_page_specs(cls, page_specs: list[RenderPageSpec]) -> "RenderPageMap":
        return cls(source_page_indices=[int(spec.page_index) for spec in page_specs])

    @classmethod
    def from_source_page_indices(cls, source_page_indices: Iterable[int]) -> "RenderPageMap":
        return cls(source_page_indices=[int(index) for index in source_page_indices])

    @classmethod
    def for_rendered_pdf(
        cls,
        *,
        source_page_count: int,
        output_page_count: int,
        selected_page_indices: Iterable[int] = (),
        extract_selected_pages: bool = False,
        start_page: int = 0,
        end_page: int = -1,
        dual_mode: bool = False,
    ) -> "RenderPageMap":
        src_count = max(0, int(source_page_count))
        out_count = max(0, int(output_page_count))
        selected = sorted({int(index) for index in selected_page_indices if 0 <= int(index) < src_count})
        if dual_mode or extract_selected_pages:
            start = max(0, int(start_page))
            last = src_count - 1 if int(end_page) < 0 else min(int(end_page), src_count - 1)
            ranged = list(range(start, last + 1)) if last >= start else []
            if len(ranged) == out_count:
                return cls(source_page_indices=ranged)
            if len(selected) == out_count:
                return cls(source_page_indices=selected)
            return cls(source_page_indices=ranged[:out_count])
        if out_count == src_count:
            return cls(source_page_indices=list(range(src_count)))
        if len(selected) == out_count:
            return cls(source_page_indices=selected)
        start = max(0, int(start_page))
        last = src_count - 1 if int(end_page) < 0 else min(int(end_page), src_count - 1)
        ranged = list(range(start, last + 1)) if last >= start else []
        if len(ranged) == out_count:
            return cls(source_page_indices=ranged)
        return cls(source_page_indices=selected[:out_count] if selected else list(range(min(src_count, out_count))))

    def target_page_index_for_source(self, source_page_index: int) -> int | None:
        """Return 0-based target PDF page index for a 0-based source page index."""
        try:
            return self.source_page_indices.index(int(source_page_index))
        except ValueError:
            return None

    def source_page_for_target_index(self, target_page_index: int) -> int | None:
        """Return 0-based source page index for a 0-based target PDF page index."""
        idx = int(target_page_index)
        if 0 <= idx < len(self.source_page_indices):
            return self.source_page_indices[idx]
        return None

    def target_page_for_source(self, source_page_index: int) -> int | None:
        """Return 1-based target PDF page number (e.g. for PDF outline/TOC)."""
        target_index = self.target_page_index_for_source(source_page_index)
        return target_index + 1 if target_index is not None else None
