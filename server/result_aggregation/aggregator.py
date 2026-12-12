"""Result aggregation, span merging, source preservation, and neutral metric calculation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from server.bm25_gst.searcher import Bm25GstMatchCandidate
from server.document_processing.normalizer import NormalizedText
from server.winnowing.searcher import WinnowingMatchCandidate


@dataclass(slots=True)
class AggregatedMatch:
    """Unified match entry mapped back to original user text coordinates."""

    match_type: str  # 'lexical' | 'semantic'
    match_label: str  # Neutral Ukrainian label
    document_id: str
    source_title: str
    source_url: str
    user_char_start: int
    user_char_end: int
    source_char_start: int
    source_char_end: int
    similarity_score: float
    user_excerpt: str
    source_excerpt: str


@dataclass(slots=True)
class SourceSummary:
    """Aggregated statistics for a distinct matched corpus source."""

    document_id: str
    title: str
    url: str
    lexical_matches_count: int = 0
    semantic_matches_count: int = 0
    max_similarity_score: float = 0.0
    covered_chars: int = 0
    _spans: list[tuple[int, int]] = field(default_factory=list, repr=False)


@dataclass(slots=True)
class AggregationResult:
    """Complete aggregated metrics, sources, and ordered matches."""

    matches: list[AggregatedMatch]
    sources: list[SourceSummary]
    lexical_coverage_pct: float
    semantic_coverage_pct: float
    semantic_avg_similarity: float
    semantic_max_similarity: float
    overall_matched_coverage_pct: float
    methodology: dict[str, str]


def _union_length(intervals: list[tuple[int, int]]) -> int:
    """Compute total unique character length covered by possibly overlapping intervals."""
    valid = [(s, e) for s, e in intervals if e > s]
    if not valid:
        return 0
    valid.sort(key=lambda item: (item[0], item[1]))
    total = 0
    cur_s, cur_e = valid[0]
    for s, e in valid[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return total


def _overlap_length(span: tuple[int, int], intervals: list[tuple[int, int]]) -> int:
    """Compute character overlap between `span` and a list of intervals."""
    s_start, s_end = span
    if s_end <= s_start or not intervals:
        return 0
    clipped = [
        (max(s_start, iv_s), min(s_end, iv_e))
        for iv_s, iv_e in intervals
        if min(s_end, iv_e) > max(s_start, iv_s)
    ]
    return _union_length(clipped)


def _merge_same_source_matches(
    items: list[AggregatedMatch],
    lexical_max_gap: int = 4,
    semantic_max_gap: int = 4,
) -> list[AggregatedMatch]:
    """
    Merge overlapping or adjacent matches of the SAME (document_id, match_type),
    while preserving separate entries for different sources or match types.
    """
    if not items:
        return []

    grouped: dict[tuple[str, str], list[AggregatedMatch]] = {}
    for m in items:
        grouped.setdefault((m.document_id, m.match_type), []).append(m)

    merged_all: list[AggregatedMatch] = []
    for (_, match_type), group in grouped.items():
        max_char_gap = lexical_max_gap if match_type == "lexical" else semantic_max_gap
        group.sort(key=lambda m: (m.user_char_start, m.user_char_end))
        cur = group[0]
        for nxt in group[1:]:
            if nxt.user_char_start <= cur.user_char_end + max_char_gap:
                # Merge overlapping/adjacent spans for the same source & match type
                new_u_start = min(cur.user_char_start, nxt.user_char_start)
                new_u_end = max(cur.user_char_end, nxt.user_char_end)
                new_s_start = min(cur.source_char_start, nxt.source_char_start)
                new_s_end = max(cur.source_char_end, nxt.source_char_end)
                best_score = max(cur.similarity_score, nxt.similarity_score)
                # Combine excerpts cleanly without duplicating identical strings
                if nxt.source_excerpt and nxt.source_excerpt not in cur.source_excerpt:
                    combined_src_excerpt = f"{cur.source_excerpt} ... {nxt.source_excerpt}"
                else:
                    combined_src_excerpt = cur.source_excerpt
                cur = AggregatedMatch(
                    match_type=cur.match_type,
                    match_label=cur.match_label,
                    document_id=cur.document_id,
                    source_title=cur.source_title,
                    source_url=cur.source_url,
                    user_char_start=new_u_start,
                    user_char_end=new_u_end,
                    source_char_start=new_s_start,
                    source_char_end=new_s_end,
                    similarity_score=best_score,
                    user_excerpt=cur.user_excerpt,
                    source_excerpt=combined_src_excerpt,
                )
            else:
                merged_all.append(cur)
                cur = nxt
        merged_all.append(cur)

    return merged_all


def aggregate_results(
    original_text: str,
    normalized: NormalizedText,
    lexical_candidates: list[WinnowingMatchCandidate],
    semantic_candidates: list[Bm25GstMatchCandidate],
) -> AggregationResult:
    """
    Combine Winnowing and BM25+GST search candidates, map coordinates back to
    original user text, merge same-source overlaps without losing distinct sources, and
    compute separated neutral coverage indicators.
    """
    raw_lexical: list[AggregatedMatch] = []
    seen_exact: set[tuple[str, str, int, int]] = set()

    for lex in lexical_candidates:
        u_start, u_end = normalized.map_span(lex.user_norm_start, lex.user_norm_end)
        if u_end <= u_start:
            continue
        dedupe_key = (lex.document_id, "lexical", u_start, u_end)
        if dedupe_key in seen_exact:
            continue
        seen_exact.add(dedupe_key)
        raw_lexical.append(
            AggregatedMatch(
                match_type="lexical",
                match_label="Winnowing",
                document_id=lex.document_id,
                source_title=lex.source_title,
                source_url=lex.source_url,
                user_char_start=u_start,
                user_char_end=u_end,
                source_char_start=lex.source_char_start,
                source_char_end=lex.source_char_end,
                similarity_score=lex.similarity_score,
                user_excerpt=original_text[u_start:u_end],
                source_excerpt=lex.source_excerpt,
            )
        )

    merged_lexical = _merge_same_source_matches(raw_lexical)

    raw_semantic: list[AggregatedMatch] = []
    for sem in semantic_candidates:
        u_start, u_end = normalized.map_span(sem.user_norm_start, sem.user_norm_end)
        if u_end <= u_start:
            continue
        dedupe_key = (sem.document_id, "semantic", u_start, u_end)
        if dedupe_key in seen_exact:
            continue
        seen_exact.add(dedupe_key)
        raw_semantic.append(
            AggregatedMatch(
                match_type="semantic",
                match_label="BM25+GST",
                document_id=sem.document_id,
                source_title=sem.source_title,
                source_url=sem.source_url,
                user_char_start=u_start,
                user_char_end=u_end,
                source_char_start=sem.source_char_start,
                source_char_end=sem.source_char_end,
                similarity_score=sem.similarity_score,
                user_excerpt=original_text[u_start:u_end],
                source_excerpt=sem.source_excerpt,
            )
        )

    merged_semantic = _merge_same_source_matches(raw_semantic)
    merged_matches = merged_lexical + merged_semantic
    # Refresh user_excerpt after merging spans
    for m in merged_matches:
        m.user_excerpt = original_text[m.user_char_start : m.user_char_end]

    merged_matches.sort(
        key=lambda m: (m.user_char_start, m.user_char_end, 0 if m.match_type == "lexical" else 1)
    )

    total_chars = max(1, len(original_text))
    lexical_intervals = [
        (m.user_char_start, m.user_char_end) for m in merged_matches if m.match_type == "lexical"
    ]
    semantic_intervals = [
        (m.user_char_start, m.user_char_end) for m in merged_matches if m.match_type == "semantic"
    ]
    all_intervals = [(m.user_char_start, m.user_char_end) for m in merged_matches]

    lexical_coverage_pct = round(
        min(100.0, (_union_length(lexical_intervals) / total_chars) * 100.0), 2
    )
    semantic_coverage_pct = round(
        min(100.0, (_union_length(semantic_intervals) / total_chars) * 100.0), 2
    )
    overall_matched_coverage_pct = round(
        min(100.0, (_union_length(all_intervals) / total_chars) * 100.0), 2
    )

    sem_scores = [m.similarity_score for m in merged_matches if m.match_type == "semantic"]
    semantic_avg_similarity = round(sum(sem_scores) / len(sem_scores), 4) if sem_scores else 0.0
    semantic_max_similarity = round(max(sem_scores), 4) if sem_scores else 0.0

    # Build deduplicated source summaries
    source_map: dict[str, SourceSummary] = {}
    for m in merged_matches:
        if m.document_id not in source_map:
            source_map[m.document_id] = SourceSummary(
                document_id=m.document_id,
                title=m.source_title,
                url=m.source_url,
            )
        src = source_map[m.document_id]
        if m.match_type == "lexical":
            src.lexical_matches_count += 1
        else:
            src.semantic_matches_count += 1
        src.max_similarity_score = max(src.max_similarity_score, m.similarity_score)
        src._spans.append((m.user_char_start, m.user_char_end))

    sources = list(source_map.values())
    for src in sources:
        src.covered_chars = _union_length(src._spans)

    sources.sort(
        key=lambda s: (s.covered_chars, s.max_similarity_score),
        reverse=True,
    )

    methodology: dict[str, Any] = {
        "lexical_coverage_pct": (
            "Відношення сумарної довжини унікальних фрагментів тексту користувача, "
            "охоплених лексичними збігами (Winnowing + позиційне вирівнювання шинглів), "
            "до загальної довжини тексту (%)."
        ),
        "semantic_coverage_pct": (
            "Відношення сумарної довжини унікальних фрагментів тексту користувача, "
            "для яких виявлено семантично схожі фрагменти в корпусі за косинусною "
            "схожістю векторних подань речень, до загальної довжини тексту (%)."
        ),
        "semantic_similarity": (
            "Середня та максимальна косинусна схожість (0..1) серед знайдених "
            "семантично схожих фрагментів; не змішується з лексичним покриттям."
        ),
        "overall_matched_coverage_pct": (
            "Об'єднана частка унікальних символів тексту користувача, охоплених "
            "лексичними збігами або семантично схожими фрагментами. Показник має "
            "інформаційний характер і не є автоматичним висновком про плагіат."
        ),
    }

    return AggregationResult(
        matches=merged_matches,
        sources=sources,
        lexical_coverage_pct=lexical_coverage_pct,
        semantic_coverage_pct=semantic_coverage_pct,
        semantic_avg_similarity=semantic_avg_similarity,
        semantic_max_similarity=semantic_max_similarity,
        overall_matched_coverage_pct=overall_matched_coverage_pct,
        methodology=methodology,
    )
