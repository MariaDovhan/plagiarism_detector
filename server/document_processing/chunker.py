"""Sentence-aware chunking with spaCy Ukrainian model and overlap tracking."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import spacy
from spacy.language import Language

logger = logging.getLogger(__name__)

_NLP_CACHE: dict[str, Language] = {}
_FALLBACK_SENT_RE = re.compile(r"[^.!?]+(?:[.!?]+|$)")


@dataclass(slots=True)
class TextChunk:
    """Logical text chunk with exact character offsets in normalized text."""

    index: int
    text: str
    char_start: int
    char_end: int


def _get_spacy_nlp(model_name: str) -> Language:
    """Load spaCy tokenizer with fast multilingual sentencizer once per process."""
    if model_name in _NLP_CACHE:
        return _NLP_CACHE[model_name]

    try:
        nlp = spacy.load(
            model_name,
            disable=["parser", "ner", "tagger", "lemmatizer", "attribute_ruler"],
        )
        if "sentencizer" not in nlp.pipe_names:
            nlp.add_pipe("sentencizer")
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Could not load spaCy model '%s' (%s); falling back to spacy.blank('xx') sentencizer.",
            model_name,
            exc,
        )
        nlp = spacy.blank("xx")
        nlp.add_pipe("sentencizer")

    nlp.max_length = max(nlp.max_length, 2_000_000)
    _NLP_CACHE[model_name] = nlp
    return nlp


def _split_sentences_with_spans(text: str, spacy_model: str) -> list[tuple[int, int, str]]:
    """Return list of (char_start, char_end, sentence_text) in `text`."""
    if not text.strip():
        return []

    nlp = _get_spacy_nlp(spacy_model)
    doc = nlp(text)
    spans: list[tuple[int, int, str]] = []
    for sent in doc.sents:
        s_text = sent.text.strip()
        if not s_text:
            continue
        start = sent.start_char
        end = sent.end_char
        # Adjust bounds to skip leading/trailing whitespace
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start < end:
            spans.append((start, end, text[start:end]))

    if not spans:
        for m in _FALLBACK_SENT_RE.finditer(text):
            s = m.group().strip()
            if s:
                spans.append((m.start(), m.end(), s))
    return spans


def chunk_normalized_text(
    normalized_text: str,
    max_chars: int = 260,
    overlap_chars: int = 0,
    spacy_model: str = "uk_core_news_sm",
    min_sentence_chars: int = 55,
) -> list[TextChunk]:
    """
    Split normalized text into sentence-granular chunks for accurate semantic localization.

    Normal academic sentences (>= `min_sentence_chars`) form individual chunks so a
    matched sentence never bleeds into adjacent unrelated sentences. Very short
    sentences are grouped with the following sentence up to `max_chars`.
    """
    if not normalized_text or not normalized_text.strip():
        return []

    sentences = _split_sentences_with_spans(normalized_text, spacy_model=spacy_model)
    if not sentences:
        return []

    chunks: list[TextChunk] = []
    idx = 0
    n = len(sentences)

    while idx < n:
        chunk_start = sentences[idx][0]
        chunk_end = sentences[idx][1]
        end_idx = idx

        # Handle overly long single sentence by splitting on word boundaries
        if chunk_end - chunk_start > max_chars:
            pos = chunk_start
            while pos < chunk_end:
                slice_end = min(chunk_end, pos + max_chars)
                if slice_end < chunk_end:
                    space_pos = normalized_text.rfind(" ", pos, slice_end)
                    if space_pos > pos + max_chars // 2:
                        slice_end = space_pos
                frag = normalized_text[pos:slice_end].strip()
                if len(frag) >= 25:
                    chunks.append(
                        TextChunk(
                            index=len(chunks),
                            text=frag,
                            char_start=pos,
                            char_end=slice_end,
                        )
                    )
                if slice_end >= chunk_end:
                    break
                step_overlap = min(overlap_chars, max_chars // 3)
                pos = max(pos + 1, slice_end - step_overlap)
            idx += 1
            continue

        # Only merge with the next sentence when the current chunk is still very short
        while end_idx + 1 < n and (chunk_end - chunk_start) < min_sentence_chars:
            next_end = sentences[end_idx + 1][1]
            if next_end - chunk_start <= max_chars:
                end_idx += 1
                chunk_end = next_end
            else:
                break

        chunk_text = normalized_text[chunk_start:chunk_end].strip()
        if len(chunk_text) >= 25:
            chunks.append(
                TextChunk(
                    index=len(chunks),
                    text=chunk_text,
                    char_start=chunk_start,
                    char_end=chunk_end,
                )
            )

        if end_idx + 1 >= n:
            break

        next_idx = end_idx + 1
        if overlap_chars > 0:
            overlap_target = chunk_end - overlap_chars
            candidate = end_idx
            while candidate > idx and sentences[candidate][0] >= overlap_target:
                candidate -= 1
            if candidate > idx:
                next_idx = candidate
        idx = next_idx

    return chunks
