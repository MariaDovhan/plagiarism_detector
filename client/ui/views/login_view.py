"""User login view styled after Plagiarism_detector.png."""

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


class LoginView(QWidget):
    """Centered login card with email, password, and error display."""

    login_submitted = Signal(str, str)
    switch_to_register = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        outer = QVBoxLayout(self)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)

        card = QFrame()
        card.setObjectName("AuthCard")
        card.setFixedWidth(440)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 28)
        card_layout.setSpacing(0)

        header_box = QVBoxLayout()
        header_box.setContentsMargins(28, 22, 28, 16)
        title = QLabel("Вхід")
        title.setObjectName("TitleLabel")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_box.addWidget(title)
        card_layout.addLayout(header_box)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet("background-color: #FFFFFF; max-height: 2px; border: none;")
        card_layout.addWidget(divider)

        form = QVBoxLayout()
        form.setContentsMargins(36, 26, 36, 10)
        form.setSpacing(8)

        email_lbl = QLabel("Електронна адреса")
        form.addWidget(email_lbl)

        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("student@kpi.ua")
        form.addWidget(self.email_input)

        form.addSpacing(10)

        pass_lbl = QLabel("Пароль")
        form.addWidget(pass_lbl)

        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("Введіть пароль")
        self.password_input.returnPressed.connect(self._on_submit)
        form.addWidget(self.password_input)

        form.addSpacing(8)

        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        form.addWidget(self.error_label)

        form.addSpacing(20)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.submit_btn = QPushButton("Увійти")
        self.submit_btn.setObjectName("PrimaryButton")
        self.submit_btn.setMinimumWidth(140)
        self.submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.submit_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(self.submit_btn)
        btn_row.addStretch(1)
        form.addLayout(btn_row)

        switch_row = QHBoxLayout()
        switch_row.addStretch(1)
        switch_btn = QPushButton("Немає облікового запису? Зареєструватися")
        switch_btn.setObjectName("GhostRowButton")
        switch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        switch_btn.clicked.connect(self.switch_to_register.emit)
        switch_row.addWidget(switch_btn)
        switch_row.addStretch(1)
        form.addSpacing(8)
        form.addLayout(switch_row)

        card_layout.addLayout(form)
        row.addWidget(card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)

    def _on_submit(self) -> None:
        self.clear_error()
        email = self.email_input.text().strip()
        password = self.password_input.text()
        if not email or "@" not in email:
            self.set_error("Введіть коректну електронну адресу.")
            return
        if not password:
            self.set_error("Введіть пароль.")
            return
        self.login_submitted.emit(email, password)

    def set_loading(self, loading: bool) -> None:
        self.submit_btn.setEnabled(not loading)
        self.submit_btn.setText("Вхід..." if loading else "Увійти")

    def set_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.hide()

    def reset_form(self) -> None:
        self.password_input.clear()
        self.clear_error()
        self.set_loading(False)
