"""Top navigation header with back arrow, view links, user logout, and green logo."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class LogoWidget(QWidget):
    """Two-line dark-green script logo 'plagiarism / detector'."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(116, 40)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#1B4D3E"))
        font = QFont("Segoe Script", 10, QFont.Weight.DemiBold)
        font.setItalic(True)
        painter.setFont(font)
        painter.drawText(QRect(0, 0, 116, 20), Qt.AlignmentFlag.AlignCenter, "plagiarism")
        painter.drawText(QRect(0, 18, 116, 20), Qt.AlignmentFlag.AlignCenter, "detector")


class HeaderBar(QWidget):
    """Application top bar adapting controls for authenticated vs guest states."""

    back_clicked = Signal()
    go_check_clicked = Signal()
    go_history_clicked = Signal()
    go_login_clicked = Signal()
    go_register_clicked = Signal()
    logout_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(64)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 10, 24, 6)
        layout.setSpacing(14)

        self.back_btn = QPushButton("←")
        self.back_btn.setObjectName("BackButton")
        self.back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_btn.setToolTip("Назад")
        self.back_btn.clicked.connect(self.back_clicked.emit)
        layout.addWidget(self.back_btn)

        self.ws_status_label = QLabel("")
        self.ws_status_label.setObjectName("MutedLabel")
        layout.addWidget(self.ws_status_label)

        layout.addStretch(1)

        self.user_email_label = QLabel("")
        self.user_email_label.setObjectName("MutedLabel")
        layout.addWidget(self.user_email_label)

        self.check_nav_btn = QPushButton("Перевірити текст")
        self.check_nav_btn.setObjectName("NavLinkButton")
        self.check_nav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_nav_btn.clicked.connect(self.go_check_clicked.emit)
        layout.addWidget(self.check_nav_btn)

        self.history_nav_btn = QPushButton("Мої звіти")
        self.history_nav_btn.setObjectName("NavLinkButton")
        self.history_nav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.history_nav_btn.clicked.connect(self.go_history_clicked.emit)
        layout.addWidget(self.history_nav_btn)

        self.login_nav_btn = QPushButton("Вхід")
        self.login_nav_btn.setObjectName("NavLinkButton")
        self.login_nav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.login_nav_btn.clicked.connect(self.go_login_clicked.emit)
        layout.addWidget(self.login_nav_btn)

        self.register_nav_btn = QPushButton("Реєстрація")
        self.register_nav_btn.setObjectName("NavLinkButton")
        self.register_nav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.register_nav_btn.clicked.connect(self.go_register_clicked.emit)
        layout.addWidget(self.register_nav_btn)

        self.logout_btn = QPushButton("Вийти")
        self.logout_btn.setObjectName("SecondaryButton")
        self.logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logout_btn.clicked.connect(self.logout_clicked.emit)
        layout.addWidget(self.logout_btn)

        self.logo = LogoWidget()
        layout.addWidget(self.logo)

    def configure_state(
        self,
        *,
        authenticated: bool,
        current_view: str,
        user_email: str = "",
        can_go_back: bool = False,
    ) -> None:
        """Update visible navigation links depending on current screen and auth state."""
        self.back_btn.setVisible(can_go_back)
        self.user_email_label.setVisible(authenticated and bool(user_email))
        self.user_email_label.setText(user_email)
        if not authenticated:
            self.ws_status_label.setText("")
            self.ws_status_label.hide()

        self.logout_btn.setVisible(authenticated)
        self.check_nav_btn.setVisible(authenticated and current_view != "check_input")
        self.history_nav_btn.setVisible(authenticated and current_view != "history")

        self.login_nav_btn.setVisible(not authenticated and current_view != "login")
        self.register_nav_btn.setVisible(not authenticated and current_view != "register")

    def set_ws_status(self, connected: bool, message: str) -> None:
        if connected or not message:
            self.ws_status_label.setText("")
            self.ws_status_label.hide()
            return
        dot = "●"
        color = "#C62828"
        self.ws_status_label.setText(f'<span style="color:{color};">{dot}</span> {message}')
        self.ws_status_label.show()
