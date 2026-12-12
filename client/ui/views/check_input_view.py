"""Text input, file upload, validation, and live processing stage view."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from client.config import ClientSettings


class CheckInputView(QWidget):
    """
    Main text submission view supporting manual input, file extraction (.txt/.docx/.pdf),
    inline Ukrainian error messages, and live WebSocket processing status display.
    """

    file_selected = Signal(Path)
    check_submitted = Signal(str)
    new_check_requested = Signal()

    def __init__(self, settings: ClientSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._is_verified = True
        self._active_check_id: str | None = None
        self._is_extracting = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 12, 36, 24)
        outer.setSpacing(14)

        card = QFrame()
        card.setObjectName("CardFrame")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 18, 24, 22)
        card_layout.setSpacing(12)

        top_row = QHBoxLayout()
        self.field_title = QLabel("Поле для вводу тексту")
        self.field_title.setObjectName("SectionTitle")
        top_row.addWidget(self.field_title)

        top_row.addStretch(1)

        self.char_count_label = QLabel("0 символів")
        self.char_count_label.setObjectName("MutedLabel")
        top_row.addWidget(self.char_count_label)

        top_row.addSpacing(10)

        self.upload_btn = QPushButton("Завантажити з файлу")
        self.upload_btn.setObjectName("PrimaryButton")
        self.upload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.upload_btn.clicked.connect(self._open_file_dialog)
        top_row.addWidget(self.upload_btn)

        card_layout.addLayout(top_row)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setObjectName("TextInputArea")
        self.text_edit.setPlaceholderText(
            "Вставте або введіть академічний текст (від 300 до 500 000 символів) "
            "чи завантажте файл .txt, .docx або .pdf (з текстовим шаром)"
        )
        self.text_edit.textChanged.connect(self._on_text_changed)
        card_layout.addWidget(self.text_edit, 1)

        outer.addWidget(card, 1)

        # Bottom status + action bar matching panels 2-4 and 6-8
        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(6, 0, 6, 0)
        bottom_row.setSpacing(16)

        status_col = QVBoxLayout()
        status_col.setSpacing(6)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        status_col.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedWidth(360)
        self.progress_bar.hide()
        status_col.addWidget(self.progress_bar)

        bottom_row.addLayout(status_col, 1)

        self.new_check_btn = QPushButton("Нова перевірка")
        self.new_check_btn.setObjectName("SecondaryButton")
        self.new_check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_check_btn.clicked.connect(self._on_new_check)
        self.new_check_btn.hide()
        bottom_row.addWidget(self.new_check_btn)

        self.submit_btn = QPushButton("Перевірити текст")
        self.submit_btn.setObjectName("PrimaryButton")
        self.submit_btn.setMinimumWidth(190)
        self.submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.submit_btn.clicked.connect(self._on_submit)
        bottom_row.addWidget(self.submit_btn)

        outer.addLayout(bottom_row)
        self._refresh_button_state()

    @property
    def active_check_id(self) -> str | None:
        return self._active_check_id

    def set_verified(self, verified: bool) -> None:
        self._is_verified = verified
        self._refresh_button_state()

    def _on_text_changed(self) -> None:
        if self._active_check_id is None:
            self.clear_error()
        text = self.text_edit.toPlainText()
        self.char_count_label.setText(f"{len(text.strip())} символів")
        self._refresh_button_state()

    def _refresh_button_state(self) -> None:
        if self._active_check_id is not None:
            self.submit_btn.setEnabled(False)
            self.upload_btn.setEnabled(False)
            self.text_edit.setReadOnly(True)
            return

        self.text_edit.setReadOnly(self._is_extracting)
        self.upload_btn.setEnabled(not self._is_extracting)
        has_text = bool(self.text_edit.toPlainText().strip())
        self.submit_btn.setEnabled(has_text and self._is_verified and not self._is_extracting)

    def _open_file_dialog(self) -> None:
        self.clear_error()
        file_str, _ = QFileDialog.getOpenFileName(
            self,
            "Оберіть документ для перевірки",
            "",
            "Документи (*.txt *.docx *.pdf);;Усі файли (*.*)",
        )
        if not file_str:
            return
        path = Path(file_str)
        ext = path.suffix.lower()
        if ext not in {".txt", ".docx", ".pdf"}:
            self.set_error(
                "Не вдалося отримати текст з файлу: непідтримуваний формат. "
                "Завантажте документ формату .txt, .docx чи .pdf (з текстовим шаром)."
            )
            return
        try:
            size = path.stat().st_size
        except OSError:
            self.set_error("Не вдалося прочитати обраний файл.")
            return
        if size > self.settings.max_file_size_bytes:
            max_mb = self.settings.max_file_size_bytes // (1024 * 1024)
            self.set_error(f"Розмір файлу перевищує максимально допустимий ліміт ({max_mb} МБ).")
            return
        if size == 0:
            self.set_error("Обраний файл порожній.")
            return
        self.file_selected.emit(path)

    def set_extracting(self, extracting: bool) -> None:
        self._is_extracting = extracting
        if extracting:
            self.set_stage_message("Витягування тексту з файлу...", progress=None)
        else:
            if self._active_check_id is None:
                self.status_label.hide()
                self.progress_bar.hide()
        self._refresh_button_state()

    def apply_extracted_text(self, text: str) -> None:
        self.clear_error()
        self.text_edit.setPlainText(text)

    def _on_submit(self) -> None:
        self.clear_error()
        text = self.text_edit.toPlainText().strip()
        if len(text) < self.settings.min_text_length:
            self.set_error(
                f"Неможливо виявити збіги: мінімальна кількість символів "
                f"{self.settings.min_text_length}, внесіть зміни до тексту "
                "чи завантажте новий документ."
            )
            return
        if len(text) > self.settings.max_text_length:
            self.set_error(
                f"Неможливо виявити збіги: максимальна кількість символів "
                f"{self.settings.max_text_length}, внесіть зміни до тексту "
                "чи завантажте новий документ."
            )
            return
        if not self._is_verified:
            self.set_error("Підтвердьте електронну адресу перед запуском перевірки.")
            return
        self.submit_btn.setEnabled(False)
        self.check_submitted.emit(text)

    def _on_new_check(self) -> None:
        self.reset_to_editor()
        self.new_check_requested.emit()

    def enter_processing_mode(
        self,
        check_id: str,
        text: str | None,
        stage_label: str,
        progress: int,
        error_message: str | None = None,
    ) -> None:
        """Switch UI into live monitoring mode for an active or failed check."""
        self._active_check_id = check_id
        if text is not None:
            self.text_edit.setPlainText(text)
        self.new_check_btn.show()
        if error_message:
            self.set_error(error_message)
            self.progress_bar.hide()
        else:
            self.clear_error()
            self.set_stage_message(stage_label, progress=progress)
        self._refresh_button_state()

    def update_live_stage(
        self, check_id: str, status_val: str, stage_label: str, progress: int, error: str | None
    ) -> None:
        if self._active_check_id != check_id:
            return
        if status_val == "failed":
            self.progress_bar.hide()
            self.set_error(
                error
                or "Сталася помилка під час пошуку збігів, спробуйте, будь ласка, ще раз пізніше."
            )
            return
        self.set_stage_message(stage_label, progress=progress)

    def reset_to_editor(self) -> None:
        self._active_check_id = None
        self._is_extracting = False
        self.text_edit.clear()
        self.clear_error()
        self.status_label.hide()
        self.progress_bar.hide()
        self.new_check_btn.hide()
        self._refresh_button_state()

    def set_stage_message(self, message: str, progress: int | None) -> None:
        self.text_edit.setProperty("error", False)
        self.text_edit.style().unpolish(self.text_edit)
        self.text_edit.style().polish(self.text_edit)
        self.status_label.setObjectName("StageLabel")
        self.status_label.setStyleSheet("color: #1E4636; font-size: 15px; font-weight: 500;")
        self.status_label.setText(message)
        self.status_label.show()
        if progress is not None:
            self.progress_bar.setValue(max(0, min(100, progress)))
            self.progress_bar.show()
        else:
            self.progress_bar.hide()

    def set_error(self, message: str) -> None:
        self.text_edit.setProperty("error", True)
        self.text_edit.style().unpolish(self.text_edit)
        self.text_edit.style().polish(self.text_edit)
        self.status_label.setObjectName("ErrorLabel")
        self.status_label.setStyleSheet("color: #C62828; font-size: 13px; font-weight: 500;")
        self.status_label.setText(message)
        self.status_label.show()
        self.progress_bar.hide()
        self._refresh_button_state()

    def clear_error(self) -> None:
        self.text_edit.setProperty("error", False)
        self.text_edit.style().unpolish(self.text_edit)
        self.text_edit.style().polish(self.text_edit)
        if self._active_check_id is None and not self._is_extracting:
            self.status_label.setText("")
            self.status_label.hide()
