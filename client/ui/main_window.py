"""Main application window coordinating views, QThread workers, session report cache, and WS."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from client.api_client.credential_store import CredentialStore
from client.api_client.http_client import ApiHttpClient
from client.api_client.workers import ApiWorker
from client.api_client.ws_client import CheckWebSocketWorker
from client.config import ClientSettings, get_client_settings
from client.ui.styles import APP_STYLESHEET
from client.ui.views.check_input_view import CheckInputView
from client.ui.views.history_view import HistoryView
from client.ui.views.login_view import LoginView
from client.ui.views.register_view import RegisterView
from client.ui.views.report_view import ReportView
from client.ui.widgets.header import HeaderBar
from client.ui.widgets.verification_banner import VerificationBanner


class MainWindow(QMainWindow):
    """Top-level desktop window managing navigation, auth state, report cache, and live checks."""

    _token_refreshed_signal = Signal(str)

    def __init__(
        self,
        settings: ClientSettings | None = None,
        credential_store: CredentialStore | None = None,
        *,
        auto_restore_session: bool = True,
    ) -> None:
        super().__init__()
        self.settings = settings or get_client_settings()
        self.credential_store = credential_store or CredentialStore()
        self._token_refreshed_signal.connect(self._on_access_token_refreshed)
        self.api = ApiHttpClient(
            self.settings,
            credential_store=self.credential_store,
            on_token_refreshed=self._token_refreshed_signal.emit,
        )

        self._user: dict[str, Any] | None = None
        self._checks_cache: list[dict[str, Any]] = []
        self._reports_cache: dict[str, dict[str, Any]] = {}
        self._ws_worker: CheckWebSocketWorker | None = None
        self._active_workers: set[ApiWorker] = set()
        self._nav_history: list[str] = []
        self._current_view_name = "login"

        self.setWindowTitle("Детектор плагіату академічних текстів")
        self.resize(1220, 820)
        self.setMinimumSize(960, 680)
        self.setStyleSheet(APP_STYLESHEET)

        root = QWidget()
        root.setObjectName("RootContainer")
        self.setCentralWidget(root)

        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.header = HeaderBar()
        self.header.back_clicked.connect(self._go_back)
        self.header.go_check_clicked.connect(self._open_check_input)
        self.header.go_history_clicked.connect(self._open_history)
        self.header.go_login_clicked.connect(lambda: self._navigate("login"))
        self.header.go_register_clicked.connect(lambda: self._navigate("register"))
        self.header.logout_clicked.connect(self._handle_logout)
        root_layout.addWidget(self.header)

        self.verification_banner = VerificationBanner()
        self.verification_banner.refresh_requested.connect(self._refresh_user_status)
        self.verification_banner.resend_requested.connect(self._resend_verification)
        self.verification_banner.token_submitted.connect(self._verify_email_token)
        self.verification_banner.hide()

        banner_wrap = QVBoxLayout()
        banner_wrap.setContentsMargins(36, 0, 36, 6)
        banner_wrap.addWidget(self.verification_banner)
        root_layout.addLayout(banner_wrap)

        self.stack = QStackedWidget()
        root_layout.addWidget(self.stack, 1)

        self.login_view = LoginView()
        self.register_view = RegisterView()
        self.check_input_view = CheckInputView(self.settings)
        self.report_view = ReportView()
        self.history_view = HistoryView()

        self._views: dict[str, QWidget] = {
            "login": self.login_view,
            "register": self.register_view,
            "check_input": self.check_input_view,
            "report": self.report_view,
            "history": self.history_view,
        }
        for view in self._views.values():
            self.stack.addWidget(view)

        # Wire view signals
        self.login_view.login_submitted.connect(self._handle_login)
        self.login_view.switch_to_register.connect(lambda: self._navigate("register"))

        self.register_view.register_submitted.connect(self._handle_register)
        self.register_view.switch_to_login.connect(lambda: self._navigate("login"))

        self.check_input_view.file_selected.connect(self._handle_file_extract)
        self.check_input_view.check_submitted.connect(self._handle_create_check)

        self.report_view.rename_requested.connect(self._handle_rename_check)

        self.history_view.open_check_requested.connect(self._handle_open_history_item)
        self.history_view.delete_checks_requested.connect(self._handle_delete_checks)

        self._navigate("login", record_history=False)
        if auto_restore_session:
            self._try_restore_session()

    def _run_worker(
        self,
        fn,
        *args: Any,
        on_success=None,
        on_error=None,
    ) -> ApiWorker:
        worker = ApiWorker(fn, *args)
        self._active_workers.add(worker)

        def _cleanup() -> None:
            self._active_workers.discard(worker)
            worker.deleteLater()

        if on_success is not None:
            worker.succeeded.connect(on_success)
        if on_error is not None:
            worker.failed.connect(on_error)
        worker.finished.connect(_cleanup)
        worker.start()
        return worker

    def _navigate(self, view_name: str, *, record_history: bool = True) -> None:
        if record_history and self._current_view_name != view_name:
            self._nav_history.append(self._current_view_name)
        self._current_view_name = view_name
        self.stack.setCurrentWidget(self._views[view_name])
        self._refresh_chrome()

    def _open_check_input(self) -> None:
        """Open clean text input screen when clicking 'Перевірити текст' in header."""
        self.check_input_view.reset_to_editor()
        self._navigate("check_input")

    def _go_back(self) -> None:
        """Navigate back using history stack, preserving HistoryView checkbox selections."""
        if self._nav_history:
            prev = self._nav_history.pop()
            self._navigate(prev, record_history=False)
            if prev == "history":
                self._fetch_checks()

    def _refresh_chrome(self) -> None:
        authenticated = self._user is not None
        email = str(self._user.get("email") or "") if self._user else ""
        is_verified = bool(self._user.get("is_verified")) if self._user else False

        can_go_back = bool(self._nav_history) and (
            authenticated or self._current_view_name == "register"
        )
        self.header.configure_state(
            authenticated=authenticated,
            current_view=self._current_view_name,
            user_email=email,
            can_go_back=can_go_back,
        )
        self.verification_banner.setVisible(authenticated and not is_verified)
        self.check_input_view.set_verified(is_verified)

    # --- Authentication & Verification ---

    def _handle_login(self, email: str, password: str) -> None:
        self.login_view.set_loading(True)

        def _ok(data: dict[str, Any]) -> None:
            self.login_view.reset_form()
            self._on_authenticated(data)

        def _err(msg: str, _code_num, _err_code) -> None:
            self.login_view.set_loading(False)
            self.login_view.set_error(msg)

        self._run_worker(self.api.login, email, password, on_success=_ok, on_error=_err)

    def _handle_register(self, email: str, password: str, accepted_terms: bool) -> None:
        self.register_view.set_loading(True)

        def _ok(data: dict[str, Any]) -> None:
            self.register_view.reset_form()
            self._on_authenticated(data)
            if data.get("verification_email_sent"):
                self.verification_banner.set_feedback("Лист підтвердження надіслано на вашу пошту.")

        def _err(msg: str, _code_num, _err_code) -> None:
            self.register_view.set_loading(False)
            self.register_view.set_error(msg)

        self._run_worker(
            self.api.register, email, password, accepted_terms, on_success=_ok, on_error=_err
        )

    def _on_access_token_refreshed(self, new_token: str) -> None:
        """Keep WebSocket worker synchronized with the latest RAM access token."""
        if self._ws_worker is not None:
            self._ws_worker.update_token(new_token)

    def _try_restore_session(self) -> None:
        """Silently restore user session on startup using refresh token from Windows Vault."""
        stored_rt = self.credential_store.load_refresh_token()
        if not stored_rt:
            return

        self.login_view.set_loading(True)

        def _ok(data: dict[str, Any]) -> None:
            self.login_view.reset_form()
            self._on_authenticated(data)

        def _err(msg: str, status_code, _err_code) -> None:
            self.login_view.set_loading(False)
            if status_code is None:
                # Server offline / network error: preserve refresh token in keyring
                self.login_view.set_error(msg)

        self._run_worker(self.api.refresh_session, stored_rt, on_success=_ok, on_error=_err)

    def _on_authenticated(self, auth_data: dict[str, Any]) -> None:
        token = str(auth_data["access_token"])
        self.api.set_token(token)
        refresh_token = auth_data.get("refresh_token")
        if refresh_token:
            self.credential_store.save_refresh_token(str(refresh_token))
        self._user = dict(auth_data["user"])
        self._reports_cache.clear()
        self._nav_history.clear()
        self.history_view.clear_selection()
        self.check_input_view.reset_to_editor()
        self._start_websocket(token)
        self._navigate("check_input", record_history=False)
        self._fetch_checks()

    def _handle_logout(self) -> None:
        def _finish(_res=None, *_extra) -> None:
            self._clear_session()

        if self.api.token or self.credential_store.load_refresh_token():
            self._run_worker(self.api.logout, on_success=_finish, on_error=_finish)
        else:
            self._clear_session()

    def _clear_session(self) -> None:
        self._stop_websocket()
        self.api.set_token(None)
        self.credential_store.delete_refresh_token()
        self._user = None
        self._checks_cache = []
        self._reports_cache.clear()
        self._nav_history.clear()
        self.history_view.clear_selection()
        self.check_input_view.reset_to_editor()
        self.header.set_ws_status(False, "")
        self._navigate("login", record_history=False)

    def _refresh_user_status(self) -> None:
        def _ok(profile: dict[str, Any]) -> None:
            self._user = profile
            self._refresh_chrome()
            if profile.get("is_verified"):
                QMessageBox.information(
                    self,
                    "Підтвердження завершено",
                    "Електронну адресу підтверджено. Тепер можна запускати перевірки!",
                )
            else:
                self.verification_banner.set_feedback(
                    "Адресу ще не підтверджено. Перевірте лист.", is_error=True
                )

        def _err(msg: str, status_code, _code) -> None:
            if status_code == 401:
                self._clear_session()
                return
            self.verification_banner.set_feedback(msg, is_error=True)

        self._run_worker(self.api.get_me, on_success=_ok, on_error=_err)

    def _resend_verification(self) -> None:
        def _ok(res: dict[str, Any]) -> None:
            self.verification_banner.set_feedback(str(res.get("message") or ""))
            if res.get("is_verified"):
                self._refresh_user_status()

        def _err(msg: str, _s, _c) -> None:
            self.verification_banner.set_feedback(msg, is_error=True)

        self._run_worker(self.api.resend_verification, on_success=_ok, on_error=_err)

    def _verify_email_token(self, token: str) -> None:
        def _ok(res: dict[str, Any]) -> None:
            self.verification_banner.token_input.clear()
            self.verification_banner.set_feedback(str(res.get("message") or ""))
            self._refresh_user_status()

        def _err(msg: str, _s, _c) -> None:
            self.verification_banner.set_feedback(msg, is_error=True)

        self._run_worker(self.api.verify_email_token, token, on_success=_ok, on_error=_err)

    # --- WebSocket Lifecycle & Resync ---

    def _start_websocket(self, token: str) -> None:
        self._stop_websocket()
        ws = CheckWebSocketWorker(token=token, settings=self.settings)
        ws.check_updated.connect(self._on_ws_check_update)
        ws.connection_state_changed.connect(self.header.set_ws_status)
        ws.reconnected.connect(self._on_ws_reconnected)
        ws.start()
        self._ws_worker = ws

    def _stop_websocket(self) -> None:
        if self._ws_worker is not None:
            self._ws_worker.stop()
            self._ws_worker.wait(1500)
            self._ws_worker.deleteLater()
            self._ws_worker = None

    def _on_ws_reconnected(self) -> None:
        # HTTP is source of truth after reconnect
        self._fetch_checks()
        active_id = self.check_input_view.active_check_id
        if active_id and self._current_view_name == "check_input":
            self._sync_monitored_check(active_id)

    def _on_ws_check_update(self, payload: dict[str, Any]) -> None:
        cid = str(payload.get("check_id") or "")
        status_val = str(payload.get("status") or "")
        stage = str(payload.get("stage") or "")
        stage_label = str(payload.get("stage_label") or stage)
        progress = int(payload.get("progress") or 0)
        error = payload.get("error")

        # Update cached list item with live progress and final metrics
        found = False
        for item in self._checks_cache:
            if item.get("check_id") == cid:
                item["status"] = status_val
                item["stage"] = stage
                item["stage_label"] = stage_label
                item["progress"] = progress
                item["error_message"] = error
                if payload.get("title"):
                    item["title"] = payload["title"]
                if payload.get("overall_matched_coverage_pct") is not None:
                    item["overall_matched_coverage_pct"] = payload["overall_matched_coverage_pct"]
                if payload.get("lexical_coverage_pct") is not None:
                    item["lexical_coverage_pct"] = payload["lexical_coverage_pct"]
                if payload.get("semantic_coverage_pct") is not None:
                    item["semantic_coverage_pct"] = payload["semantic_coverage_pct"]
                found = True
                break

        if not found:
            self._fetch_checks()
        elif self._current_view_name == "history":
            self.history_view.set_checks(self._checks_cache)

        was_monitoring = self.check_input_view.active_check_id == cid
        is_on_processing_tab = self._current_view_name == "check_input" and was_monitoring

        if was_monitoring:
            if status_val == "completed":
                # Reset processing view back to clean editor so Back returns to new-text input
                self.check_input_view.reset_to_editor()
                self._fetch_checks()
                # Only navigate to report automatically if user is currently on the processing tab
                if is_on_processing_tab:
                    self._load_and_show_report(cid)
            else:
                self.check_input_view.update_live_stage(
                    cid, status_val, stage_label, progress, error
                )

    # --- File Extraction & Checks ---

    def _handle_file_extract(self, path: Path) -> None:
        self.check_input_view.set_extracting(True)

        def _ok(res: dict[str, Any]) -> None:
            self.check_input_view.set_extracting(False)
            self.check_input_view.apply_extracted_text(str(res.get("extracted_text") or ""))

        def _err(msg: str, status_code, _code) -> None:
            self.check_input_view.set_extracting(False)
            if status_code == 401:
                self._clear_session()
                return
            self.check_input_view.set_error(msg)

        self._run_worker(self.api.extract_file_text, path, on_success=_ok, on_error=_err)

    def _handle_create_check(self, text: str) -> None:
        def _ok(summary: dict[str, Any]) -> None:
            cid = str(summary["check_id"])
            self._checks_cache.insert(0, summary)
            self.check_input_view.enter_processing_mode(
                check_id=cid,
                text=None,
                stage_label=str(summary.get("stage_label") or "У черзі на обробку..."),
                progress=int(summary.get("progress") or 0),
            )

        def _err(msg: str, status_code, err_code) -> None:
            if status_code == 401:
                self._clear_session()
                return
            if err_code == "email_not_verified":
                self._refresh_user_status()
            self.check_input_view.set_error(msg)

        self._run_worker(self.api.create_check, text, on_success=_ok, on_error=_err)

    def _sync_monitored_check(self, check_id: str) -> None:
        def _ok(detail: dict[str, Any]) -> None:
            status_val = str(detail.get("status") or "")
            if status_val == "completed":
                self.check_input_view.reset_to_editor()
                if self._current_view_name == "check_input":
                    self._load_and_show_report(check_id)
            else:
                self.check_input_view.enter_processing_mode(
                    check_id=check_id,
                    text=detail.get("original_text"),
                    stage_label=str(detail.get("stage_label") or status_val),
                    progress=int(detail.get("progress") or 0),
                    error_message=detail.get("error_message") if status_val == "failed" else None,
                )

        def _err(msg: str, _s, _c) -> None:
            self.check_input_view.set_error(msg)

        self._run_worker(self.api.get_check_detail, check_id, on_success=_ok, on_error=_err)

    # --- History & Reports ---

    def _open_history(self) -> None:
        """Open 'Мої звіти' via header button, resetting checkbox selections."""
        self.history_view.clear_selection()
        self._navigate("history")
        self._fetch_checks()

    def _fetch_checks(self) -> None:
        if self._user is None:
            return

        def _ok(items: list[dict[str, Any]]) -> None:
            self._checks_cache = list(items)
            self.history_view.set_checks(self._checks_cache)

        def _err(msg: str, status_code, _code) -> None:
            if status_code == 401:
                self._clear_session()
                return
            self.history_view.hint_label.setText(msg)

        self._run_worker(self.api.list_checks, on_success=_ok, on_error=_err)

    def _handle_open_history_item(self, check: dict[str, Any]) -> None:
        cid = str(check["check_id"])
        status_val = str(check.get("status") or "")

        if status_val == "completed":
            self._load_and_show_report(cid)
            return

        def _ok(detail: dict[str, Any]) -> None:
            d_status = str(detail.get("status") or "")
            if d_status == "completed":
                self._load_and_show_report(cid)
                return
            self.check_input_view.enter_processing_mode(
                check_id=cid,
                text=detail.get("original_text") or "",
                stage_label=str(detail.get("stage_label") or d_status),
                progress=int(detail.get("progress") or 0),
                error_message=detail.get("error_message") if d_status == "failed" else None,
            )
            self._navigate("check_input")

        def _err(msg: str, _s, _c) -> None:
            QMessageBox.warning(self, "Помилка відкриття", msg)

        self._run_worker(self.api.get_check_detail, cid, on_success=_ok, on_error=_err)

    def _load_and_show_report(self, check_id: str) -> None:
        """Display report immediately from local session cache if available, else fetch via HTTP."""
        cached = self._reports_cache.get(check_id)
        if cached is not None:
            self.report_view.load_report(cached)
            self._navigate("report")
            return

        def _ok(report: dict[str, Any]) -> None:
            self._reports_cache[check_id] = report
            self.report_view.load_report(report)
            self._navigate("report")

        def _err(msg: str, status_code, _c) -> None:
            if status_code == 401:
                self._clear_session()
                return
            QMessageBox.warning(self, "Помилка завантаження звіту", msg)

        self._run_worker(self.api.get_check_report, check_id, on_success=_ok, on_error=_err)

    def _handle_rename_check(self, check_id: str, new_title: str) -> None:
        def _ok(summary: dict[str, Any]) -> None:
            updated_title = str(summary.get("title") or new_title)
            if check_id in self._reports_cache:
                self._reports_cache[check_id]["title"] = updated_title
            for item in self._checks_cache:
                if item.get("check_id") == check_id:
                    item["title"] = updated_title
                    break
            self._fetch_checks()

        def _err(msg: str, _s, _c) -> None:
            QMessageBox.warning(self, "Помилка перейменування", msg)

        self._run_worker(self.api.rename_check, check_id, new_title, on_success=_ok, on_error=_err)

    def _handle_delete_checks(self, check_ids: list[str]) -> None:
        def _delete_batch(ids: list[str]) -> list[str]:
            for cid in ids:
                self.api.delete_check(cid)
            return ids

        def _ok(deleted_ids: list[str]) -> None:
            for cid in deleted_ids:
                self._reports_cache.pop(cid, None)
            if self.check_input_view.active_check_id in deleted_ids:
                self.check_input_view.reset_to_editor()
            self.history_view.clear_selection()
            self._fetch_checks()

        def _err(msg: str, _s, _c) -> None:
            self._fetch_checks()
            QMessageBox.warning(self, "Помилка видалення", msg)

        self._run_worker(_delete_batch, check_ids, on_success=_ok, on_error=_err)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_websocket()
        super().closeEvent(event)
