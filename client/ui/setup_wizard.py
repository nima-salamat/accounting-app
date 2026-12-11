"""Polished multi-step first-run wizard for provisioning the initial administrator."""
import uuid

from PySide6.QtCore import Qt, Signal, Slot, QSize, QRect
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPalette, QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListView, QProgressBar, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget, QDialog, QScrollArea, QSizePolicy, QLayout, QStyle,
    QStyleOptionComboBox, QStyledItemDelegate,
)

from client.ui.worker import ApiWorker
from accounting_app.services.business_profiles import build_profile_rows, profile_options


class ProfileComboBox(QComboBox):
    """Small, theme-aware chevron instead of the platform-native combo arrow."""

    def paintEvent(self, event):
        super().paintEvent(event)

        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxArrow,
            self,
        )
        if not arrow_rect.isValid():
            return

        color_role = (
            QPalette.ColorRole.ButtonText
            if self.isEnabled() else QPalette.ColorRole.Mid
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(self.palette().color(color_role), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        center = arrow_rect.center()
        painter.drawLine(center.x() - 4, center.y() - 2,
                         center.x(), center.y() + 2)
        painter.drawLine(center.x(), center.y() + 2,
                         center.x() + 4, center.y() - 2)


class ProfileItemDelegate(QStyledItemDelegate):
    """Two-line, RTL dropdown rows with clear hover and selected states."""

    DESCRIPTION_ROLE = Qt.ItemDataRole.UserRole + 1

    def __init__(self, combo, parent=None):
        super().__init__(parent or combo)
        self.combo = combo

    def sizeHint(self, option, index):
        base = super().sizeHint(option, index)
        return QSize(max(base.width(), 300), 58)

    def paint(self, painter, option, index):
        painter.save()
        row = option.rect.adjusted(5, 2, -5, -2)
        selected = index.row() == self.combo.currentIndex()
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        highlight = option.palette.color(QPalette.ColorRole.Highlight)
        text_color = option.palette.color(QPalette.ColorRole.Text)
        muted_color = option.palette.color(QPalette.ColorRole.Mid)

        if selected or hovered:
            tint = QColor(highlight)
            tint.setAlpha(30 if selected else 15)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(row, 8, 8)

        title_color = highlight if selected else text_color
        painter.setPen(title_color)
        title_font = QFont(option.font)
        title_font.setWeight(
            QFont.Weight.DemiBold if selected else QFont.Weight.Medium
        )
        title_rect = QRect(row.left() + 38, row.top() + 7, row.width() - 52, 20)
        title = index.data(Qt.ItemDataRole.DisplayRole) or ""
        painter.setFont(title_font)
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(title_font).elidedText(
                str(title), Qt.TextElideMode.ElideLeft, title_rect.width()
            ),
        )

        description = index.data(self.DESCRIPTION_ROLE) or ""
        if description:
            description_font = QFont(option.font)
            description_font.setPointSizeF(max(8.0, option.font.pointSizeF() - 1.0))
            painter.setFont(description_font)
            painter.setPen(muted_color)
            description_rect = QRect(
                row.left() + 38, row.top() + 29, row.width() - 52, 17
            )
            painter.drawText(
                description_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(description_font).elidedText(
                    str(description), Qt.TextElideMode.ElideLeft,
                    description_rect.width(),
                ),
            )

        # A compact selection mark sits at the left edge of the RTL row.
        center_x = row.left() + 20
        center_y = row.center().y()
        mark_color = highlight if selected else muted_color
        painter.setPen(QPen(mark_color, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center_x - 6, center_y - 6, 12, 12)
        if selected:
            painter.setPen(QPen(highlight, 1.8))
            painter.drawLine(center_x - 3, center_y, center_x - 1, center_y + 2)
            painter.drawLine(center_x - 1, center_y + 2, center_x + 3, center_y - 3)
        painter.restore()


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
        company_form = QFormLayout(company_card)
        company_form.setContentsMargins(14, 12, 14, 12)
        company_form.setVerticalSpacing(8)
        company_form.setHorizontalSpacing(12)
        company_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        company_form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        company_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        company_form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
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
        self.business_profile_combo.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.business_profile_combo.setEditable(True)
        self.business_profile_combo.lineEdit().setReadOnly(True)
        self.business_profile_combo.lineEdit().setFrame(False)
        self.business_profile_combo.lineEdit().setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.business_profile_combo.lineEdit().setLayoutDirection(
            Qt.LayoutDirection.RightToLeft
        )
        self.business_profile_combo.setMinimumContentsLength(14)
        self.business_profile_combo.setMaxVisibleItems(8)
        self.business_profile_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.business_profile_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        profile_view = QListView(self.business_profile_combo)
        profile_view.setObjectName("WizardBusinessProfilePopup")
        profile_view.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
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
        profile_view.setItemDelegate(
            ProfileItemDelegate(self.business_profile_combo, profile_view)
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
        profile_help_panel = QWidget()
        profile_help_panel.setObjectName("WizardProfileDescription")
        profile_help_panel.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        profile_help_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        profile_help_layout = QVBoxLayout(profile_help_panel)
        profile_help_layout.setContentsMargins(0, 3, 0, 3)
        profile_help_layout.setSpacing(3)
        self.business_profile_title = QLabel("محتوای بسته")
        self.business_profile_title.setObjectName("WizardContentTitle")
        self.business_profile_title.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.business_profile_title.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.business_profile_title.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.business_profile_help = QLabel()
        self.business_profile_help.setObjectName("WizardContentDescription")
        self.business_profile_help.setWordWrap(True)
        self.business_profile_help.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.business_profile_help.setTextFormat(Qt.TextFormat.PlainText)
        self.business_profile_help.setMinimumWidth(0)
        self.business_profile_help.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.business_profile_help.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        profile_help_panel.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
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
                row, profile["description"], ProfileItemDelegate.DESCRIPTION_ROLE
            )
            self.business_profile_combo.setItemData(
                row, profile["description"], Qt.ItemDataRole.ToolTipRole
            )
        self.business_profile_combo.currentIndexChanged.connect(self._profile_changed)
        company_form.addRow("نام کسب‌وکار", self.company_name_edit)
        company_form.addRow("بستهٔ آماده", self.business_profile_combo)
        # A spanning row gives the description the full form width. Keeping it
        # inside the narrow field column caused long pack descriptions to clip.
        company_form.addRow(profile_help_panel)
        company_form.addRow("تنظیم قیمت", self.buy_price_required_check)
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
