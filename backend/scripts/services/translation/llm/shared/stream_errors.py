"""Dedicated errors for server-sent event (SSE) streaming frames.

The exception lives in ``llm.shared`` so both the DeepSeek client and its
transport layer can reference it without importing each other.
"""

from __future__ import annotations

from typing import Any


PREVIEW_CHARS = 80


def _truncate_preview(value: object) -> str:
    text = value if isinstance(value, str) else str(value)
    return text[:PREVIEW_CHARS]


class StreamFrameDecodeError(RuntimeError):
    """A malformed or undecodable SSE frame.

    Only bounded, non-credential context is retained: the upstream
    ``Content-Type``, the frame length, and a short prefix/suffix used to
    diagnose truncation. The full response body and request headers are never
    stored.
    """

    def __init__(
        self,
        message: str,
        *,
        content_type: str = "",
        line_length: int = 0,
        prefix: str = "",
        suffix: str = "",
    ) -> None:
        self.content_type = str(content_type or "")
        try:
            self.line_length = max(0, int(line_length or 0))
        except (TypeError, ValueError):
            self.line_length = 0
        self.prefix = _truncate_preview(prefix)
        self.suffix = _truncate_preview(suffix)
        super().__init__(
            f"{message} | content_type={self.content_type or '<unknown>'} "
            f"line_length={self.line_length} prefix={self.prefix!r} suffix={self.suffix!r}"
        )

    def to_dict(self, *, attempt: int = 0) -> dict[str, Any]:
        try:
            safe_attempt = max(0, int(attempt or 0))
        except (TypeError, ValueError):
            safe_attempt = 0
        return {
            "content_type": self.content_type,
            "line_length": self.line_length,
            "attempt": safe_attempt,
        }


def is_stream_frame_decode_error(error: BaseException) -> bool:
    return isinstance(error, StreamFrameDecodeError)


__all__ = [
    "PREVIEW_CHARS",
    "StreamFrameDecodeError",
    "is_stream_frame_decode_error",
]
