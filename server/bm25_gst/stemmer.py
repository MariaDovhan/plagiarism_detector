"""Lightweight Ukrainian/English stemmer and stopword filter for Path 2 search."""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"[^\W\d_]{3,}", flags=re.UNICODE)

# Common Ukrainian and English function words that should not drive similarity
_STOPWORDS: frozenset[str] = frozenset(
    {
        # Ukrainian
        "але", "або", "без", "більш", "був", "буде", "будуть", "була", "були", "було",
        "бути", "вам", "вами", "вас", "ваш", "ваша", "ваше", "ваші", "вже", "від", "він",
        "вона", "вони", "воно", "все", "всі", "всіх", "для", "до", "дуже", "его", "ж",
        "за", "завдяки", "зараз", "згідно", "зі", "зокрема", "із", "інші", "інших", "його",
        "її", "їх", "коли", "котрий", "крім", "лише", "має", "мають", "між", "може",
        "можуть", "можна", "на", "над", "навіть", "нам", "нас", "наш", "не", "необхідно",
        "нижче", "ній", "них", "ніж", "однак", "оскільки", "основі", "під", "після",
        "по", "при", "про", "проте", "разом", "року", "років", "сам", "саме", "свої",
        "своїх", "себе", "серед", "та", "так", "також", "такі", "таким", "там", "те",
        "теж", "тим", "тих", "того", "тоді", "той", "тому", "тут", "у", "усі", "усіх",
        "хоча", "це", "цей", "цих", "цього", "цьому", "через", "чи", "чого", "чому",
        "що", "щоб", "щодо", "яка", "яке", "який", "які", "яких", "якщо", # English
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
        "been", "being", "have", "has", "had", "not", "but", "can", "will", "would",
        "could", "should", "may", "might", "into", "onto", "upon", "about", "above",
        "below", "between", "through", "during", "before", "after", "which", "while",
        "where", "when", "what", "who", "whom", "whose", "such", "than", "then", "also",
        "more", "most", "other", "some", "any", "all", "each", "both", "their", "there",
        "these", "those", "they", "them", "its", "our", "your",
    }
)

# Ordered longest-first Ukrainian inflectional suffixes
_UK_SUFFIXES: tuple[str, ...] = (
    "уванням", "юванням", "ування", "ювання", "анням", "янням", "енням", "інням",
    "остями", "остях", "ами", "ями", "ові", "еві", "єві", "ого", "его", "ому", "ему",
    "ою", "ею", "єю", "их", "ім", "ій", "ій", "ах", "ях", "ів", "їв",
    "увати", "ювати", "ати", "яти", "ити", "іти", "тися", "ться",
    "ують", "юють", "ають", "яють", "ять", "уть", "ють", "емо", "ємо", "ите", "іте",
    "ний", "ній", "на", "не", "ні", "ну", "но",
    "ість", "ості", "ств", "ання", "яння", "ення", "іння",
    "ий", "ій", "а", "я", "о", "е", "и", "і", "у", "ю", "ь",
)

_EN_SUFFIXES: tuple[str, ...] = (
    "ations", "ation", "ments", "ment", "ness", "ities", "ity", "ing", "ied", "ies",
    "ed", "es", "ly", "s",
)


def stem_word(word: str) -> str:
    """Reduce a lowercase Ukrainian or English word to a compact stem."""
    w = word.lower().replace("’", "'").replace("ʼ", "'").strip("'")
    if len(w) <= 3:
        return w
    is_cyrillic = "а" <= w[0] <= "я" or w[0] in "іїєґ"
    suffixes = _UK_SUFFIXES if is_cyrillic else _EN_SUFFIXES
    for suf in suffixes:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def extract_content_stems(text: str) -> list[str]:
    """Extract ordered non-stopword stems from text."""
    stems: list[str] = []
    for m in _WORD_RE.finditer(text):
        raw = m.group(0).lower()
        if raw in _STOPWORDS:
            continue
        st = stem_word(raw)
        if len(st) >= 3 and st not in _STOPWORDS:
            stems.append(st)
    return stems


def extract_content_stems_with_positions(text: str) -> list[tuple[str, int, int]]:
    """Extract (stem, char_start, char_end) for all non-stopword tokens in text."""
    out: list[tuple[str, int, int]] = []
    for m in _WORD_RE.finditer(text):
        raw = m.group(0).lower()
        if raw in _STOPWORDS:
            continue
        st = stem_word(raw)
        if len(st) >= 3 and st not in _STOPWORDS:
            out.append((st, m.start(), m.end()))
    return out


def build_tsvector_text(text: str, max_tokens: int = 12000) -> str:
    """Build space-separated stemmed text for PostgreSQL `to_tsvector('simple', ...)`."""
    stems = extract_content_stems(text)
    if len(stems) > max_tokens:
        stems = stems[:max_tokens]
    return " ".join(stems)
