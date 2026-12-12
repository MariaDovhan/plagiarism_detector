"""Path 2 search: PostgreSQL tsvector/GIN candidate retrieval + RKR-GST + sentence stem Jaccard."""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.bm25_gst.stemmer import (
    extract_content_stems,
    extract_content_stems_with_positions,
)
from server.db.models import CorpusDocument
from server.storage.minio_client import (
    MinIOStorage,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)

logger = logging.getLogger(__name__)

_SENT_SPLIT_RE = re.compile(r"[^.!?]+(?:[.!?]+|$)")


@dataclass(slots=True)
class Bm25GstMatchCandidate:
    """Match candidate found by BM25+GST (reordered blocks, inflections, or paraphrasing)."""

    document_id: str
    source_title: str
    source_url: str
    user_norm_start: int
    user_norm_end: int
    source_char_start: int
    source_char_end: int
    similarity_score: float
    source_excerpt: str


def _split_sentences(text: str) -> list[tuple[int, int, str]]:
    """Split text into trimmed (char_start, char_end, sentence_text) spans."""
    spans: list[tuple[int, int, str]] = []
    for m in _SENT_SPLIT_RE.finditer(text):
        s = m.start()
        e = m.end()
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e - s >= 30:
            spans.append((s, e, text[s:e]))
    return spans


def _gst_stem_blocks(
    user_stems: list[tuple[str, int, int]],
    doc_stems: list[tuple[str, int, int]],
    min_stems: int = 6,
) -> list[tuple[int, int, int, int, float]]:
    """
    Greedy String Tiling over content-stem sequences to detect copied or reordered
    blocks even when word endings/inflections or stopwords changed.
    Returns list of (u_cs, u_ce, d_cs, d_ce, score).
    """
    if len(user_stems) < min_stems or len(doc_stems) < min_stems:
        return []

    doc_index: dict[str, list[int]] = defaultdict(list)
    for d_idx, (st, _, _) in enumerate(doc_stems):
        doc_index[st].append(d_idx)

    u_used = [False] * len(user_stems)
    d_used = [False] * len(doc_stems)
    tiles: list[tuple[int, int, int, int, float]] = []

    u_idx = 0
    u_len = len(user_stems)
    d_len = len(doc_stems)
    while u_idx <= u_len - min_stems:
        if u_used[u_idx]:
            u_idx += 1
            continue
        st = user_stems[u_idx][0]
        best_len = 0
        best_d = -1
        for d_start in doc_index.get(st, ()):
            if d_used[d_start]:
                continue
            k = 0
            while (
                u_idx + k < u_len
                and d_start + k < d_len
                and not u_used[u_idx + k]
                and not d_used[d_start + k]
                and user_stems[u_idx + k][0] == doc_stems[d_start + k][0]
            ):
                k += 1
            if k > best_len:
                best_len = k
                best_d = d_start

        if best_len >= min_stems and best_d >= 0:
            for offset in range(best_len):
                u_used[u_idx + offset] = True
                d_used[best_d + offset] = True
            u_cs = user_stems[u_idx][1]
            u_ce = user_stems[u_idx + best_len - 1][2]
            d_cs = doc_stems[best_d][1]
            d_ce = doc_stems[best_d + best_len - 1][2]
            score = min(1.0, round(0.75 + 0.03 * min(best_len, 8), 4))
            tiles.append((u_cs, u_ce, d_cs, d_ce, score))
            u_idx += best_len
        else:
            u_idx += 1

    return tiles


def search_bm25_gst_matches(
    normalized_text: str,
    session: Session,
    storage: MinIOStorage,
    cfg: dict[str, Any],
) -> list[Bm25GstMatchCandidate]:
    """
    Execute BM25+GST search:
    1. Retrieve top candidate documents via PostgreSQL tsvector/GIN ranking.
    2. Run RKR-GST on content stems (catches reordered blocks & inflections).
    3. Run sentence-level stem containment/Jaccard (catches word reordering & light paraphrasing).
    """
    top_candidates = int(cfg.get("path2_top_candidates", 20))
    min_sent_stems = int(cfg.get("path2_min_sentence_stems", 6))
    containment_thr = float(cfg.get("path2_sentence_containment_threshold", 0.65))
    jaccard_thr = float(cfg.get("path2_sentence_jaccard_threshold", 0.45))
    gst_min_stems = int(cfg.get("path2_gst_min_stems", 6))

    user_stems_pos = extract_content_stems_with_positions(normalized_text)
    if len(user_stems_pos) < min_sent_stems:
        return []

    # Build OR tsquery from up to 60 most informative stems in user text
    stem_counts = Counter(st for st, _, _ in user_stems_pos if len(st) >= 4)
    query_stems = [st for st, _ in stem_counts.most_common(60)]
    if not query_stems:
        return []

    tsquery_str = " | ".join(query_stems)
    ts_query = func.to_tsquery("simple", tsquery_str)
    rank_expr = func.ts_rank_cd(CorpusDocument.search_vector, ts_query)

    stmt = (
        select(CorpusDocument)
        .where(
            CorpusDocument.index_status == "indexed",
            CorpusDocument.search_vector.is_not(None),
            CorpusDocument.search_vector.op("@@")(ts_query),
        )
        .order_by(rank_expr.desc())
        .limit(top_candidates)
    )
    candidate_docs = session.execute(stmt).scalars().all()
    if not candidate_docs:
        return []

    user_sentences = _split_sentences(normalized_text)
    user_sent_sets: list[tuple[int, int, set[str]]] = []
    for u_cs, u_ce, u_text in user_sentences:
        st_set = set(extract_content_stems(u_text))
        if len(st_set) >= min_sent_stems:
            user_sent_sets.append((u_cs, u_ce, st_set))

    results: list[Bm25GstMatchCandidate] = []
    for doc in candidate_docs:
        if not doc.minio_text_key:
            continue
        try:
            source_full_text = storage.get_text(doc.minio_text_key)
        except (StorageObjectNotFoundError, StorageUnavailableError) as exc:
            logger.warning("MinIO text unavailable for Path 2 doc_id=%s: %s", doc.id, exc)
            continue

        doc_id_str = str(doc.id)
        doc_stems_pos = extract_content_stems_with_positions(source_full_text)

        # 2a. RKR-GST over content stems
        gst_tiles = _gst_stem_blocks(user_stems_pos, doc_stems_pos, min_stems=gst_min_stems)
        for u_cs, u_ce, d_cs, d_ce, score in gst_tiles:
            results.append(
                Bm25GstMatchCandidate(
                    document_id=doc_id_str,
                    source_title=doc.title,
                    source_url=doc.source_url,
                    user_norm_start=u_cs,
                    user_norm_end=u_ce,
                    source_char_start=d_cs,
                    source_char_end=d_ce,
                    similarity_score=score,
                    source_excerpt=source_full_text[d_cs:d_ce].strip(),
                )
            )

        # 2b. Sentence-level stem containment + Jaccard
        if not user_sent_sets:
            continue
        doc_sentences = _split_sentences(source_full_text)
        doc_sent_sets: list[tuple[int, int, set[str]]] = []
        for d_cs, d_ce, d_text in doc_sentences:
            st_set = set(extract_content_stems(d_text))
            if len(st_set) >= min_sent_stems:
                doc_sent_sets.append((d_cs, d_ce, st_set))

        if not doc_sent_sets:
            continue

        # Inverted index from stem -> doc sentence indices for fast matching
        stem_to_dsents: dict[str, list[int]] = defaultdict(list)
        for d_idx, (_, _, d_set) in enumerate(doc_sent_sets):
            for st in d_set:
                stem_to_dsents[st].append(d_idx)

        for u_cs, u_ce, u_set in user_sent_sets:
            cand_counts: Counter[int] = Counter()
            for st in u_set:
                for d_idx in stem_to_dsents.get(st, ()):
                    cand_counts[d_idx] += 1

            best_score = 0.0
            best_d_span: tuple[int, int] | None = None
            for d_idx, common_cnt in cand_counts.most_common(5):
                if common_cnt < min_sent_stems:
                    break
                d_cs, d_ce, d_set = doc_sent_sets[d_idx]
                containment = common_cnt / min(len(u_set), len(d_set))
                jaccard = common_cnt / len(u_set | d_set)
                if containment >= containment_thr and jaccard >= jaccard_thr:
                    score = round((containment + jaccard) / 2.0, 4)
                    if score > best_score:
                        best_score = score
                        best_d_span = (d_cs, d_ce)

            if best_d_span is not None:
                d_cs, d_ce = best_d_span
                results.append(
                    Bm25GstMatchCandidate(
                        document_id=doc_id_str,
                        source_title=doc.title,
                        source_url=doc.source_url,
                        user_norm_start=u_cs,
                        user_norm_end=u_ce,
                        source_char_start=d_cs,
                        source_char_end=d_ce,
                        similarity_score=best_score,
                        source_excerpt=source_full_text[d_cs:d_ce].strip(),
                    )
                )

    return results
