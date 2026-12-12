"""Tokenization, k-shingling, MurmurHash3 hashing, and Winnowing fingerprinting."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import mmh3

# Matches Unicode word tokens (letters/digits/Ukrainian apostrophe inside words)
_TOKEN_RE = re.compile(r"[^\W_]+(?:['’ʼ][^\W_]+)*", flags=re.UNICODE)


@dataclass(slots=True)
class Token:
    """Lowercase normalized token with character offsets in normalized text."""

    text: str
    pos: int
    char_start: int
    char_end: int


@dataclass(slots=True)
class Fingerprint:
    """Selected Winnowing fingerprint with token position and character span."""

    hash_value: int
    token_pos: int
    char_start: int
    char_end: int


def tokenize_with_positions(normalized_text: str) -> list[Token]:
    """
    Tokenize normalized text into lowercase word tokens preserving exact
    character positions [char_start, char_end) in `normalized_text`.
    """
    tokens: list[Token] = []
    for match in _TOKEN_RE.finditer(normalized_text):
        raw_tok = match.group(0)
        # Normalize apostrophe variants and lowercase
        tok_norm = (
            unicodedata.normalize("NFKC", raw_tok).lower().replace("’", "'").replace("ʼ", "'")
        )
        if not tok_norm:
            continue
        tokens.append(
            Token(
                text=tok_norm,
                pos=len(tokens),
                char_start=match.start(),
                char_end=match.end(),
            )
        )
    return tokens


def compute_winnowing_fingerprints(
    normalized_text: str,
    shingle_k: int = 5,
    window_w: int = 4,
) -> tuple[list[Token], list[Fingerprint]]:
    """
    Build k-shingles over tokens, hash with signed 64-bit MurmurHash3,
    and select Winnowing fingerprints over sliding windows of size w.
    """
    tokens = tokenize_with_positions(normalized_text)
    if len(tokens) < shingle_k:
        return tokens, []

    shingles: list[tuple[int, int, int, int]] = []
    for idx in range(len(tokens) - shingle_k + 1):
        shingle_str = " ".join(tokens[j].text for j in range(idx, idx + shingle_k))
        # Signed 64-bit integer fits PostgreSQL BIGINT directly
        hash_val = mmh3.hash64(shingle_str, seed=0, signed=True)[0]
        char_start = tokens[idx].char_start
        char_end = tokens[idx + shingle_k - 1].char_end
        shingles.append((hash_val, idx, char_start, char_end))

    if not shingles:
        return tokens, []

    eff_window = max(1, min(window_w, len(shingles)))
    selected: dict[int, Fingerprint] = {}

    for win_start in range(len(shingles) - eff_window + 1):
        window = shingles[win_start : win_start + eff_window]
        # Classic Winnowing: choose minimum hash; break ties by rightmost position
        min_idx = 0
        min_hash = window[0][0]
        for offset in range(1, len(window)):
            if window[offset][0] <= min_hash:
                min_hash = window[offset][0]
                min_idx = offset
        chosen = window[min_idx]
        token_pos = chosen[1]
        if token_pos not in selected:
            selected[token_pos] = Fingerprint(
                hash_value=chosen[0],
                token_pos=token_pos,
                char_start=chosen[2],
                char_end=chosen[3],
            )

    fingerprints = sorted(selected.values(), key=lambda fp: fp.token_pos)
    return tokens, fingerprints
