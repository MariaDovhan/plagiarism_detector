"""Unicode text normalization preserving character offset mapping to original text."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# Invisible zero-width or soft-hyphen characters to strip during normalization
_STRIP_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u00ad"})


@dataclass(slots=True)
class NormalizedText:
    """Normalized text paired with per-character start offsets into the original string."""

    text: str
    offset_map: list[int]  # offset_map[i] = index in original_text for normalized_text[i]
    original_length: int

    def map_span(self, norm_start: int, norm_end: int) -> tuple[int, int]:
        """Map a [norm_start, norm_end) range back to [orig_start, orig_end) in original text."""
        if not self.offset_map or norm_start >= norm_end:
            return (0, 0)
        safe_start = max(0, min(norm_start, len(self.offset_map) - 1))
        safe_end_idx = max(safe_start, min(norm_end - 1, len(self.offset_map) - 1))
        orig_start = self.offset_map[safe_start]
        orig_end = min(self.original_length, self.offset_map[safe_end_idx] + 1)
        return orig_start, max(orig_start + 1, orig_end)


def normalize_text_with_mapping(original_text: str) -> NormalizedText:
    """
    Normalize text using NFKC and whitespace collapsing while tracking exact
    character positions back to `original_text`.
    """
    if not original_text:
        return NormalizedText(text="", offset_map=[], original_length=0)

    out_chars: list[str] = []
    offset_map: list[int] = []
    prev_was_space = True  # trim leading whitespace cleanly

    for orig_idx, ch in enumerate(original_text):
        if ch in _STRIP_CHARS:
            continue

        # Treat control chars (except whitespace) as spaces or skip
        cat = unicodedata.category(ch)
        if cat.startswith("C") and not ch.isspace():
            continue

        if ch.isspace():
            if not prev_was_space:
                out_chars.append(" ")
                offset_map.append(orig_idx)
                prev_was_space = True
            continue

        nfkc = unicodedata.normalize("NFKC", ch)
        for sub_ch in nfkc:
            if sub_ch in _STRIP_CHARS:
                continue
            if sub_ch.isspace():
                if not prev_was_space:
                    out_chars.append(" ")
                    offset_map.append(orig_idx)
                    prev_was_space = True
            else:
                out_chars.append(sub_ch)
                offset_map.append(orig_idx)
                prev_was_space = False

    # Trim trailing collapsed space
    if out_chars and out_chars[-1] == " ":
        out_chars.pop()
        offset_map.pop()

    return NormalizedText(
        text="".join(out_chars),
        offset_map=offset_map,
        original_length=len(original_text),
    )
