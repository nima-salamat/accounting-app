"""API connection, login, and pending-session approval screen."""
import os
import socket

try:
    import keyring
except ImportError:
    keyring = None

from PySide6.QtCore import Qt, QTimer, QSettings, Signal, Slot, QSize
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget, QProgressBar, QScrollArea, QSizePolicy,
    QLayout,
)

from client.api_client import AccountingApiClient
from client.ui.setup_wizard import SetupWizard
from client.ui.theme import set_design_config, stylesheet
from client.ui.icons import apply_button_icons, set_button_icon
from client.ui.worker import ApiWorker


class AuthPage(QWidget):
    authenticated = Signal(object)
    api_changed = Signal(object)
    theme_changed = Signal(str)

    def __init__(self, mode="light", parent=None):
        super().__init__(parent)
        self.mode = mode
        self.api = None
        self.local_settings = QSettings("AccountingApp", "DesktopClient")
        self.setup_required = False
        self._connection_state = "unknown"
        self._connection_check_pending = False
        self._restore_attempted_for_url = None
        self.pending_ticket = None
        self._poll_running = False
        self._workers = {}
        self.setObjectName("AuthRoot")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(10)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 4, 0, 4)
        content_layout.setSpacing(10)
        # Preserve the card's natural minimum height so a short viewport
        # scrolls the complete form instead of squeezing labels and controls.
        content_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        header = QHBoxLayout()
        header.addStretch(1)
        self.theme_button = QPushButton("☾  تم تاریک")
        self.theme_button.setToolTip("تغییر تم روشن / تاریک")
        self.theme_button.clicked.connect(self.toggle_theme)
        header.addWidget(self.theme_button)
        content_layout.addLayout(header)
        content_layout.addStretch(1)

        self.card = QFrame()
        self.card.setObjectName("AuthCard")
        # Expand with the available desktop viewport instead of relying on a
        # centered sizeHint, which kept the fields narrower than the window.
        self.card.setMinimumWidth(0)
        self.card.setMaximumWidth(1280)
        self.card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        card_layout = QHBoxLayout(self.card)
        card_layout.setContentsMargins(8, 8, 8, 8)
        card_layout.setSpacing(8)

        # A compact brand panel balances the wider form without changing the authentication flow.
        self.hero_panel = QFrame()
        self.hero_panel.setObjectName("AuthHero")
        self.hero_panel.setMinimumWidth(230)
        self.hero_panel.setMaximumWidth(260)
        hero_layout = QVBoxLayout(self.hero_panel)
        hero_layout.setContentsMargins(16, 20, 16, 18)
        hero_layout.setSpacing(10)

        brandmark = QLabel("A")
        brandmark.setObjectName("AuthBrandmark")
        brandmark.setFixedSize(60, 60)
        brandmark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_layout.addWidget(brandmark, 0, Qt.AlignmentFlag.AlignRight)

        hero_title = QLabel("حسابداری، منظم‌تر از همیشه")
        hero_title.setObjectName("AuthHeroTitle")
        hero_title.setWordWrap(True)
        hero_layout.addWidget(hero_title)

        hero_subtitle = QLabel("فروش، موجودی و گزارش‌های مالی را در یک محیط یکپارچه مدیریت کنید.")
        hero_subtitle.setObjectName("AuthHeroSubtitle")
        hero_subtitle.setWordWrap(True)
        hero_layout.addWidget(hero_subtitle)

        for feature_title, feature_detail in (
            ("اطلاعات یکپارچه", "داده‌های کسب‌وکار از یک سرور مرکزی دریافت می‌شوند."),
            ("دسترسی کنترل‌شده", "ورود کاربران و دستگاه‌ها تحت مدیریت مدیر سیستم است."),
            ("شروع امن", "حساب مدیر اولیه با رمز شخصی شما ساخته می‌شود."),
        ):
            feature = QFrame()
            feature.setObjectName("AuthFeature")
            feature_layout = QVBoxLayout(feature)
            feature_layout.setContentsMargins(9, 7, 9, 7)
            feature_layout.setSpacing(3)
            heading = QLabel(feature_title)
            heading.setObjectName("AuthFeatureTitle")
            detail = QLabel(feature_detail)
            detail.setObjectName("AuthFeatureSubtitle")
            detail.setWordWrap(True)
            feature_layout.addWidget(heading)
            feature_layout.addWidget(detail)
            hero_layout.addWidget(feature)

        hero_layout.addStretch(1)
        hero_footer = QLabel("Accounting App  ·  Desktop Client")
        hero_footer.setObjectName("AuthHeroFooter")
        hero_layout.addWidget(hero_footer)
        card_layout.addWidget(self.hero_panel)

        self.main_panel = QWidget()
        self.main_panel.setObjectName("AuthMainPanel")
        main_layout = QVBoxLayout(self.main_panel)
        main_layout.setContentsMargins(22, 18, 22, 18)
        main_layout.setSpacing(9)

        self.auth_eyebrow = QLabel("حساب کاربری شما")
        self.auth_eyebrow.setObjectName("AuthEyebrow")
        self.title = QLabel("ورود به حساب")
        self.title.setObjectName("AuthTitle")
        self.subtitle = QLabel("برای ادامه، به سرور حسابداری متصل شوید و با حساب خود وارد شوید.")
        self.subtitle.setObjectName("PageSubtitle")
        self.subtitle.setWordWrap(True)
        main_layout.addWidget(self.auth_eyebrow)
        main_layout.addWidget(self.title)
        main_layout.addWidget(self.subtitle)
        card_layout.addWidget(self.main_panel, 1)

        self.connection_panel = QFrame()
        self.connection_panel.setObjectName("AuthSection")
        connection_layout = QVBoxLayout(self.connection_panel)
        connection_layout.setContentsMargins(11, 9, 11, 9)
        connection_layout.setSpacing(7)
        connection_heading = QHBoxLayout()
        connection_title = QLabel("اتصال به سرور")
        connection_title.setObjectName("AuthSectionTitle")
        connection_hint = QLabel("IP یا دامنه به‌همراه پورت")
        connection_hint.setObjectName("PageSubtitle")
        connection_heading.addWidget(connection_title)
        connection_heading.addStretch(1)
        connection_heading.addWidget(connection_hint)
        connection_layout.addLayout(connection_heading)
        configured_url = os.environ.get("ACCOUNTING_APP_API_URL")
        last_server_url = self.local_settings.value("last_server_url", "", type=str)
        self.server_url = QLineEdit(configured_url or last_server_url or "http://127.0.0.1:8000")
        self.server_url.setObjectName("AuthInput")
        self.server_url.setPlaceholderText("https://accounting.example.com یا http://192.168.1.10:8000")
        self.server_url.setClearButtonEnabled(True)
        self.server_url.editingFinished.connect(self._store_server_url)
        connect_row = QHBoxLayout()
        connect_row.setSpacing(8)
        connect_row.addWidget(self.server_url, 1)
        self.connect_button = QPushButton("اتصال")
        self.connect_button.setObjectName("AuthConnectButton")
        self.connect_button.clicked.connect(self.connect_server)
        connect_row.addWidget(self.connect_button)
        connection_layout.addLayout(connect_row)
        self.server_status = QLabel("●  هنوز به سروری وصل نشده‌اید")
        self.server_status.setObjectName("AuthConnectionStatus")
        connection_layout.addWidget(self.server_status)
        main_layout.addWidget(self.connection_panel)

        self.login_form = QWidget()
        self.login_form.setObjectName("AuthForm")
        login_layout = QFormLayout(self.login_form)
        login_layout.setContentsMargins(2, 2, 2, 2)
        login_layout.setHorizontalSpacing(14)
        login_layout.setVerticalSpacing(8)
        login_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        login_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.username = QLineEdit()
        self.username.setObjectName("AuthInput")
        self.username.setPlaceholderText("نام کاربری")
        self.password = QLineEdit()
        self.password.setObjectName("AuthInput")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("رمز عبور")
        self.password.returnPressed.connect(self.login)
        password_row = QWidget(self.login_form)
        password_row_layout = QHBoxLayout(password_row)
        password_row_layout.setContentsMargins(0, 0, 0, 0)
        password_row_layout.setSpacing(6)
        password_row_layout.addWidget(self.password, 1)
        self.password_visibility_button = QPushButton()
        self.password_visibility_button.setCheckable(True)
        self.password_visibility_button.setFixedSize(34, 34)
        self.password_visibility_button.setIconSize(QSize(18, 18))
        self.password_visibility_button.setAccessibleName("نمایش رمز عبور")
        self.password_visibility_button.setToolTip("نمایش یا مخفی‌کردن رمز عبور")
        set_button_icon(self.password_visibility_button, "eye", mode)
        self.password_visibility_button.toggled.connect(self._set_password_visibility)
        password_row_layout.addWidget(self.password_visibility_button)
        self.client_name = QLineEdit(socket.gethostname() or "Desktop client")
        self.client_name.setObjectName("AuthInput")
        self.client_name.setPlaceholderText("نام این دستگاه")
        login_layout.addRow("نام کاربری", self.username)
        login_layout.addRow("رمز عبور", password_row)
        login_layout.addRow("نام دستگاه", self.client_name)
        main_layout.addWidget(self.login_form)

        self.remember_session_checkbox = QCheckBox("ورود خودکار در اجرای بعدی")
        self.remember_session_checkbox.setObjectName("AuthRemember")
        self.remember_session_checkbox.setChecked(
            self.local_settings.value("remember_session", True, type=bool)
        )
        self.remember_session_checkbox.toggled.connect(self._remember_setting_changed)
        main_layout.addWidget(self.remember_session_checkbox)

        self.login_button = QPushButton("ورود به محیط کار   ←")
        self.login_button.setObjectName("AuthLoginButton")
        self.login_button.setMinimumHeight(48)
        self.login_button.clicked.connect(self.login)
        main_layout.addWidget(self.login_button)
        self.setup_button = QPushButton("شروع راه‌اندازی و ساخت مدیر   ←")
        self.setup_button.setObjectName("AuthSetupButton")
        self.setup_button.setMinimumHeight(46)
        self.setup_button.clicked.connect(self.open_setup_wizard)
        self.setup_button.hide()
        main_layout.addWidget(self.setup_button)

        # Explicit focus order is stable even though the password row contains
        # a nested widget and an icon-only button.
        QWidget.setTabOrder(self.server_url, self.connect_button)
        QWidget.setTabOrder(self.connect_button, self.username)
        QWidget.setTabOrder(self.username, self.password)
        QWidget.setTabOrder(self.password, self.password_visibility_button)
        QWidget.setTabOrder(self.password_visibility_button, self.client_name)
        QWidget.setTabOrder(self.client_name, self.remember_session_checkbox)
        QWidget.setTabOrder(self.remember_session_checkbox, self.login_button)
        QWidget.setTabOrder(self.login_button, self.setup_button)
        self.username.returnPressed.connect(
            lambda: self.password.setFocus(Qt.FocusReason.TabFocusReason)
        )
        self.login_button.setDefault(True)

        self.pending_panel = QFrame()
        self.pending_panel.setObjectName("Card")
        pending_layout = QVBoxLayout(self.pending_panel)
        self.pending_icon = QLabel("◷")
        self.pending_icon.setObjectName("AuthPendingIcon")
        self.pending_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pending_label = QLabel("در انتظار تأیید مدیر")
        self.pending_label.setObjectName("AuthPendingTitle")
        self.pending_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pending_detail = QLabel("درخواست ورود برای این دستگاه ثبت شد. پس از تأیید مدیر، اتصال خودکار ادامه پیدا می‌کند.")
        self.pending_detail.setWordWrap(True)
        self.pending_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pending_progress = QProgressBar()
        self.pending_progress.setRange(0, 0)
        self.cancel_pending_button = QPushButton("لغو انتظار")
        self.cancel_pending_button.clicked.connect(self.cancel_pending)
        pending_layout.addWidget(self.pending_icon)
        pending_layout.addWidget(self.pending_label)
        pending_layout.addWidget(self.pending_detail)
        pending_layout.addWidget(self.pending_progress)
        pending_layout.addWidget(self.cancel_pending_button)
        self.pending_panel.hide()
        main_layout.addWidget(self.pending_panel)

        self.message = QLabel()
        self.message.setObjectName("AuthMessage")
        self.message.setWordWrap(True)
        main_layout.addWidget(self.message)
        main_layout.addStretch(1)
        content_layout.addWidget(self.card)
        content_layout.addStretch(2)
        # Scroll instead of clipping login controls on short or high-DPI displays.
        scroll_area = QScrollArea(self)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setWidget(content)
        outer.addWidget(scroll_area, 1)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(2500)
        self.poll_timer.timeout.connect(self.poll_activation)
        self.setStyleSheet(stylesheet(mode))
        self._refresh_auth_controls()
        self.connect_server()

    def _refresh_auth_controls(self):
        """Apply one coherent UI state after every connection/session transition."""
        connected = self._connection_state == "ready"
        pending = self.pending_ticket is not None
        show_login = connected and not self.setup_required and not pending
        show_setup = connected and self.setup_required and not pending

        self.login_form.setVisible(show_login)
        self.remember_session_checkbox.setVisible(show_login)
        self.login_button.setVisible(show_login)
        self.setup_button.setVisible(show_setup)
        self.pending_panel.setVisible(pending)

    def _set_connect_busy(self, busy):
        """Show connection progress without toggling Qt's disabled-button paint path."""
        self.connect_button.setProperty("busy", bool(busy))
        # The adjacent status line already communicates progress. Keep the
        # button label and geometry stable while only its busy state changes.
        self.connect_button.setToolTip(
            "در حال بررسی وضعیت سرور" if busy else "بررسی اتصال و وضعیت راه‌اندازی سرور"
        )
        style = self.connect_button.style()
        style.unpolish(self.connect_button)
        style.polish(self.connect_button)
        self.connect_button.update()

    def _set_password_visibility(self, visible):
        """Toggle password display without modifying the credential value."""
        self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.password_visibility_button.setAccessibleName(
            "مخفی‌کردن رمز عبور" if visible else "نمایش رمز عبور"
        )
        set_button_icon(self.password_visibility_button, "eye_slash" if visible else "eye", self.mode)

    def set_mode(self, mode):
        self.mode = mode
        self.setStyleSheet(stylesheet(mode))
        self.theme_button.setText("☀  تم روشن" if mode == "dark" else "☾  تم تاریک")
        apply_button_icons(self, mode)

    def toggle_theme(self):
        next_mode = "light" if self.mode == "dark" else "dark"
        self.set_mode(next_mode)
        self.theme_changed.emit(next_mode)

    def _run(self, operation, success, *, failure=None, busy=None):
        worker = ApiWorker(operation, parent=self)
        self._workers[worker.ticket] = worker
        worker.succeeded.connect(success)
        worker.failed.connect(failure or self._default_failure)
        worker.finished.connect(lambda: self._cleanup(worker.ticket))
        if busy:
            busy.setEnabled(False)
        worker.start()
        if busy:
            ticket = worker.ticket
            worker.finished.connect(lambda: busy.setEnabled(True))

    @staticmethod
    def _display_error(error):
        """Show the API's parsed user-facing detail instead of its request path."""
        detail = getattr(error, "detail", None)
        return str(detail).strip() if detail else str(error)

    @Slot(str, object)
    def _default_failure(self, _ticket, error):
        self.message.setText(self._display_error(error))
        self.server_status.setText("●  اتصال یا درخواست ناموفق بود")

    def _cleanup(self, ticket):
        worker = self._workers.pop(ticket, None)
        if worker:
            worker.deleteLater()

    def connect_server(self):
        # Ignore repeated clicks while one request is already in flight.
        # Keep the button enabled so Qt does not switch to a different disabled
        # native style for the duration of a routine network request.
        if self._connection_check_pending:
            return

        self._connection_state = "checking"
        self._refresh_auth_controls()
        self.stop_pending()
        self.message.clear()
        try:
            api = AccountingApiClient(self.server_url.text().strip())
        except ValueError as exc:
            self._connection_state = "error"
            self._set_connect_busy(False)
            self._refresh_auth_controls()
            self.server_status.setText("●  نشانی سرور معتبر نیست")
            self.message.setText(str(exc))
            return

        self.api = api
        self.local_settings.setValue("last_server_url", api.base_url)
        self.local_settings.sync()
        self._restore_attempted_for_url = None
        self.api_changed.emit(api)
        self._connection_check_pending = True
        self._set_connect_busy(True)
        self.server_status.setProperty("connected", False)
        self.server_status.style().unpolish(self.server_status)
        self.server_status.style().polish(self.server_status)
        self.server_status.setText("●  در حال بررسی سرور...")

        def check():
            return api.setup_status()

        self._run(
            check,
            self._connection_ready,
            failure=self._connection_failed,
        )

    @Slot(str, object)
    def _connection_ready(self, _ticket, payload):
        self._connection_check_pending = False
        self._set_connect_busy(False)
        self._connection_state = "ready"
        self.setup_required = bool(payload.get("setup_required"))
        self._refresh_auth_controls()
        self.auth_eyebrow.setText("شروع امن برنامه" if self.setup_required else "حساب کاربری شما")
        self.title.setText("راه‌اندازی اولیه" if self.setup_required else "ورود به حساب")
        self.subtitle.setText(
            "برای شروع، اطلاعات کسب‌وکار و حساب مدیر اصلی را در چند گام ثبت کنید."
            if self.setup_required else
            "برای ادامه، به سرور متصل شوید و با حساب کاربری خود وارد شوید."
        )
        self.server_status.setText("●  سرور آماده است")
        self.server_status.setProperty("connected", True)
        self.server_status.style().unpolish(self.server_status)
        self.server_status.style().polish(self.server_status)
        if self.api is not None:
            self._run(
                self.api.get_appearance_settings,
                self._appearance_loaded,
                failure=lambda _ticket, _error: None,
            )
        self._attempt_restore_session()

    @Slot(str, object)
    def _connection_failed(self, _ticket, error):
        self._connection_check_pending = False
        self._set_connect_busy(False)
        self._connection_state = "error"
        self._refresh_auth_controls()
        self.server_status.setProperty("connected", False)
        self.server_status.style().unpolish(self.server_status)
        self.server_status.style().polish(self.server_status)
        self.server_status.setText("●  سرور در دسترس نیست")
        self.message.setText(self._display_error(error))

    @staticmethod
    def _keyring_account(server_url):
        return str(server_url or "").strip().rstrip("/")

    def _store_server_url(self):
        """Remember the last valid API endpoint independently of session persistence."""
        candidate = self.server_url.text().strip()
        if not candidate:
            return
        try:
            normalized = AccountingApiClient(candidate).base_url
        except ValueError:
            return
        self.local_settings.setValue("last_server_url", normalized)
        self.local_settings.sync()

    def _remember_setting_changed(self, enabled):
        self.local_settings.setValue("remember_session", bool(enabled))
        self.local_settings.sync()
        if not enabled:
            self.clear_remembered_session()
        else:
            self._restore_attempted_for_url = None
            if self.api is not None:
                self._attempt_restore_session()

    def clear_remembered_session(self):
        """Delete stored credentials for the current and last-used endpoints."""
        if keyring is None:
            return
        candidates = [self.server_url.text(), self.local_settings.value("last_server_url", "", type=str)]
        if self.api is not None:
            candidates.append(self.api.base_url)
        for account in {self._keyring_account(value) for value in candidates if value}:
            try:
                keyring.delete_password("Accounting App Desktop Session", account)
            except Exception:
                pass

    def _persist_session(self):
        # Keep endpoint preferences even when the user explicitly opts out of session storage.
        if self.api is not None:
            self.local_settings.setValue("last_server_url", self.api.base_url)
            self.local_settings.sync()
        if not self.remember_session_checkbox.isChecked():
            self.clear_remembered_session()
            return
        if keyring is None or self.api is None or not self.api.access_token:
            self.message.setText("ورود انجام شد، اما ذخیرهٔ امن نشست در این سیستم در دسترس نیست.")
            return
        try:
            keyring.set_password(
                "Accounting App Desktop Session",
                self._keyring_account(self.api.base_url),
                self.api.access_token,
            )
        except Exception as exc:
            self.message.setText("ورود انجام شد، اما ذخیرهٔ امن نشست ناموفق بود: {}".format(exc))

    @Slot(str, object)
    def _appearance_loaded(self, _ticket, values):
        set_design_config(values)
        self.setStyleSheet(stylesheet(self.mode))
        # Notify the main shell so it applies the same database-backed design tokens.
        self.theme_changed.emit(self.mode)

    def _attempt_restore_session(self):
        if self.api is None or not self.remember_session_checkbox.isChecked() or keyring is None:
            return
        url = self._keyring_account(self.api.base_url)
        if self._restore_attempted_for_url == url:
            return
        self._restore_attempted_for_url = url
        try:
            token = keyring.get_password("Accounting App Desktop Session", url)
        except Exception:
            token = None
        if not token:
            return
        self.api.set_access_token(token)
        self.server_status.setText("●  در حال بازیابی نشست امن…")
        self.login_button.setEnabled(False)
        self._run(
            self.api.me,
            self._session_restored,
            failure=self._session_restore_failed,
        )

    @Slot(str, object)
    def _session_restored(self, _ticket, user):
        if not isinstance(user, dict) or not user.get("username"):
            self._session_restore_failed("", RuntimeError("پاسخ نشست معتبر نیست."))
            return
        self.password.clear()
        self.username.setText(user.get("username", ""))
        self.server_status.setText("●  نشست قبلی بازیابی شد")
        self.server_status.setProperty("connected", True)
        self.server_status.style().unpolish(self.server_status)
        self.server_status.style().polish(self.server_status)
        self.login_button.setEnabled(True)
        self.authenticated.emit(user)

    @Slot(str, object)
    def _session_restore_failed(self, _ticket, error):
        status_code = getattr(error, "status_code", None)
        if status_code == 401:
            self.clear_remembered_session()
        if self.api is not None:
            self.api.clear_session()
        self.login_button.setEnabled(True)
        self.server_status.setText("●  ورود دوباره لازم است")
        self.message.setText("نشست ذخیره‌شده دیگر معتبر نیست؛ رمز عبور را وارد کنید." if status_code == 401 else
                             "نشست قبلی بازیابی نشد؛ اتصال را بررسی کنید. {}".format(self._display_error(error)))

    def login(self):
        if self.api is None:
            self.connect_server()
            return
        username = self.username.text().strip()
        password = self.password.text()
        if len(username) < 4 or len(password) < 4:
            self.message.setText("نام کاربری و رمز عبور معتبر وارد کنید.")
            return
        api = self.api
        self.message.clear()
        self._run(
            lambda: api.login(username, password, self.client_name.text().strip() or "Desktop client"),
            self._login_result,
            busy=self.login_button,
        )

    @Slot(str, object)
    def _login_result(self, _ticket, payload):
        self.password.clear()
        if payload.get("status") == "active" and payload.get("user"):
            self.stop_pending()
            self._persist_session()
            self.authenticated.emit(payload["user"])
            return
        if payload.get("status") == "pending_activation" and payload.get("session_ticket"):
            self.pending_ticket = payload["session_ticket"]
            self.pending_detail.setText(payload.get("message") or "در انتظار فعال‌سازی توسط مدیر هستید.")
            self._refresh_auth_controls()
            self.server_status.setText("●  درخواست ورود ثبت شد؛ منتظر تأیید")
            self.poll_timer.start()
            return
        message = payload.get("message") or payload.get("detail") or payload.get("error")
        if isinstance(message, dict):
            message = message.get("message") or message.get("detail") or message.get("error")
        self.message.setText(str(message) if message else "ورود تکمیل نشد.")

    def poll_activation(self):
        if not self.pending_ticket or self._poll_running or self.api is None:
            return
        self._poll_running = True
        api, ticket = self.api, self.pending_ticket
        self._run(
            lambda: api.check_session_status(ticket),
            self._activation_result,
            failure=self._activation_failed,
        )

    @Slot(str, object)
    def _activation_result(self, _ticket, payload):
        self._poll_running = False
        status = payload.get("status")
        if status == "pending_activation":
            return
        if status == "active" and payload.get("user"):
            self.stop_pending()
            self._persist_session()
            self.authenticated.emit(payload["user"])
            return
        self.stop_pending()
        self.pending_label.setText("ورود لغو شد")
        self.pending_detail.setText(payload.get("message") or "نشست دیگر قابل فعال‌سازی نیست.")
        self.pending_progress.setRange(0, 100)
        self.pending_progress.setValue(100)
        self.cancel_pending_button.setText("بازگشت به ورود")
        self.cancel_pending_button.setEnabled(True)

    @Slot(str, object)
    def _activation_failed(self, _ticket, error):
        self._poll_running = False
        self.pending_detail.setText("بررسی وضعیت انجام نشد: {}".format(self._display_error(error)))

    def stop_pending(self):
        self.poll_timer.stop()
        self.pending_ticket = None
        self._poll_running = False
        self.pending_panel.hide()
        # Do not unconditionally show login fields here: the server may still
        # be checking, or may have reported that first-run setup is required.
        self._refresh_auth_controls()
        self.cancel_pending_button.setText("لغو انتظار")
        self.pending_progress.setRange(0, 0)
        self.cancel_pending_button.setEnabled(True)

    def cancel_pending(self):
        self.stop_pending()
        self.message.setText("انتظار لغو شد؛ نشست در صورت نیاز توسط مدیر قابل لغو است.")

    def open_setup_wizard(self):
        if self.api is None:
            self.connect_server()
            return
        wizard = SetupWizard(self.api, self, self.mode)
        wizard.completed.connect(self._setup_complete)
        wizard.exec()

    @Slot(object)
    def _setup_complete(self, user):
        self.setup_required = False
        self._connection_state = "ready"
        self._refresh_auth_controls()
        self._persist_session()
        self.authenticated.emit(user)
