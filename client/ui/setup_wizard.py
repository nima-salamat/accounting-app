"""Polished multi-step first-run wizard for provisioning the initial administrator."""
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, Property, QPropertyAnimation,
    QEvent, Qt, Signal, Slot, QSize, QPoint, QRect,
)
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QProgressBar,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget, QDialog, QScrollArea,
    QSizePolicy, QLayout,
)

from client.ui.worker import ApiWorker
from accounting_app.services.business_profiles import build_profile_rows, profile_options


class ProfileDropdownIndicator(QWidget):
    """Theme-aware animated chevron, following the TorProxy SystemProxy pattern."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("profileDropdownIndicator")
        self.setFixedSize(14, 14)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")
        self._angle = 0.0
        self._target_angle = 0.0
        self._color = QColor("#667386")
        self._animation = QPropertyAnimation(self, b"angle", self)
        self._animation.setDuration(180)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutCubic)

    def _get_angle(self) -> float:
        return self._angle

    def _set_angle(self, angle: float) -> None:
        self._angle = float(angle)
        self.update()

    angle = Property(float, _get_angle, _set_angle)

    @property
    def target_angle(self) -> float:
        return self._target_angle

    def set_color(self, color) -> None:
        self._color = QColor(color)
        self.update()

    def set_expanded(self, expanded: bool) -> None:
        target = 180.0 if expanded else 0.0
        self._target_angle = target
        if self._animation.state() == QAbstractAnimation.State.Running:
            self._animation.stop()
        if abs(self._angle - target) < 0.01:
            self._set_angle(target)
            return
        self._animation.setStartValue(self._angle)
        self._animation.setEndValue(target)
        self._animation.start()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        if not painter.isActive():
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.rotate(self._angle)
        painter.setPen(QPen(
            self._color,
            1.7,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        ))
        painter.drawLine(-3, -1, 0, 2)
        painter.drawLine(0, 2, 3, -1)
        painter.end()


class ProfileComboBox(QComboBox):
    """Native profile selector with TorProxy-style animated dropdown indicator."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._popup_open = False
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._indicator = ProfileDropdownIndicator(self)
        self._sync_indicator_geometry()
        self._indicator.raise_()
        self._sync_indicator_color()

    @property
    def popup_open(self) -> bool:
        return self._popup_open

    def set_popup_open(self, opened: bool) -> None:
        opened = bool(opened)
        if opened == self._popup_open:
            return
        self._popup_open = opened
        self._indicator.set_expanded(opened)

    def _sync_indicator_color(self) -> None:
        self._indicator.set_color(
            self.palette().color(QPalette.ColorRole.ButtonText)
        )

    def _sync_indicator_geometry(self) -> None:
        if not hasattr(self, "_indicator"):
            return
        indicator = self._indicator
        x = (
            7
            if self.layoutDirection() == Qt.LayoutDirection.RightToLeft
            else self.width() - indicator.width() - 8
        )
        y = max(0, (self.height() - indicator.height()) // 2)
        indicator.move(x, y)
        indicator.raise_()

    @staticmethod
    def _contains_global_point(widget, point: QPoint) -> bool:
        if widget is None or not widget.isVisible():
            return False
        return QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size()).contains(point)

    def eventFilter(self, watched, event) -> bool:
        if (
            event.type() != QEvent.Type.MouseButtonPress
            or not self._popup_open
            or not self.isEnabled()
        ):
            return False

        global_position = getattr(event, "globalPosition", None)
        global_point = (
            global_position().toPoint()
            if callable(global_position)
            else QCursor.pos()
        )

        # Events delivered by the popup view (including its viewport and
        # scrollbars) belong to the list, even if the popup overlaps the combo
        # geometrically. Let native selection/scroll handling process them.
        view = self.view()
        if (
            view is not None
            and isinstance(watched, QWidget)
            and (watched is view or view.isAncestorOf(watched))
        ):
            return False

        # A click back on the combo field closes the native popup before Qt
        # can interpret it as another open request.
        if self._contains_global_point(self, global_point):
            self.hidePopup()
            return True
        return False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_indicator_geometry()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.LayoutDirectionChange,
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
        ):
            self._sync_indicator_geometry()
            self._sync_indicator_color()

    def showPopup(self) -> None:
        super().showPopup()
        self.set_popup_open(True)

    def hidePopup(self) -> None:
        try:
            super().hidePopup()
        finally:
            self.set_popup_open(False)


class SetupWizard(QDialog):
    completed = Signal(object)

    def __init__(self, api, parent=None, mode="light"):
        super().__init__(parent)
        self.api = api
        self.mode = mode
        self._workers = {}
        self._busy = False
        self.setWindowTitle("راه‌اندازی امن حسابداری")
        self.setSizeGripEnabled(True)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self._fit_to_available_screen(parent)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setObjectName("WizardRoot")
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(9)

        # The header is intentionally one compact horizontal band. The old
        # vertical brand stack consumed nearly 100 px before the form began.
        top = QHBoxLayout()
        top.setSpacing(12)
        logo = QLabel("A")
        logo.setObjectName("AuthBrandmark")
        logo.setFixedSize(44, 44)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)
        brand = QVBoxLayout()
        brand.setSpacing(1)
        brand_title = QLabel("Accounting App")
        brand_title.setObjectName("Brand")
        brand_sub = QLabel("راه‌اندازی اولیه و امن")
        brand_sub.setObjectName("PageSubtitle")
        brand.addWidget(brand_title)
        brand.addWidget(brand_sub)
        top.addLayout(brand)
        top.addStretch(1)
        self.secure_badge = QLabel("●  راه‌اندازی محلی")
        self.secure_badge.setObjectName("StatusPill")
        top.addWidget(self.secure_badge, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(15)
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        root.addWidget(self.progress)

        self.step_header = QLabel("مرحله ۱ از ۳ · آشنایی")
        self.step_header.setObjectName("WizardStepHeader")
        root.addWidget(self.step_header)
        self.pages = QStackedWidget()
        self.pages.setObjectName("WizardSteps")
        self.pages.setMinimumSize(0, 0)
        self.pages.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        root.addWidget(self.pages, 1)

        # Each step owns its own scroll area. This is important: scrolling the
        # QStackedWidget as one widget does not preserve the active page's
        # layout minimum when another step has a different content size.
        self.pages.addWidget(self._scroll_step(self._welcome_page()))
        self.pages.addWidget(self._scroll_step(self._admin_page()))
        self.pages.addWidget(self._scroll_step(self._review_page()))
        self.page_scroll = self.pages.currentWidget()

        self.message = QLabel()
        self.message.setObjectName("AuthMessage")
        self.message.setWordWrap(True)
        root.addWidget(self.message)

        footer = QHBoxLayout()
        self.cancel_button = QPushButton("انصراف")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        self.back_button = QPushButton("مرحله قبل")
        self.back_button.setAutoDefault(False)
        self.back_button.setDefault(False)
        self.back_button.clicked.connect(self.back)
        self.next_button = QPushButton("مرحله بعد  ←")
        self.next_button.setObjectName("PrimaryButton")
        self.next_button.setAutoDefault(False)
        self.next_button.setDefault(False)
        self.next_button.clicked.connect(self.next)
        self.finish_button = QPushButton("ساخت مدیر و پایان")
        self.finish_button.setObjectName("PrimaryButton")
        self.finish_button.setAutoDefault(False)
        self.finish_button.setDefault(False)
        for button in (self.cancel_button, self.back_button, self.next_button, self.finish_button):
            button.setMinimumHeight(42)
        self.finish_button.clicked.connect(self.finish)
        self.finish_button.hide()
        footer.addWidget(self.cancel_button)
        footer.addStretch(1)
        footer.addWidget(self.back_button)
        footer.addWidget(self.next_button)
        footer.addWidget(self.finish_button)
        root.addLayout(footer)
        self.back_button.hide()
        self._update_theme(mode)

    def _fit_to_available_screen(self, parent):
        """Size the modal wizard from the actual usable screen, not a fixed 920x700."""
        screen = parent.screen() if parent is not None else None
        screen = screen or self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            self.setMinimumSize(760, 420)
            self.resize(920, 700)
            return

        available = screen.availableGeometry()
        width = min(1240, max(640, int(available.width() * 0.92)))
        height = min(960, max(420, int(available.height() * 0.92)))
        width = min(width, available.width())
        height = min(height, available.height())
        self.setMinimumSize(min(760, width), min(420, height))
        self.setMaximumSize(available.width(), available.height())
        self.resize(width, height)

        center = (
            parent.frameGeometry().center()
            if parent is not None and parent.isVisible()
            else available.center()
        )
        self.move(center.x() - width // 2, center.y() - height // 2)
        # Match the user's chosen application presentation mode. A maximized
        # main window must not open a smaller fixed-size modal on top of it.
        if parent is not None and parent.isFullScreen():
            self.setWindowState(Qt.WindowState.WindowFullScreen)
        elif parent is not None and parent.isMaximized():
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def _scroll_step(self, page):
        """Keep the step's full layout height and scroll when the dialog is short."""
        page_layout = page.layout()
        if page_layout is not None:
            page_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        page.setMinimumWidth(0)
        page.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )

        scroll = QScrollArea()
        scroll.setObjectName("WizardStepScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(page)
        scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        return scroll

    def _card(self, title, subtitle):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(11)
        heading = QLabel(title)
        heading.setObjectName("WizardStepTitle")
        detail = QLabel(subtitle)
        detail.setObjectName("WizardStepSubtitle")
        detail.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(detail)
        return page, layout

    def _welcome_page(self):
        page, layout = self._card(
            "به حسابداری خوش آمدید",
            "در چند گام کوتاه، پایگاه داده را آماده کنید و حساب مدیر اصلی را بسازید. رمز عبور به‌صورت هش ذخیره می‌شود و حساب مدیر اولیه برای شروع به تأیید دستگاه نیاز ندارد.",
        )
        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.feature_cards = []
        for number, title, text in (
            ("01", "ساخت مدیر", "حساب نخست با دسترسی مدیر ساخته می‌شود."),
            ("02", "کنترل دسترسی", "نشست کاربران از پنل مدیر تأیید می‌شود."),
            ("03", "داده‌های امن", "اطلاعات روی سرور می‌ماند؛ کلاینت از API استفاده می‌کند."),
        ):
            card = QFrame()
            card.setObjectName("Card")
            card.setMinimumHeight(116)
            card.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
            )
            c = QVBoxLayout(card)
            c.setContentsMargins(14, 12, 14, 12)
            c.setSpacing(5)
            n = QLabel(number)
            n.setObjectName("WizardFeatureNumber")
            h = QLabel(title)
            h.setObjectName("WizardFeatureTitle")
            body = QLabel(text)
            body.setObjectName("PageSubtitle")
            body.setWordWrap(True)
            c.addWidget(n)
            c.addWidget(h)
            c.addWidget(body)
            cards.addWidget(card, 1)
            self.feature_cards.append(card)
        layout.addLayout(cards)
        note = QLabel("نکته امنیتی: حساب مدیر اولیه فقط یک بار ساخته می‌شود. برای نصب اولیه روی سرور راه دور، توکن نصب جداگانه لازم است.")
        note.setObjectName("WizardSecurityNote")
        note.setWordWrap(True)
        layout.addWidget(note)

        company_card = QFrame()
        company_card.setObjectName("Card")
        # Make the entire company form inherit the same RTL direction as the
        # wizard itself. Do not mix per-child direction overrides into it.
        company_card.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        company_card_layout = QVBoxLayout(company_card)
        self.company_card = company_card
        self.company_card_layout = company_card_layout
        company_card_layout.setContentsMargins(14, 12, 14, 12)
        company_card_layout.setSpacing(8)

        company_form = QFormLayout()
        company_form.setContentsMargins(0, 0, 0, 0)
        company_form.setVerticalSpacing(8)
        company_form.setHorizontalSpacing(12)
        company_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        company_form.setFormAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        company_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        company_form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        # Parent the form before inserting its row widgets so every generated
        # label and editor inherits the card's RTL direction from creation.
        company_card_layout.addLayout(company_form)
        self.company_name_edit = QLineEdit("کسب‌وکار من")
        self.company_name_edit.setPlaceholderText("نام فروشگاه، شرکت یا دفتر")
        self.company_name_edit.returnPressed.connect(self.next)
        self.business_profile_combo = ProfileComboBox()
        self.business_profile_combo.setObjectName("WizardBusinessProfile")
        self.business_profile_combo.setMinimumHeight(42)
        self.business_profile_combo.setMinimumWidth(280)
        self.business_profile_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        # The dialog owns the RTL direction. Let the combo and its popup
        # inherit it instead of overriding layout direction at each child.
        self.business_profile_combo.setEditable(False)
        self.business_profile_combo.setMinimumContentsLength(14)
        self.business_profile_combo.setMaxVisibleItems(8)
        self.business_profile_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.business_profile_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        profile_view = QListView(self.business_profile_combo)
        profile_view.setObjectName("WizardBusinessProfilePopup")
        profile_view.setFrameShape(QFrame.Shape.NoFrame)
        profile_view.setMinimumWidth(320)
        profile_view.setUniformItemSizes(True)
        profile_view.setSpacing(2)
        profile_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        profile_view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        profile_view.setMouseTracking(True)
        profile_view.setTextElideMode(Qt.TextElideMode.ElideNone)
        profile_view.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        profile_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.business_profile_combo.setView(profile_view)
        profile_help_panel = QWidget(company_card)
        profile_help_panel.setObjectName("WizardProfileDescription")
        self.business_profile_help_panel = profile_help_panel
        profile_help_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        profile_help_layout = QVBoxLayout(profile_help_panel)
        profile_help_layout.setContentsMargins(0, 3, 0, 3)
        profile_help_layout.setSpacing(3)
        self.business_profile_title = QLabel("محتوای بسته")
        self.business_profile_title.setObjectName("WizardContentTitle")
        self.business_profile_title.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.business_profile_title.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.business_profile_help = QLabel()
        self.business_profile_help.setObjectName("WizardContentDescription")
        self.business_profile_help.setWordWrap(True)
        self.business_profile_help.setTextFormat(Qt.TextFormat.PlainText)
        self.business_profile_help.setMinimumWidth(0)
        self.business_profile_help.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.business_profile_help.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        # Let both labels occupy the complete row width. Their own alignment
        # properties control text placement; aligning the widgets in the
        # layout itself would shrink them to their size hints.
        profile_help_layout.addWidget(self.business_profile_title)
        profile_help_layout.addWidget(self.business_profile_help)
        self.buy_price_required_check = QCheckBox("قیمت خرید در ثبت کالا الزامی باشد")
        self.buy_price_required_check.setChecked(True)
        for profile in profile_options():
            self.business_profile_combo.addItem(profile["label"], profile["key"])
            row = self.business_profile_combo.count() - 1
            self.business_profile_combo.setItemData(
                row, profile["description"], Qt.ItemDataRole.ToolTipRole
            )
        self.business_profile_combo.currentIndexChanged.connect(self._profile_changed)

        company_form.addRow("نام کسب‌وکار", self.company_name_edit)
        company_form.addRow("بستهٔ آماده", self.business_profile_combo)
        company_card_layout.addWidget(profile_help_panel)

        price_form = QFormLayout()
        price_form.setContentsMargins(0, 0, 0, 0)
        price_form.setHorizontalSpacing(12)
        price_form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        company_card_layout.addLayout(price_form)
        price_form.addRow("تنظیم قیمت", self.buy_price_required_check)

        self.business_profile_field_label = company_form.labelForField(
            self.business_profile_combo
        )
        if self.business_profile_field_label is not None:
            self.business_profile_field_label.setObjectName(
                "WizardBusinessProfileFieldLabel"
            )
            self.business_profile_field_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
        self.company_name_field_label = company_form.labelForField(
            self.company_name_edit
        )
        if self.company_name_field_label is not None:
            self.company_name_field_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )

        # Use the business-name editor as the single source of truth for text
        # direction. Apply that exact direction to the two requested rows,
        # rather than relying on QLabel/QFormLayout inheritance defaults.
        company_text_direction = self.company_name_edit.layoutDirection()
        company_label_alignment = (
            self.company_name_field_label.alignment()
            if self.company_name_field_label is not None
            else Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.business_profile_combo.setLayoutDirection(company_text_direction)
        self.business_profile_combo.view().setLayoutDirection(
            company_text_direction
        )
        for widget in (
            self.business_profile_field_label,
            self.business_profile_help_panel,
            self.business_profile_title,
            self.business_profile_help,
        ):
            if widget is not None:
                widget.setLayoutDirection(company_text_direction)
        for label in (
            self.business_profile_field_label,
            self.business_profile_title,
            self.business_profile_help,
        ):
            if label is not None:
                label.setAlignment(company_label_alignment)

        layout.addWidget(company_card)
        self._profile_changed()
        return page

    def _profile_changed(self, *_args):
        key = self.business_profile_combo.currentData() if hasattr(self, "business_profile_combo") else "general"
        selected = next((item for item in profile_options() if item["key"] == key), None)
        if selected and hasattr(self, "business_profile_help"):
            self.business_profile_help.setText(selected["description"])
            self.buy_price_required_check.setChecked(key != "cafe")

    def _admin_page(self):
        page, layout = self._card(
            "ساخت حساب مدیر اصلی",
            "نام کاربری و رمز این حساب برای مدیریت کاربران، تأیید نشست‌ها و تنظیمات نگهداری استفاده می‌شوند.",
        )
        form_card = QFrame()
        form_card.setObjectName("Card")
        form_layout = QFormLayout(form_card)
        form_layout.setContentsMargins(18, 16, 18, 16)
        form_layout.setVerticalSpacing(11)
        form_layout.setHorizontalSpacing(14)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.username = QLineEdit()
        self.username.setPlaceholderText("مثلاً system_admin")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("یک رمز عبور قوی انتخاب کنید")
        self.confirmation = QLineEdit()
        self.confirmation.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirmation.setPlaceholderText("رمز را دوباره وارد کنید")
        self.username.returnPressed.connect(
            lambda: self.password.setFocus(Qt.FocusReason.TabFocusReason)
        )
        self.password.returnPressed.connect(
            lambda: self.confirmation.setFocus(Qt.FocusReason.TabFocusReason)
        )
        self.confirmation.returnPressed.connect(self.next)
        self.setup_token = QLineEdit()
        self.setup_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.setup_token.setPlaceholderText("اگر سرور راه دور است، توکن نصب را وارد کنید")
        self.setup_token.returnPressed.connect(self.next)
        self.reveal = QCheckBox("نمایش رمزها")
        self.reveal.toggled.connect(self._toggle_passwords)
        form_layout.addRow("نام کاربری", self.username)
        form_layout.addRow("رمز عبور", self.password)
        form_layout.addRow("تکرار رمز", self.confirmation)
        form_layout.addRow("توکن نصب (در صورت نیاز)", self.setup_token)
        form_layout.addRow("", self.reveal)
        layout.addSpacing(6)
        layout.addWidget(form_card)
        layout.addStretch(1)
        return page

    def _review_page(self):
        page, layout = self._card(
            "بررسی و تأیید",
            "پس از ساخت مدیر، نصب اولیه قفل می‌شود. دیگر نیازی به راه‌اندازی مجدد یا ساخت حساب مدیر با رمز پیش‌فرض نیست.",
        )
        review_card = QFrame()
        review_card.setObjectName("Card")
        detail = QVBoxLayout(review_card)
        detail.setContentsMargins(20, 18, 20, 18)
        detail.setSpacing(12)
        self.review_user = QLabel("مدیر: —")
        self.review_user.setStyleSheet("font-size:17px;font-weight:800;")
        self.review_connection = QLabel("اتصال: API حسابداری")
        self.review_connection.setObjectName("PageSubtitle")
        self.review_security = QLabel("وضعیت: مدیر اصلی فعال؛ تأیید نشست برای این حساب لازم نیست.")
        self.review_security.setWordWrap(True)
        self.review_security.setObjectName("StatusPill")
        detail.addWidget(self.review_user)
        detail.addWidget(self.review_connection)
        detail.addWidget(self.review_security)
        layout.addSpacing(10)
        layout.addWidget(review_card)
        layout.addStretch(1)
        return page

    def _toggle_passwords(self, visible):
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.password.setEchoMode(mode)
        self.confirmation.setEchoMode(mode)
        self.setup_token.setEchoMode(mode)

    def _update_theme(self, mode):
        from client.ui.theme import stylesheet
        self.setStyleSheet(stylesheet(mode))

    def _set_step(self, index):
        self.pages.setCurrentIndex(index)
        self.page_scroll = self.pages.currentWidget()
        labels = ["مرحله ۱ از ۳ · آشنایی", "مرحله ۲ از ۳ · حساب مدیر", "مرحله ۳ از ۳ · بررسی نهایی"]
        self.step_header.setText(labels[index])
        self.progress.setValue((index + 1) * 33 if index < 2 else 100)
        self.back_button.setVisible(index > 0)
        self.next_button.setVisible(index < 2)
        self.finish_button.setVisible(index == 2)

        # No footer action is a Qt dialog default. Enter is routed explicitly
        # from the relevant input fields, so Cancel can never close the wizard
        # as an accidental default action.
        for button in (self.cancel_button, self.back_button, self.next_button, self.finish_button):
            button.setDefault(False)
            button.setAutoDefault(False)
        self.page_scroll.verticalScrollBar().setValue(0)
        self.page_scroll.horizontalScrollBar().setValue(0)
        self.message.clear()

    def back(self):
        self._set_step(max(0, self.pages.currentIndex() - 1))

    def next(self):
        index = self.pages.currentIndex()
        if index == 0:
            self._set_step(1)
            self.username.setFocus()
            return
        if index == 1:
            username = self.username.text().strip()
            password = self.password.text()
            if len(username) < 4:
                self.message.setText("نام کاربری باید حداقل ۴ نویسه داشته باشد.")
                self.username.setFocus()
                return
            if len(password) < 12:
                self.message.setText("برای حساب مدیر، رمز عبور حداقل ۱۲ نویسه‌ای انتخاب کنید.")
                self.password.setFocus()
                return
            if password != self.confirmation.text():
                self.message.setText("تکرار رمز عبور با رمز یکسان نیست.")
                self.confirmation.setFocus()
                return
            self.review_user.setText("مدیر اصلی: {}".format(username))
            self._set_step(2)

    def finish(self):
        if self._busy:
            return
        self._busy = True
        self.finish_button.setEnabled(False)
        self.back_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        username = self.username.text().strip()
        password = self.password.text()
        confirmation = self.confirmation.text()
        setup_token = self.setup_token.text().strip() or None
        company_name = self.company_name_edit.text().strip()
        if not company_name:
            self._busy = False
            self.finish_button.setEnabled(True)
            self.back_button.setEnabled(True)
            self.cancel_button.setEnabled(True)
            self.message.setText("نام کسب‌وکار را وارد کنید.")
            self._set_step(0)
            return
        profile_key = self.business_profile_combo.currentData() or "general"
        schema_rows = build_profile_rows(profile_key)
        worker = ApiWorker(
            lambda: self.api.complete_setup(
                username, password, confirmation, schema_rows=schema_rows,
                setup_token=setup_token, company_name=company_name,
                business_profile=profile_key,
                product_buy_price_required=self.buy_price_required_check.isChecked(),
            ),
            parent=self,
        )
        self._workers[worker.ticket] = worker
        worker.succeeded.connect(self._setup_succeeded)
        worker.failed.connect(self._setup_failed)
        worker.finished.connect(lambda: self._cleanup_worker(worker.ticket))
        worker.start()
        self.message.setText("در حال ساخت حساب مدیر و ثبت تنظیمات اولیه...")

    @Slot(str, object)
    def _setup_succeeded(self, _ticket, user):
        self.completed.emit(user)
        self.accept()

    @Slot(str, object)
    def _setup_failed(self, _ticket, error):
        self._busy = False
        self.finish_button.setEnabled(True)
        self.back_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.message.setText(str(error))

    def _cleanup_worker(self, ticket):
        worker = self._workers.pop(ticket, None)
        if worker:
            worker.deleteLater()
