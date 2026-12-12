"""Custom QPainter circular percentage gauge for neutral coverage metrics."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget


class CircularGaugeWidget(QWidget):
    """Draws a smooth ring indicator displaying coverage percentage (0..100%)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value: float = 0.0
        self.setFixedSize(116, 116)

    def set_value(self, value: float) -> None:
        self._value = max(0.0, min(100.0, float(value)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(12, 12, self.width() - 24, self.height() - 24)
        track_pen = QPen(QColor("#D5EAE0"), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawArc(rect, 0, 360 * 16)

        if self._value >= 60:
            arc_color = QColor("#E53935")
        elif self._value >= 25:
            arc_color = QColor("#EF8C17")
        else:
            arc_color = QColor("#3E8366")

        if self._value > 0:
            arc_pen = QPen(arc_color, 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            span_angle = -int(round((self._value / 100.0) * 360 * 16))
            painter.drawArc(rect, 90 * 16, span_angle)

        painter.setPen(QColor("#16241E"))
        font = QFont("Segoe UI", 16, QFont.Weight.DemiBold)
        painter.setFont(font)
        label = (
            f"{self._value:.0f}%" if self._value >= 1 or self._value == 0 else f"{self._value:.1f}%"
        )
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
