"""User registration view styled after Plagiarism_detector.png."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class RegisterView(QWidget):
    """Centered registration card with email, password, and terms acceptance checkbox."""

    register_submitted = Signal(str, str, bool)
    switch_to_login = Signal()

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
        title = QLabel("Реєстрація")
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

        form.addWidget(QLabel("Електронна адреса"))
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("student@kpi.ua")
        form.addWidget(self.email_input)

        form.addSpacing(10)
        form.addWidget(QLabel("Пароль"))
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("Мінімум 8 символів")
        self.password_input.returnPressed.connect(self._on_submit)
        form.addWidget(self.password_input)

        form.addSpacing(10)
        terms_row = QHBoxLayout()
        terms_row.setSpacing(6)
        self.terms_checkbox = QCheckBox("Я погоджуюся на")
        terms_row.addWidget(self.terms_checkbox)

        terms_link = QPushButton("умови використання системи")
        terms_link.setObjectName("GhostRowButton")
        terms_link.setStyleSheet(
            "text-decoration: underline; padding: 0; font-size: 12px; color: #3A5248;"
        )
        terms_link.setCursor(Qt.CursorShape.PointingHandCursor)
        terms_link.clicked.connect(self._show_terms_dialog)
        terms_row.addWidget(terms_link)
        terms_row.addStretch(1)
        form.addLayout(terms_row)

        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        form.addWidget(self.error_label)

        form.addSpacing(16)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.submit_btn = QPushButton("Зареєструватися")
        self.submit_btn.setObjectName("PrimaryButton")
        self.submit_btn.setMinimumWidth(160)
        self.submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.submit_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(self.submit_btn)
        btn_row.addStretch(1)
        form.addLayout(btn_row)

        switch_row = QHBoxLayout()
        switch_row.addStretch(1)
        switch_btn = QPushButton("Вже маєте обліковий запис? Увійти")
        switch_btn.setObjectName("GhostRowButton")
        switch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        switch_btn.clicked.connect(self.switch_to_login.emit)
        switch_row.addWidget(switch_btn)
        switch_row.addStretch(1)
        form.addSpacing(8)
        form.addLayout(switch_row)

        card_layout.addLayout(form)
        row.addWidget(card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)

    def _show_terms_dialog(self) -> None:
        QMessageBox.information(
            self,
            "Умови використання системи",
            "1. Завантажені тексти обробляються локально на сервері системи.\n"
            "2. Результати пошуку мають інформаційний характер і допомагають "
            "виявити текстові збіги та семантично схожі фрагменти.\n"
            "3. Для запуску перевірок необхідно підтвердити електронну адресу.",
        )

    def _on_submit(self) -> None:
        self.clear_error()
        email = self.email_input.text().strip()
        password = self.password_input.text()
        if not email or "@" not in email:
            self.set_error("Введіть коректну електронну адресу.")
            return
        if len(password) < 8:
            self.set_error("Пароль повинен містити щонайменше 8 символів.")
            return
        if not self.terms_checkbox.isChecked():
            self.set_error("Необхідно погодитися з умовами використання системи.")
            return
        self.register_submitted.emit(email, password, True)

    def set_loading(self, loading: bool) -> None:
        self.submit_btn.setEnabled(not loading)
        self.submit_btn.setText("Реєстрація..." if loading else "Зареєструватися")

    def set_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.hide()

    def reset_form(self) -> None:
        self.password_input.clear()
        self.terms_checkbox.setChecked(False)
        self.clear_error()
        self.set_loading(False)
