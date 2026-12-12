"""Check history ('Мої звіти') view with real-time updates and multi-select deletion."""

from __future__ import annotations

import datetime as dt
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class HistoryView(QWidget):
    """Displays all user checks with live status updates, view action, and multi-deletion."""

    open_check_requested = Signal(dict)  # check summary dict
    delete_checks_requested = Signal(list)  # list[str] of check_ids

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checks: list[dict[str, Any]] = []
        self._selected_check_ids: set[str] = set()
        self._row_checkboxes: dict[str, QCheckBox] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 10, 36, 22)
        outer.setSpacing(12)

        card = QFrame()
        card.setObjectName("CardFrame")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(28, 22, 28, 24)
        card_layout.setSpacing(14)

        header_row = QHBoxLayout()
        header_row.addStretch(1)
        title = QLabel("Мої звіти")
        title.setObjectName("TitleLabel")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_row.addWidget(title)
        header_row.addStretch(1)
        card_layout.addLayout(header_row)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet("background-color: #FFFFFF; max-height: 2px; border: none;")
        card_layout.addWidget(divider)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QWidget#RowsContainer { background: transparent; }")

        self.rows_container = QWidget()
        self.rows_container.setObjectName("RowsContainer")
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(4, 6, 4, 6)
        self.rows_layout.setSpacing(12)
        self.rows_layout.addStretch(1)

        self.scroll.setWidget(self.rows_container)
        card_layout.addWidget(self.scroll, 1)

        outer.addWidget(card, 1)

        bottom_row = QHBoxLayout()
        self.hint_label = QLabel("")
        self.hint_label.setObjectName("MutedLabel")
        bottom_row.addWidget(self.hint_label)
        bottom_row.addStretch(1)

        self.delete_btn = QPushButton("Видалити")
        self.delete_btn.setObjectName("PrimaryButton")
        self.delete_btn.setMinimumWidth(140)
        self.delete_btn.setEnabled(False)
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.clicked.connect(self._on_delete_clicked)
        bottom_row.addWidget(self.delete_btn)
        outer.addLayout(bottom_row)

    @property
    def selected_check_ids(self) -> set[str]:
        """Return currently selected check IDs."""
        return set(self._selected_check_ids)

    def clear_selection(self) -> None:
        """Uncheck all rows and clear selection state."""
        self._selected_check_ids.clear()
        for checkbox in self._row_checkboxes.values():
            checkbox.blockSignals(True)
            checkbox.setChecked(False)
            checkbox.blockSignals(False)
        self._update_delete_state()

    def set_checks(self, checks: list[dict[str, Any]]) -> None:
        """Rebuild list of check rows preserving valid selections."""
        self._checks = list(checks)
        self._row_checkboxes.clear()

        while self.rows_layout.count() > 0:
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not self._checks:
            self._selected_check_ids.clear()
            empty_label = QLabel(
                "У вас ще немає жодної перевірки.\n"
                "Перейдіть на вкладку «Перевірити текст», щоб створити перший звіт."
            )
            empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_label.setStyleSheet("color: #4D6A5E; font-size: 15px; padding: 48px;")
            self.rows_layout.addWidget(empty_label)
            self.rows_layout.addStretch(1)
            self._update_delete_state()
            return

        existing_ids = {str(c.get("check_id")) for c in self._checks}
        self._selected_check_ids.intersection_update(existing_ids)

        for check in self._checks:
            row_widget = self._build_row(check)
            self.rows_layout.addWidget(row_widget)

        self.rows_layout.addStretch(1)
        self._update_delete_state()

    def _build_row(self, check: dict[str, Any]) -> QFrame:
        check_id = str(check.get("check_id"))
        status_val = str(check.get("status") or "")
        stage_label = str(check.get("stage_label") or status_val)
        progress = int(check.get("progress") or 0)
        title = str(check.get("title") or "Звіт")

        created_raw = str(check.get("created_at") or "")
        date_str = ""
        if created_raw:
            try:
                parsed = dt.datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                date_str = parsed.astimezone().strftime("%d.%m.%Y %H:%M")
            except ValueError:
                date_str = ""

        row = QFrame()
        row.setObjectName("HistoryRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(20, 12, 16, 12)
        layout.setSpacing(14)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("font-size: 15px; font-weight: 500; color: #16241E;")
        info_col.addWidget(title_lbl)

        if status_val in {"queued", "processing"}:
            sub_text = f"Виконується ({progress}%): {stage_label} • {date_str}"
            sub_color = "#2E6B52"
        elif status_val == "failed":
            err = str(check.get("error_message") or "Помилка перевірки")
            sub_text = f"Не завершено: {err[:90]} • {date_str}"
            sub_color = "#C62828"
        else:
            cov = float(check.get("overall_matched_coverage_pct") or 0.0)
            lex = float(check.get("lexical_coverage_pct") or 0.0)
            sem = float(check.get("semantic_coverage_pct") or 0.0)
            sub_text = (
                f"Завершено ({date_str}) • Охоплення: {cov:.1f}% "
                f"(лекс.: {lex:.1f}%, семант.: {sem:.1f}%)"
            )
            sub_color = "#546E63"

        sub_lbl = QLabel(sub_text)
        sub_lbl.setWordWrap(True)
        sub_lbl.setStyleSheet(f"font-size: 12px; color: {sub_color};")
        info_col.addWidget(sub_lbl)

        layout.addLayout(info_col, 1)

        view_btn = QPushButton("Переглянути")
        view_btn.setObjectName("GhostRowButton")
        view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        view_btn.clicked.connect(lambda _=False, c=check: self.open_check_requested.emit(c))
        layout.addWidget(view_btn)

        checkbox = QCheckBox()
        checkbox.setObjectName("RowSelectBox")
        checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        checkbox.setChecked(check_id in self._selected_check_ids)
        checkbox.toggled.connect(
            lambda checked, cid=check_id: self._on_checkbox_toggled(cid, checked)
        )
        self._row_checkboxes[check_id] = checkbox
        layout.addWidget(checkbox)

        return row

    def _on_checkbox_toggled(self, check_id: str, checked: bool) -> None:
        if checked:
            self._selected_check_ids.add(check_id)
        else:
            self._selected_check_ids.discard(check_id)
        self._update_delete_state()

    def _update_delete_state(self) -> None:
        count = len(self._selected_check_ids)
        self.delete_btn.setEnabled(count > 0)
        self.hint_label.setText(f"Обрано: {count}" if count > 1 else "")

    def _on_delete_clicked(self) -> None:
        if not self._selected_check_ids:
            return
        ids_to_delete = list(self._selected_check_ids)
        if len(ids_to_delete) == 1:
            prompt = "Ви впевнені, що хочете видалити обрану перевірку та її звіт?"
        else:
            prompt = f"Ви впевнені, що хочете видалити обрані перевірки ({len(ids_to_delete)} шт.)?"

        reply = QMessageBox.question(
            self,
            "Підтвердження видалення",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.delete_checks_requested.emit(ids_to_delete)
