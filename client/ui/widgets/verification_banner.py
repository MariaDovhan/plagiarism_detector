"""Banner prompting unverified users to verify email before launching checks."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class VerificationBanner(QFrame):
    """Displays email verification reminder, resend, status refresh, and token submission."""

    refresh_requested = Signal()
    resend_requested = Signal()
    token_submitted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VerificationBanner")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 10, 16, 10)
        outer.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.info_label = QLabel(
            "Електронну адресу ще не підтверджено. Запуск нових перевірок заблоковано, "
            "доки ви не перейдете за посиланням із листа або не введете токен підтвердження."
        )
        self.info_label.setWordWrap(True)
        top_row.addWidget(self.info_label, 1)

        self.refresh_btn = QPushButton("Оновити статус")
        self.refresh_btn.setObjectName("SecondaryButton")
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh_requested.emit)
        top_row.addWidget(self.refresh_btn)

        self.resend_btn = QPushButton("Надіслати лист повторно")
        self.resend_btn.setObjectName("SecondaryButton")
        self.resend_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resend_btn.clicked.connect(self.resend_requested.emit)
        top_row.addWidget(self.resend_btn)

        outer.addLayout(top_row)

        token_row = QHBoxLayout()
        token_row.setSpacing(8)

        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText("Вставте токен підтвердження з листа (за потреби)")
        token_row.addWidget(self.token_input, 1)

        self.verify_btn = QPushButton("Підтвердити")
        self.verify_btn.setObjectName("PrimaryButton")
        self.verify_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.verify_btn.clicked.connect(self._on_submit_token)
        token_row.addWidget(self.verify_btn)

        self.feedback_label = QLabel("")
        self.feedback_label.setObjectName("MutedLabel")
        token_row.addWidget(self.feedback_label)

        outer.addLayout(token_row)

    def _on_submit_token(self) -> None:
        tok = self.token_input.text().strip()
        if tok:
            self.token_submitted.emit(tok)

    def set_feedback(self, text: str, is_error: bool = False) -> None:
        color = "#C62828" if is_error else "#2E6B52"
        self.feedback_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self.feedback_label.setText(text)
