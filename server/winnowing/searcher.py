"""Lexical candidate retrieval, Jaccard ranking, and exact token-boundary span alignment."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.db.models import CorpusDocument, LexicalFingerprint
from server.storage.minio_client import (
    MinIOStorage,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)
from server.winnowing.winnowing import (
    Fingerprint,
    Token,
    compute_winnowing_fingerprints,
    tokenize_with_positions,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WinnowingMatchCandidate:
    """Localized Winnowing match between user normalized text and a corpus source."""

    document_id: str
    source_title: str
    source_url: str
    user_norm_start: int
    user_norm_end: int
    source_char_start: int
    source_char_end: int
    similarity_score: float
    jaccard_score: float
    matched_fingerprints: int
    source_excerpt: str


@dataclass(slots=True)
class _AlignedTokenSpan:
    """Token-aligned match span between user tokens and source document tokens."""

    u_left: int
    u_right: int
    d_left: int
    d_right: int
    matched_tokens: int
    fp_u_positions: set[int] = field(default_factory=set)


_BRIDGE_OFFSETS: list[tuple[int, int]] = sorted(
    [
        (du, dd)
        for du in range(1, 4)
        for dd in range(1, 4)
        if not (du == 1 and dd == 1)
    ],
    key=lambda pair: (pair[0] + pair[1], abs(pair[0] - pair[1])),
)


def _find_left_bridge(
    user_tokens: list[Token],
    doc_tokens: list[Token],
    u_left: int,
    d_left: int,
) -> tuple[int, int, int] | None:
    """
    Attempt to bridge a 1-2 word substitution/insertion/deletion to the left of (u_left, d_left).
    Requires either >=2 consecutive matching tokens or a 1-to-1 content word (>=4 chars) match.
    """
    for du, dd in _BRIDGE_OFFSETS:
        uc = u_left - du
        dc = d_left - dd
        if uc < 0 or dc < 0:
            continue
        if user_tokens[uc].text != doc_tokens[dc].text:
            continue
        if uc - 1 >= 0 and dc - 1 >= 0 and user_tokens[uc - 1].text == doc_tokens[dc - 1].text:
            return uc - 1, dc - 1, 2
        if du == 2 and dd == 2 and len(user_tokens[uc].text) >= 4:
            return uc, dc, 1
    return None


def _find_right_bridge(
    user_tokens: list[Token],
    doc_tokens: list[Token],
    u_right: int,
    d_right: int,
) -> tuple[int, int, int] | None:
    """
    Attempt to bridge a 1-2 word substitution/insertion/deletion to the right of (u_right, d_right).
    Requires either >=2 consecutive matching tokens or a 1-to-1 content word (>=4 chars) match.
    """
    u_len = len(user_tokens)
    d_len = len(doc_tokens)
    for du, dd in _BRIDGE_OFFSETS:
        uc = u_right + du
        dc = d_right + dd
        if uc >= u_len or dc >= d_len:
            continue
        if user_tokens[uc].text != doc_tokens[dc].text:
            continue
        if (
            uc + 1 < u_len
            and dc + 1 < d_len
            and user_tokens[uc + 1].text == doc_tokens[dc + 1].text
        ):
            return uc + 1, dc + 1, 2
        if du == 2 and dd == 2 and len(user_tokens[uc].text) >= 4:
            return uc, dc, 1
    return None


def _extend_token_alignments(
    pairs: list[tuple[Fingerprint, tuple[int, int, int]]],
    user_tokens: list[Token],
    doc_tokens: list[Token],
    user_text: str,
    doc_text: str,
    *,
    shingle_k: int,
    min_matched_tokens: int = 6,
    min_match_shingles: int = 2,
) -> list[tuple[int, int, int, int, int]]:
    """
    Extend matched Winnowing fingerprint anchors left and right token-by-token
    so that 100% of any copied or lightly modified passage (from first to last word)
    is localized accurately without Winnowing window edge clipping.
    """
    if not pairs or not user_tokens or not doc_tokens:
        return []

    sorted_pairs = sorted(pairs, key=lambda item: (item[0].token_pos, item[1][0]))
    u_len = len(user_tokens)
    d_len = len(doc_tokens)
    spans: list[_AlignedTokenSpan] = []

    for u_fp, (d_pos, _d_cs, _d_ce) in sorted_pairs:
        u_pos = u_fp.token_pos
        if u_pos < 0 or u_pos + shingle_k > u_len:
            continue
        if d_pos < 0 or d_pos + shingle_k > d_len:
            continue

        # Skip re-extending if this anchor already falls inside a discovered aligned diagonal
        already_covered = False
        for sp in spans:
            if (
                sp.u_left <= u_pos <= sp.u_right
                and sp.d_left <= d_pos <= sp.d_right
                and abs((u_pos - sp.u_left) - (d_pos - sp.d_left)) <= 6
            ):
                sp.fp_u_positions.add(u_pos)
                already_covered = True
                break
        if already_covered:
            continue

        # Verify exact k-shingle token equality (guards against any 64-bit hash collision)
        if any(
            user_tokens[u_pos + offset].text != doc_tokens[d_pos + offset].text
            for offset in range(shingle_k)
        ):
            continue

        u_left = u_pos
        u_right = u_pos + shingle_k - 1
        d_left = d_pos
        d_right = d_pos + shingle_k - 1
        matched_cnt = shingle_k

        while u_left > 0 and d_left > 0:
            if user_tokens[u_left - 1].text == doc_tokens[d_left - 1].text:
                u_left -= 1
                d_left -= 1
                matched_cnt += 1
                continue
            bridged = _find_left_bridge(user_tokens, doc_tokens, u_left, d_left)
            if bridged is None:
                break
            u_left, d_left, added = bridged
            matched_cnt += added

        while u_right + 1 < u_len and d_right + 1 < d_len:
            if user_tokens[u_right + 1].text == doc_tokens[d_right + 1].text:
                u_right += 1
                d_right += 1
                matched_cnt += 1
                continue
            bridged = _find_right_bridge(user_tokens, doc_tokens, u_right, d_right)
            if bridged is None:
                break
            u_right, d_right, added = bridged
            matched_cnt += added

        spans.append(
            _AlignedTokenSpan(
                u_left=u_left,
                u_right=u_right,
                d_left=d_left,
                d_right=d_right,
                matched_tokens=matched_cnt,
                fp_u_positions={u_pos},
            )
        )

    if not spans:
        return []

    # Sort and merge overlapping or co-linear spans separated by at most 3 modified words
    spans.sort(key=lambda s: (s.u_left, s.d_left, -s.u_right))
    merged: list[_AlignedTokenSpan] = [spans[0]]
    for nxt in spans[1:]:
        cur = merged[-1]
        u_gap = nxt.u_left - cur.u_right
        d_gap = nxt.d_left - cur.d_right
        overlaps_both = nxt.u_left <= cur.u_right and nxt.d_left <= cur.d_right
        colinear_bridge = 0 <= u_gap <= 4 and 0 <= d_gap <= 4 and abs(u_gap - d_gap) <= 3
        if overlaps_both or colinear_bridge:
            if nxt.u_right > cur.u_right:
                extra = min(nxt.matched_tokens, max(0, nxt.u_right - cur.u_right))
                cur.matched_tokens += extra
            cur.u_left = min(cur.u_left, nxt.u_left)
            cur.u_right = max(cur.u_right, nxt.u_right)
            cur.d_left = min(cur.d_left, nxt.d_left)
            cur.d_right = max(cur.d_right, nxt.d_right)
            cur.fp_u_positions.update(nxt.fp_u_positions)
        else:
            merged.append(nxt)

    chains: list[tuple[int, int, int, int, int]] = []
    u_text_len = len(user_text)
    d_text_len = len(doc_text)
    for sp in merged:
        fp_cnt = len(sp.fp_u_positions)
        if sp.matched_tokens < min_matched_tokens and fp_cnt < min_match_shingles:
            continue
        u_cs = user_tokens[sp.u_left].char_start
        u_ce = user_tokens[sp.u_right].char_end
        d_cs = doc_tokens[sp.d_left].char_start
        d_ce = doc_tokens[sp.d_right].char_end

        # Include identical trailing sentence punctuation if present in both texts
        if (
            u_ce < u_text_len
            and d_ce < d_text_len
            and user_text[u_ce] == doc_text[d_ce]
            and user_text[u_ce] in ".!?;:"
        ):
            u_ce += 1
            d_ce += 1

        effective_weight = max(fp_cnt, sp.matched_tokens // max(1, shingle_k))
        chains.append((u_cs, u_ce, d_cs, d_ce, effective_weight))

    return chains


def _group_positional_chains(
    pairs: list[tuple[Fingerprint, tuple[int, int, int]]],
    max_token_gap: int,
    min_match_shingles: int,
) -> list[tuple[int, int, int, int, int]]:
    """
    Fallback positional grouping when raw source text is unavailable in MinIO.
    Returns list of (user_norm_start, user_norm_end, doc_char_start, doc_char_end, fp_count).
    """
    if not pairs:
        return []

    sorted_pairs = sorted(pairs, key=lambda item: (item[0].token_pos, item[1][0]))
    used = [False] * len(sorted_pairs)
    chains: list[tuple[int, int, int, int, int]] = []

    for i in range(len(sorted_pairs)):
        if used[i]:
            continue
        used[i] = True
        u_fp, (d_pos, d_cstart, d_cend) = sorted_pairs[i]
        chain_user_start = u_fp.char_start
        chain_user_end = u_fp.char_end
        chain_doc_start = d_cstart
        chain_doc_end = d_cend
        last_u_pos = u_fp.token_pos
        last_d_pos = d_pos
        distinct_u_positions = {u_fp.token_pos}

        for j in range(i + 1, len(sorted_pairs)):
            if used[j]:
                continue
            cand_u, (cand_d_pos, cand_d_cs, cand_d_ce) = sorted_pairs[j]
            u_delta = cand_u.token_pos - last_u_pos
            d_delta = cand_d_pos - last_d_pos

            if u_delta < 0 or u_delta > max_token_gap:
                continue
            if d_delta < 0 or d_delta > max_token_gap:
                continue
            if abs(u_delta - d_delta) > max_token_gap:
                continue

            used[j] = True
            chain_user_end = max(chain_user_end, cand_u.char_end)
            chain_doc_start = min(chain_doc_start, cand_d_cs)
            chain_doc_end = max(chain_doc_end, cand_d_ce)
            last_u_pos = cand_u.token_pos
            last_d_pos = cand_d_pos
            distinct_u_positions.add(cand_u.token_pos)

        if len(distinct_u_positions) >= min_match_shingles:
            chains.append(
                (
                    chain_user_start,
                    chain_user_end,
                    chain_doc_start,
                    chain_doc_end,
                    len(distinct_u_positions),
                )
            )

    return chains


def search_winnowing_matches(
    normalized_text: str,
    session: Session,
    storage: MinIOStorage,
    cfg: dict[str, Any],
) -> list[WinnowingMatchCandidate]:
    """
    Execute Winnowing lexical search against indexed corpus fingerprints in PostgreSQL,
    extend matched anchors to exact token boundaries, and fetch source excerpts from MinIO.
    """
    shingle_k = int(cfg["winnowing_shingle_k"])
    window_w = int(cfg["winnowing_window_w"])
    min_shingles = int(cfg["lexical_min_match_shingles"])
    max_gap = int(cfg["lexical_max_token_gap"])
    max_candidates = int(cfg["lexical_max_candidates"])

    user_tokens, user_fps = compute_winnowing_fingerprints(
        normalized_text, shingle_k=shingle_k, window_w=window_w
    )
    if not user_fps:
        return []

    user_hash_map: dict[int, list[Fingerprint]] = defaultdict(list)
    for fp in user_fps:
        user_hash_map[fp.hash_value].append(fp)

    unique_user_hashes = list(user_hash_map.keys())

    # Step 1: Identify top candidate corpus documents sharing fingerprints
    candidate_stmt = (
        select(
            LexicalFingerprint.document_id,
            func.count(func.distinct(LexicalFingerprint.hash_value)).label("shared_hashes"),
        )
        .join(CorpusDocument, CorpusDocument.id == LexicalFingerprint.document_id)
        .where(
            CorpusDocument.index_status == "indexed",
            LexicalFingerprint.hash_value.in_(unique_user_hashes),
        )
        .group_by(LexicalFingerprint.document_id)
        .order_by(func.count(func.distinct(LexicalFingerprint.hash_value)).desc())
        .limit(max_candidates)
    )
    candidate_rows = session.execute(candidate_stmt).all()
    if not candidate_rows:
        return []

    candidate_doc_ids = [row[0] for row in candidate_rows]

    # Step 2: Load document metadata & total distinct fingerprint counts for Jaccard
    docs = (
        session.execute(select(CorpusDocument).where(CorpusDocument.id.in_(candidate_doc_ids)))
        .scalars()
        .all()
    )
    doc_by_id = {doc.id: doc for doc in docs}

    doc_fp_totals_rows = session.execute(
        select(
            LexicalFingerprint.document_id,
            func.count(func.distinct(LexicalFingerprint.hash_value)),
        )
        .where(LexicalFingerprint.document_id.in_(candidate_doc_ids))
        .group_by(LexicalFingerprint.document_id)
    ).all()
    doc_fp_totals = {row[0]: int(row[1]) for row in doc_fp_totals_rows}

    # Step 3: Fetch matching fingerprint occurrences for candidate documents
    matched_fp_rows = session.execute(
        select(
            LexicalFingerprint.document_id,
            LexicalFingerprint.hash_value,
            LexicalFingerprint.token_pos,
            LexicalFingerprint.char_start,
            LexicalFingerprint.char_end,
        ).where(
            LexicalFingerprint.document_id.in_(candidate_doc_ids),
            LexicalFingerprint.hash_value.in_(unique_user_hashes),
        )
    ).all()

    doc_pairs: dict[Any, list[tuple[Fingerprint, tuple[int, int, int]]]] = defaultdict(list)
    doc_shared_hashes: dict[Any, set[int]] = defaultdict(set)
    for doc_id, h_val, d_pos, d_cs, d_ce in matched_fp_rows:
        doc_shared_hashes[doc_id].add(h_val)
        for u_fp in user_hash_map[h_val]:
            doc_pairs[doc_id].append((u_fp, (d_pos, d_cs, d_ce)))

    # Cache fetched MinIO texts and tokenizations per candidate document within this search call
    doc_text_cache: dict[str, str | None] = {}
    doc_tokens_cache: dict[str, list[Token]] = {}
    results: list[WinnowingMatchCandidate] = []
    user_unique_count = len(unique_user_hashes)

    for doc_id in candidate_doc_ids:
        doc = doc_by_id.get(doc_id)
        if doc is None:
            continue

        pairs = doc_pairs.get(doc_id, [])
        if not pairs:
            continue

        doc_id_str = str(doc.id)
        if doc_id_str not in doc_text_cache:
            if doc.minio_text_key:
                try:
                    fetched_text = storage.get_text(doc.minio_text_key)
                    doc_text_cache[doc_id_str] = fetched_text
                    doc_tokens_cache[doc_id_str] = tokenize_with_positions(fetched_text)
                except (StorageObjectNotFoundError, StorageUnavailableError) as exc:
                    logger.warning(
                        "MinIO source text unavailable for document_id=%s: %s",
                        doc_id_str,
                        exc,
                    )
                    doc_text_cache[doc_id_str] = None
            else:
                doc_text_cache[doc_id_str] = None

        source_full_text = doc_text_cache[doc_id_str]
        if source_full_text is not None:
            chains = _extend_token_alignments(
                pairs=pairs,
                user_tokens=user_tokens,
                doc_tokens=doc_tokens_cache[doc_id_str],
                user_text=normalized_text,
                doc_text=source_full_text,
                shingle_k=shingle_k,
                min_matched_tokens=9,
                min_match_shingles=min_shingles,
            )
        else:
            chains = _group_positional_chains(
                pairs, max_token_gap=max_gap, min_match_shingles=min_shingles
            )

        if not chains:
            continue

        shared_cnt = len(doc_shared_hashes[doc_id])
        doc_total_cnt = doc_fp_totals.get(doc_id, shared_cnt)
        union_cnt = max(1, user_unique_count + doc_total_cnt - shared_cnt)
        jaccard = round(shared_cnt / union_cnt, 4)

        for u_cs, u_ce, d_cs, d_ce, fp_cnt in chains:
            if source_full_text is not None:
                safe_s = max(0, d_cs)
                safe_e = min(len(source_full_text), d_ce)
                excerpt = source_full_text[safe_s:safe_e].strip()
            else:
                excerpt = "[Фрагмент джерела тимчасово недоступний у сховищі MinIO]"

            span_score = min(1.0, round(0.75 + 0.05 * min(fp_cnt, 5), 4))
            results.append(
                WinnowingMatchCandidate(
                    document_id=doc_id_str,
                    source_title=doc.title,
                    source_url=doc.source_url,
                    user_norm_start=u_cs,
                    user_norm_end=u_ce,
                    source_char_start=d_cs,
                    source_char_end=d_ce,
                    similarity_score=span_score,
                    jaccard_score=jaccard,
                    matched_fingerprints=fp_cnt,
                    source_excerpt=excerpt,
                )
            )

    return results
