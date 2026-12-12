"""Desktop client entrypoint for `poetry run run-client`."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from client.config import get_client_settings
from client.ui.main_window import MainWindow


def run() -> None:
    """Launch the PySide6 desktop application."""
    app = QApplication(sys.argv)
    app.setApplicationName("Детектор плагіату")
    window = MainWindow(settings=get_client_settings())
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run()
