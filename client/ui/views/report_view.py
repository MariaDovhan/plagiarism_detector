"""Report view displaying highlighted user text, neutral metrics, and hover-linked sources."""

from __future__ import annotations

import datetime as dt
import html
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QColor,
    QMouseEvent,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from client.ui.widgets.circular_gauge import CircularGaugeWidget

_COLOR_LEXICAL = QColor("#FF9E9E")
_COLOR_SEMANTIC = QColor("#FFF08A")
_COLOR_BOTH = QColor("#FFCA80")

_STYLE_SOURCE_NORMAL = (
    "QFrame#SourceItemCard {"
    "  background-color: #FFFFFF;"
    "  border: 1px solid #DFEFE7;"
    "  border-radius: 8px;"
    "}"
)
_STYLE_SOURCE_HOVERED = (
    "QFrame#SourceItemCard {"
    "  background-color: #C8F7E0;"
    "  border: 2px solid #2E7D5B;"
    "  border-radius: 8px;"
    "}"
)


class SourceItemCard(QFrame):
    """Source card with clickable hyperlink on the right panel and text-hover highlighting."""

    def __init__(
        self,
        key: str,
        url: str,
        title_text: str,
        stats_text: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.url = url
        self._highlighted = False
        self.setObjectName("SourceItemCard")
        self.setStyleSheet(_STYLE_SOURCE_NORMAL)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(3)

        self.label = QLabel(title_text)
        self.label.setWordWrap(True)
        self.label.setStyleSheet("background: transparent; border: none; color: #16241E;")
        layout.addWidget(self.label)

        self.link_label = QLabel()
        self.link_label.setWordWrap(True)
        self.link_label.setStyleSheet("background: transparent; border: none; font-size: 12px;")
        if url:
            safe_url = html.escape(url, quote=True)
            self.link_label.setTextFormat(Qt.TextFormat.RichText)
            self.link_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            self.link_label.setOpenExternalLinks(True)
            self.link_label.setCursor(Qt.CursorShape.PointingHandCursor)
            self.link_label.setToolTip("Натисніть, щоб відкрити джерело у браузері")
            self.link_label.setText(
                f'<a href="{safe_url}" style="color:#1B6B4A; text-decoration:underline;">'
                f"{safe_url} ↗</a>"
            )
            layout.addWidget(self.link_label)

        self.stats_label = QLabel(stats_text)
        self.stats_label.setStyleSheet(
            "background: transparent; border: none; color: #4A6358; font-size: 12px;"
        )
        layout.addWidget(self.stats_label)

    @property
    def is_highlighted(self) -> bool:
        return self._highlighted

    def set_highlighted(self, highlighted: bool) -> None:
        if self._highlighted == highlighted:
            return
        self._highlighted = highlighted
        self.setStyleSheet(_STYLE_SOURCE_HOVERED if highlighted else _STYLE_SOURCE_NORMAL)
        weight = "600" if highlighted else "400"
        color = "#0D3B26" if highlighted else "#16241E"
        self.label.setStyleSheet(
            f"background: transparent; border: none; color: {color}; font-weight: {weight};"
        )


class HighlightTextEdit(QTextEdit):
    """Read-only text view tracking exact character index under the mouse cursor and clicks."""

    hovered_char_changed = Signal(int)
    clicked_char = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._last_pos: int = -1

    def _emit_pos(self, pos: int) -> None:
        if pos != self._last_pos:
            self._last_pos = pos
            self.hovered_char_changed.emit(pos)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        super().mouseMoveEvent(event)
        pt = event.position().toPoint()
        doc_len = max(0, self.document().characterCount() - 1)
        if doc_len <= 0:
            self._emit_pos(-1)
            return

        cursor = self.cursorForPosition(pt)
        pos = cursor.position()
        if pos < 0 or pos >= doc_len:
            self._emit_pos(-1)
            return

        rect = self.cursorRect(cursor)
        next_cur = QTextCursor(cursor)
        next_cur.setPosition(min(doc_len, pos + 1))
        next_rect = self.cursorRect(next_cur)

        top = min(rect.top(), next_rect.top()) - 4
        bottom = max(rect.bottom(), next_rect.bottom()) + 4

        line_end_cur = QTextCursor(cursor)
        line_end_cur.movePosition(QTextCursor.MoveOperation.EndOfLine)
        line_end_rect = self.cursorRect(line_end_cur)

        if pt.y() < top or pt.y() > bottom or pt.x() > line_end_rect.right() + 8:
            self._emit_pos(-1)
            return

        self._emit_pos(pos)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        super().mousePressEvent(event)
        pt = event.position().toPoint()
        doc_len = max(0, self.document().characterCount() - 1)
        if doc_len <= 0:
            self.clicked_char.emit(-1)
            return
        cursor = self.cursorForPosition(pt)
        pos = cursor.position()
        if 0 <= pos < doc_len:
            self.clicked_char.emit(pos)
        else:
            self.clicked_char.emit(-1)

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self._emit_pos(-1)


class ReportView(QWidget):
    """Split-panel report view: highlighted text on left, metrics and sources on right."""

    rename_requested = Signal(str, str)  # check_id, new_title

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._check_id: str | None = None
        self._report: dict[str, Any] = {}
        self._matches: list[dict[str, Any]] = []
        self._highlighted_keys: set[str] = set()
        self._pinned_keys: set[str] = set()
        self._source_cards: list[SourceItemCard] = []

        outer = QHBoxLayout(self)
        outer.setContentsMargins(32, 10, 32, 24)
        outer.setSpacing(22)

        # Left panel: ONLY highlighted text
        left_card = QFrame()
        left_card.setObjectName("ReportCard")
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(20, 18, 20, 20)
        left_layout.setSpacing(12)

        left_header = QHBoxLayout()
        left_title = QLabel("Доданий текст:")
        left_title.setObjectName("SectionTitle")
        left_header.addWidget(left_title)
        left_header.addStretch(1)

        legend_lbl = QLabel(
            '<span style="background:#FF9E9E; padding:2px 6px; border-radius:4px;">'
            "Winnowing</span> &nbsp; "
            '<span style="background:#FFF08A; padding:2px 6px; border-radius:4px;">'
            "BM25+GST</span> &nbsp; "
            '<span style="background:#FFCA80; padding:2px 6px; border-radius:4px;">'
            "Спільно виявлений збіг</span>"
        )
        legend_lbl.setTextFormat(Qt.TextFormat.RichText)
        left_header.addWidget(legend_lbl)
        left_layout.addLayout(left_header)

        self.text_display = HighlightTextEdit()
        self.text_display.setObjectName("ReportTextArea")
        self.text_display.hovered_char_changed.connect(self._on_text_hovered)
        self.text_display.clicked_char.connect(self._on_text_clicked)
        left_layout.addWidget(self.text_display, 1)

        outer.addWidget(left_card, 3)

        # Right panel: Summary gauge, separated metrics, sources
        right_card = QFrame()
        right_card.setObjectName("WhitePanel")
        right_card.setMinimumWidth(340)
        right_card.setMaximumWidth(420)
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(22, 20, 22, 20)
        right_layout.setSpacing(10)

        self.date_label = QLabel("Звіт")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.date_label.setStyleSheet("font-size: 16px; font-weight: 500;")
        right_layout.addWidget(self.date_label)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.title_input = QLineEdit()
        self.title_input.setObjectName("ReportTitleInput")
        self.title_input.setPlaceholderText("Введіть назву")
        self.title_input.returnPressed.connect(self._on_save_title)
        title_row.addWidget(self.title_input, 1)

        self.save_title_btn = QPushButton("Зберегти")
        self.save_title_btn.setObjectName("SecondaryButton")
        self.save_title_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_title_btn.clicked.connect(self._on_save_title)
        title_row.addWidget(self.save_title_btn)
        right_layout.addLayout(title_row)

        results_heading = QLabel("Результати пошуку плагіату")
        results_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        results_heading.setStyleSheet("font-size: 17px; font-weight: 600; margin-top: 4px;")
        right_layout.addWidget(results_heading)

        gauge_caption = QLabel("Частка охопленого тексту")
        gauge_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        gauge_caption.setObjectName("MutedLabel")
        right_layout.addWidget(gauge_caption)

        gauge_center = QHBoxLayout()
        gauge_center.addStretch(1)
        self.gauge = CircularGaugeWidget()
        gauge_center.addWidget(self.gauge)
        gauge_center.addStretch(1)
        right_layout.addLayout(gauge_center)

        split_heading = QLabel("За видом збігу")
        split_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        split_heading.setStyleSheet("font-weight: 600; margin-top: 6px;")
        right_layout.addWidget(split_heading)

        # Winnowing (Path 1) bar — red
        lex_row = QHBoxLayout()
        self.lex_label = QLabel("Winnowing: 0%")
        lex_row.addWidget(self.lex_label)
        lex_row.addStretch(1)
        right_layout.addLayout(lex_row)

        self.lex_bar = QProgressBar()
        self.lex_bar.setRange(0, 100)
        self.lex_bar.setTextVisible(False)
        self.lex_bar.setStyleSheet(
            "QProgressBar { background:#E5ECE9; height:7px; border-radius:3px; }"
            "QProgressBar::chunk { background:#E53935; border-radius:3px; }"
        )
        right_layout.addWidget(self.lex_bar)

        # BM25+GST (Path 2) bar — yellow
        sem_row = QHBoxLayout()
        self.sem_label = QLabel("BM25+GST: 0%")
        sem_row.addWidget(self.sem_label)
        sem_row.addStretch(1)
        right_layout.addLayout(sem_row)

        self.sem_bar = QProgressBar()
        self.sem_bar.setRange(0, 100)
        self.sem_bar.setTextVisible(False)
        self.sem_bar.setStyleSheet(
            "QProgressBar { background:#E5ECE9; height:7px; border-radius:3px; }"
            "QProgressBar::chunk { background:#FBC02D; border-radius:3px; }"
        )
        right_layout.addWidget(self.sem_bar)

        sources_heading = QLabel("Джерела")
        sources_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sources_heading.setStyleSheet("font-weight: 600; margin-top: 8px;")
        right_layout.addWidget(sources_heading)

        self.sources_scroll = QScrollArea()
        self.sources_scroll.setWidgetResizable(True)
        self.sources_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sources_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sources_scroll.setStyleSheet(
            "QScrollArea, QWidget#SourcesContainer {"
            "  background: #F9FFFC;"
            "  border: 1px solid #DFEFE7;"
            "  border-radius: 8px;"
            "}"
        )

        self.sources_container = QWidget()
        self.sources_container.setObjectName("SourcesContainer")
        self.sources_layout = QVBoxLayout(self.sources_container)
        self.sources_layout.setContentsMargins(6, 6, 6, 6)
        self.sources_layout.setSpacing(6)
        self.sources_layout.addStretch(1)

        self.sources_scroll.setWidget(self.sources_container)
        right_layout.addWidget(self.sources_scroll, 1)

        outer.addWidget(right_card, 2)

    @property
    def source_cards(self) -> list[SourceItemCard]:
        """Return currently rendered source card widgets."""
        return list(self._source_cards)

    def load_report(self, report: dict[str, Any]) -> None:
        """Populate UI widgets from server report JSON."""
        self._report = report
        self._check_id = report.get("check_id")
        self._matches = list(report.get("matches") or [])
        self._highlighted_keys.clear()
        self._pinned_keys.clear()
        self._source_cards.clear()

        # Use check creation/start timestamp so report header matches default report title
        started_at_raw = report.get("created_at") or report.get("checked_at") or ""
        formatted_date = started_at_raw
        if started_at_raw:
            try:
                parsed = dt.datetime.fromisoformat(str(started_at_raw).replace("Z", "+00:00"))
                formatted_date = parsed.astimezone().strftime("%d.%m.%Y %H:%M")
            except ValueError:
                pass
        self.date_label.setText(f"Звіт {formatted_date}")
        self.title_input.setText(str(report.get("title") or ""))

        metrics = report.get("metrics") or {}
        overall_pct = float(metrics.get("overall_matched_coverage_pct") or 0.0)
        lex_pct = float(metrics.get("lexical_coverage_pct") or 0.0)
        sem_pct = float(metrics.get("semantic_coverage_pct") or 0.0)

        self.gauge.set_value(overall_pct)
        self.lex_label.setText(f"Winnowing: {lex_pct:.1f}%")
        self.lex_bar.setValue(int(round(min(100.0, lex_pct))))

        self.sem_label.setText(f"BM25+GST: {sem_pct:.1f}%")
        self.sem_bar.setValue(int(round(min(100.0, sem_pct))))

        # Populate and highlight original text
        orig_text = str(report.get("original_text") or "")
        self.text_display.setPlainText(orig_text)
        self._apply_highlights(orig_text, self._matches)

        # Clear and rebuild source cards on the right
        while self.sources_layout.count() > 0:
            item = self.sources_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        sources = list(report.get("sources") or [])
        if not sources:
            empty_lbl = QLabel("Збігів із документами локального корпусу не знайдено.")
            empty_lbl.setWordWrap(True)
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_lbl.setStyleSheet("color: #546E63; padding: 18px; border: none;")
            self.sources_layout.addWidget(empty_lbl)
            self.sources_layout.addStretch(1)
        else:
            for idx, src in enumerate(sources, start=1):
                doc_id = str(src.get("document_id") or "")
                title = str(src.get("title") or "Без назви")
                url = str(src.get("url") or "")
                lex_cnt = int(src.get("lexical_matches_count") or 0)
                sem_cnt = int(src.get("semantic_matches_count") or 0)
                if lex_cnt > 0 and sem_cnt > 0:
                    dot = "🟠"
                elif lex_cnt > 0:
                    dot = "🔴"
                else:
                    dot = "🟡"
                title_text = f"{dot} Джерело {idx}: {title}"
                stats_text = f"Winnowing: {lex_cnt} • BM25+GST: {sem_cnt}"
                card = SourceItemCard(
                    key=doc_id or url,
                    url=url,
                    title_text=title_text,
                    stats_text=stats_text,
                )
                self._source_cards.append(card)
                self.sources_layout.addWidget(card)
            self.sources_layout.addStretch(1)

    def _apply_highlights(self, orig_text: str, matches: list[dict[str, Any]]) -> None:
        n = len(orig_text)
        if n == 0 or not matches:
            return

        # Track per-character coverage mask: 1 = lexical, 2 = semantic, 3 = both
        mask = bytearray(n)
        for m in matches:
            s = max(0, min(n, int(m.get("user_char_start") or 0)))
            e = max(s, min(n, int(m.get("user_char_end") or 0)))
            bit = 1 if m.get("match_type") == "lexical" else 2
            for pos in range(s, e):
                mask[pos] |= bit

        cursor = self.text_display.textCursor()
        idx = 0
        while idx < n:
            val = mask[idx]
            if val == 0:
                idx += 1
                continue
            end = idx + 1
            while end < n and mask[end] == val:
                end += 1

            fmt = QTextCharFormat()
            if val == 1:
                fmt.setBackground(_COLOR_LEXICAL)
            elif val == 2:
                fmt.setBackground(_COLOR_SEMANTIC)
            elif val == 3:
                fmt.setBackground(_COLOR_BOTH)
            else: 
                fmt.setBackground(QColor("#000"))

            cursor.setPosition(idx)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(fmt)
            idx = end

    def _keys_at_pos(self, pos: int) -> set[str]:
        matched_keys: set[str] = set()
        if pos >= 0:
            for m in self._matches:
                s = int(m.get("user_char_start") or 0)
                e = int(m.get("user_char_end") or 0)
                if s <= pos < e:
                    key = str(m.get("document_id") or m.get("source_url") or "")
                    if key:
                        matched_keys.add(key)
        return matched_keys

    def _apply_card_highlights(self, keys: set[str], *, scroll_to_first: bool = False) -> None:
        if keys == self._highlighted_keys:
            return
        self._highlighted_keys = set(keys)

        first_matched_card: SourceItemCard | None = None
        for card in self._source_cards:
            is_hit = card.key in keys
            card.set_highlighted(is_hit)
            if is_hit and first_matched_card is None:
                first_matched_card = card

        if scroll_to_first and first_matched_card is not None:
            self.sources_scroll.ensureWidgetVisible(first_matched_card)

    def _on_text_hovered(self, pos: int) -> None:
        """Highlight corresponding source card(s) on hover unless a source is pinned by click."""
        if self._pinned_keys:
            return
        matched_keys = self._keys_at_pos(pos)
        self._apply_card_highlights(matched_keys, scroll_to_first=bool(matched_keys))

    def _on_text_clicked(self, pos: int) -> None:
        """Pin highlighted source card(s) on click until clicking elsewhere."""
        matched_keys = self._keys_at_pos(pos)
        self._pinned_keys = matched_keys
        self._apply_card_highlights(matched_keys, scroll_to_first=bool(matched_keys))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        super().mousePressEvent(event)
        if self._pinned_keys:
            self._pinned_keys.clear()
            self._apply_card_highlights(set(), scroll_to_first=False)

    def _on_save_title(self) -> None:
        if not self._check_id:
            return
        new_title = self.title_input.text().strip()
        if new_title:
            self.rename_requested.emit(self._check_id, new_title)
