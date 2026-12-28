"""屏幕字幕翻译悬浮窗：界面、截屏识别循环、自检。"""
import argparse
import ctypes
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSlider, QWidget,
)

import core

APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
INTERVAL = 0.25  # 秒，两次截屏的间隔
CLEAR_AFTER = 4  # 秒，字幕消失多久后清空译文

user32 = ctypes.windll.user32
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
WDA_EXCLUDEFROMCAPTURE = 0x11


def cursor_pos():
    """鼠标的物理像素坐标：不经过 Qt 换算，高 DPI 和多显示器下都和截屏坐标一致。"""
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def grab(capture, region):
    import numpy as np

    x, y, w, h = region
    shot = capture.grab({"left": x, "top": y, "width": w, "height": h})
    return np.frombuffer(shot.bgra, np.uint8).reshape(shot.height, shot.width, 4)[:, :, :3]


class CaptureExcluder(QObject):
    """程序的每个顶层窗口（含颜色对话框、下拉框）一显示就排除在截屏之外。"""
    failed = Signal()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
            hwnd, value = int(obj.winId()), wintypes.DWORD()
            user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(value))
            if value.value != WDA_EXCLUDEFROMCAPTURE:
                self.failed.emit()
        return False


class Engine(QObject):
    """截屏 → OCR → 翻译。识别在一个线程里；翻译最多两个并发，新句不用等旧句。"""
    status = Signal(str, bool)  # 提示文字, 是否错误
    translated = Signal(str, str)  # 原文, 译文
    cleared = Signal()

    def __init__(self, settings, log):
        super().__init__()
        self.settings, self.log = settings, log
        self.ocr = None
        self.translator = core.Translator(settings)
        self.pool = ThreadPoolExecutor(2)
        self.latest = 0  # 最新一句的编号，编号落后的译文丢弃
        self.stop_event = None

    @property
    def running(self):
        return self.stop_event is not None

    def start(self):
        self.stop_event = threading.Event()
        threading.Thread(target=self._loop, args=(self.stop_event,), daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self.stop_event = None
        self.latest += 1

    def _loop(self, stop):
        try:
            self._run(stop)
        except Exception:
            self.log(traceback.format_exc())
            if not stop.is_set():
                self.status.emit("识别出错，请暂停后重新开始 / Lỗi nhận dạng, hãy tạm dừng rồi bắt đầu lại", True)

    def _run(self, stop):
        import mss

        if self.ocr is None:
            self.status.emit("正在准备… / Đang chuẩn bị…", False)
            self.ocr = core.Ocr()
        if stop.is_set():
            return
        self.status.emit("正在运行 / Đang chạy", False)
        frame, line, last_seen = None, "", 0
        with mss.mss() as capture:
            while not stop.wait(INTERVAL):
                started = time.perf_counter()
                new_frame = grab(capture, self.settings["region"])
                if core.frame_changed(frame, new_frame):
                    frame = new_frame
                    text = self.ocr.read(frame)
                    if text:
                        last_seen = time.monotonic()
                    if text and not core.is_same_line(text, line) and not stop.is_set():
                        line = text
                        self.latest += 1
                        self.log(f"OCR {(time.perf_counter() - started) * 1000:.0f}ms {text}")
                        self.pool.submit(self._translate, self.latest, text, started)
                    has_text = bool(text)
                elif has_text:
                    last_seen = time.monotonic()
                if line and not has_text and time.monotonic() - last_seen > CLEAR_AFTER:
                    line = ""
                    self.latest += 1
                    self.cleared.emit()

    def _translate(self, number, text, started):
        if number != self.latest:
            return
        try:
            result = self.translator.translate(text)
        except core.TranslateError as e:
            if number == self.latest:
                self.status.emit(str(e), True)
            return
        except Exception:
            self.log(traceback.format_exc())
            return
        total = (time.perf_counter() - started) * 1000
        if number != self.latest:
            self.log(f"DROP {total:.0f}ms {result}")
            return
        self.log(f"SHOW {total:.0f}ms {result}")
        self.translated.emit(text, result)
        self.status.emit("正在运行 / Đang chạy", False)


class RegionPicker(QWidget):
    """盖住一个屏幕的半透明遮罩；每个屏幕各开一个。"""
    picked = Signal(object)  # [x, y, w, h] 物理像素；取消时为 None

    def __init__(self, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(screen.geometry())
        self.start = self.start_physical = None
        self.selection = QRect()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
        if self.start:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.fillRect(self.selection, QColor(255, 255, 255, 1))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QColor("#ffcc00"))
            painter.drawRect(self.selection)
        painter.setPen(QColor("white"))
        painter.setFont(QFont("Segoe UI", 18))
        painter.drawText(self.rect().adjusted(0, 60, 0, 0), Qt.AlignmentFlag.AlignHCenter,
                         "按住鼠标，框住中文字幕；按 Esc 取消\nGiữ chuột và khoanh vùng phụ đề tiếng Trung; nhấn Esc để hủy")

    def mousePressEvent(self, event):
        self.start, self.start_physical = event.position().toPoint(), cursor_pos()

    def mouseMoveEvent(self, event):
        if self.start:
            self.selection = QRect(self.start, event.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, _):
        if self.start:
            (x1, y1), (x2, y2) = self.start_physical, cursor_pos()
            self.picked.emit([min(x1, x2), min(y1, y2), abs(x1 - x2), abs(y1 - y2)])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.picked.emit(None)


class SubtitleWindow(QWidget):
    """唯一的主窗口：译文 + 鼠标移上来才出现的工具条。"""
    EDGE = 10

    def __init__(self, settings, log):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setWindowTitle("字幕翻译 / Dịch phụ đề")
        self.settings, self.log = settings, log
        self.original = self.text = self.notice = ""
        self.notice_error = False
        self.quiet = False  # 正常出字幕后不再显示普通提示，免得挡画面
        self.pickers = []
        self.save_timer = QTimer(self, singleShot=True, interval=500, timeout=self.save)

        self.engine = Engine(settings, log)
        self.engine.status.connect(self.show_status)
        self.engine.translated.connect(self.show_text)
        self.engine.cleared.connect(lambda: self.show_text("", ""))
        self.backend_dialog = BackendDialog(self)
        self.build_toolbar()

        rect = QRect(*settings["overlay_rect"]) if settings["overlay_rect"] else None
        if rect is None or not any(s.availableGeometry().intersects(rect) for s in QApplication.screens()):
            screen = QApplication.primaryScreen().availableGeometry()
            width = screen.width() * 6 // 10
            rect = QRect(screen.center().x() - width // 2, screen.top() + 40, width, 130)
        self.setGeometry(rect)
        if settings["region"]:
            self.show_status("鼠标移到这里，点「开始」 / Đưa chuột vào đây rồi bấm «Bắt đầu»", False)
        else:
            self.show_status("鼠标移到这里，点「框选」，框住中文字幕 / "
                             "Đưa chuột vào đây, bấm «Chọn vùng» rồi khoanh phụ đề tiếng Trung", False)

    def build_toolbar(self):
        self.toolbar = QWidget(self)
        self.toolbar.setObjectName("bar")
        self.toolbar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.toolbar.setCursor(Qt.CursorShape.ArrowCursor)
        self.toolbar.setStyleSheet(
            "#bar { background: #2b2b2b; border-radius: 6px }"
            "QPushButton { color: white; background: #484848; border: none; border-radius: 4px;"
            " padding: 5px 8px; font: 10pt 'Segoe UI' }"
            "QPushButton:hover { background: #666 } QPushButton:checked { background: #1976d2 }")
        layout = QHBoxLayout(self.toolbar)
        layout.setContentsMargins(5, 4, 5, 4)
        layout.setSpacing(4)

        def add(text, tip, action):
            button = QPushButton(text, toolTip=tip, clicked=action)
            layout.addWidget(button)
            return button

        self.pick_button = add("框选 / Chọn vùng", "框选中文字幕的位置 / Khoanh vùng phụ đề tiếng Trung", self.pick_region)
        self.run_button = add("", "", self.toggle)
        add("A-", "缩小文字 / Chữ nhỏ hơn", lambda: self.change_font(-2))
        add("A+", "放大文字 / Chữ to hơn", lambda: self.change_font(2))
        self.text_color_button = add("A", "文字颜色 / Màu chữ", lambda: self.pick_color("text_color"))
        self.bg_color_button = add("■", "背景颜色 / Màu nền", lambda: self.pick_color("bg_color"))
        self.opacity = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=100, value=self.settings["bg_opacity"],
                               toolTip="背景不透明度，最左边全透明 / Độ đậm nền, bên trái là trong suốt")
        self.opacity.setFixedWidth(80)
        self.opacity.valueChanged.connect(lambda value: self.set_style("bg_opacity", value))
        layout.addWidget(self.opacity)
        self.original_button = add("中", "同时显示中文原文 / Hiện cả tiếng Trung",
                                   lambda: self.set_style("show_original", self.original_button.isChecked()))
        self.original_button.setCheckable(True)
        self.original_button.setChecked(self.settings["show_original"])
        self.backend_button = add("⚙", "翻译设置 / Cài đặt dịch", self.open_backend)
        self.close_button = add("✕", "关闭程序 / Đóng chương trình", self.close)
        self.update_buttons()
        self.toolbar.move(self.EDGE, self.EDGE)
        self.toolbar.adjustSize()
        self.toolbar.hide()
        self.setMinimumSize(self.toolbar.width() + 2 * self.EDGE, self.toolbar.height() + 60)

    def update_buttons(self):
        running = self.engine.running
        self.run_button.setText("❚❚ 暂停 / Tạm dừng" if running else "▶ 开始 / Bắt đầu")
        self.run_button.setToolTip("暂停翻译 / Tạm dừng dịch" if running else "开始翻译 / Bắt đầu dịch")
        self.run_button.setMinimumWidth(150)
        for button, name in ((self.text_color_button, "text_color"), (self.bg_color_button, "bg_color")):
            button.setStyleSheet(f"color: {self.settings[name]}; background: #888")

    # ---- 显示 ----
    def show_text(self, original, text):
        self.original, self.text, self.quiet = original, text, True
        self.update()

    def show_status(self, text, is_error):
        self.notice, self.notice_error = text, is_error
        self.log(f"STATUS {text}")
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        background = QColor(self.settings["bg_color"])
        # 最低留 1/255：完全透明的像素收不到鼠标，就唤不出工具条、也拖不动了
        background.setAlpha(max(1, round(self.settings["bg_opacity"] * 2.55)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(self.rect(), 8, 8)

        area = self.rect().adjusted(14, 6, -14, -6)
        if self.toolbar.isVisible():
            area.setTop(self.toolbar.geometry().bottom() + 4)
        if self.notice and (self.notice_error or self.toolbar.isVisible() or not self.quiet):
            strip = QRect(area)
            if self.text:
                strip.setTop(area.bottom() - 20)
                area.setBottom(strip.top())
            self.draw_text(painter, strip, self.notice, 13, QColor("#ff8a80" if self.notice_error else "white"))
        if self.text:
            text = self.text
            if self.settings["show_original"] and self.original:
                text = f"{self.original}\n{text}"
            self.draw_text(painter, area, text, self.settings["font_size"], QColor(self.settings["text_color"]))

    @staticmethod
    def draw_text(painter, area, text, max_size, color):
        flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
        for size in range(max_size, 6, -1):  # 放不下就缩小字号，不截断
            font = QFont("Segoe UI", size, QFont.Weight.DemiBold)
            needed = QFontMetrics(font).boundingRect(area, flags, text)
            if needed.height() <= area.height() and needed.width() <= area.width():
                break
        painter.setFont(font)
        painter.setPen(QColor("white" if color.lightness() < 128 else "black"))  # 描边，背景透明时也看得清
        for dx, dy in ((-1, -1), (-1, 1), (1, -1), (1, 1), (0, 2)):
            painter.drawText(area.translated(dx, dy), flags, text)
        painter.setPen(color)
        painter.drawText(area, flags, text)

    # ---- 鼠标：唤出工具条、拖动、改大小 ----
    def enterEvent(self, _):
        self.toolbar.show()
        self.update()

    def leaveEvent(self, _):
        self.toolbar.hide()
        self.update()

    def edges_at(self, pos):
        edges = Qt.Edge(0)
        if pos.x() < self.EDGE:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - self.EDGE:
            edges |= Qt.Edge.RightEdge
        if pos.y() < self.EDGE:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - self.EDGE:
            edges |= Qt.Edge.BottomEdge
        return edges

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            edges = self.edges_at(event.position().toPoint())
            if edges:
                self.windowHandle().startSystemResize(edges)
            else:
                self.windowHandle().startSystemMove()

    def mouseMoveEvent(self, event):
        edges = self.edges_at(event.position().toPoint())
        horizontal = bool(edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge))
        vertical = bool(edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge))
        if horizontal and vertical:
            falling = edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge)
            shape = Qt.CursorShape.SizeFDiagCursor if falling else Qt.CursorShape.SizeBDiagCursor
        elif horizontal:
            shape = Qt.CursorShape.SizeHorCursor
        elif vertical:
            shape = Qt.CursorShape.SizeVerCursor
        else:
            shape = Qt.CursorShape.SizeAllCursor
        self.setCursor(shape)

    def moveEvent(self, _):
        self.remember_rect()

    def resizeEvent(self, _):
        self.remember_rect()

    # ---- 设置 ----
    def remember_rect(self):
        if self.isVisible():
            rect = self.geometry()
            self.settings["overlay_rect"] = [rect.x(), rect.y(), rect.width(), rect.height()]
            self.save_timer.start()

    def save(self):
        try:
            core.save_settings(SETTINGS_PATH, self.settings)
        except OSError:
            self.show_status("设置保存不了，请把程序放到桌面等普通文件夹 / "
                             "Không lưu được cài đặt, hãy để chương trình ở thư mục thường (ví dụ Desktop)", True)

    def set_style(self, name, value):
        self.settings[name] = value
        self.update_buttons()
        self.update()
        self.save_timer.start()

    def change_font(self, step):
        self.set_style("font_size", min(72, max(12, self.settings["font_size"] + step)))

    def pick_color(self, name):
        color = QColorDialog.getColor(QColor(self.settings[name]), self)
        if color.isValid():
            self.set_style(name, color.name())

    def open_backend(self):
        self.backend_dialog.show()
        self.backend_dialog.activateWindow()

    def backend_changed(self):
        self.engine.translator = core.Translator(self.settings)
        self.save_timer.start()

    # ---- 框选 ----
    def pick_region(self):
        if self.pickers:
            return
        self.pickers = [RegionPicker(screen) for screen in QApplication.screens()]
        for picker in self.pickers:
            picker.picked.connect(self.region_picked)
            picker.show()
        self.pickers[0].activateWindow()

    def region_picked(self, region):
        for picker in self.pickers:
            picker.close()
            picker.deleteLater()
        self.pickers = []
        if region is None:
            return
        if region[2] < 30 or region[3] < 15:
            self.show_status("框得太小了，请重新框选 / Vùng chọn quá nhỏ, hãy chọn lại", True)
            return
        self.log(f"REGION {region}")
        self.settings["region"] = region
        self.save_timer.start()
        if not self.engine.running:
            self.show_status("区域已选好，点「开始」 / Đã chọn vùng, bấm «Bắt đầu»", False)

    # ---- 运行 ----
    def toggle(self):
        self.quiet = False
        if self.engine.running:
            self.engine.stop()
            self.show_status("已暂停 / Đã tạm dừng", False)
        elif not self.settings["region"]:
            self.show_status("还没选字幕区域，请先点「框选」 / Chưa chọn vùng phụ đề, hãy bấm «Chọn vùng» trước", True)
        else:
            self.original = self.text = ""
            self.engine.start()
        self.update_buttons()

    def closeEvent(self, _):
        self.save()
        self.hide()
        # 直接结束进程：不等还没返回的网络请求，也避免识别线程还在跑时卸载 DLL 而崩溃或卡住
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.TerminateProcess(wintypes.HANDLE(kernel32.GetCurrentProcess()), 0)


class BackendDialog(QDialog):
    """翻译设置：只放后端项，改了立即生效并保存。"""
    result_ready = Signal(str, bool, object)  # 提示, 是否错误, 模型列表或 None

    def __init__(self, window):
        super().__init__(window)
        self.window_, self.settings = window, window.settings
        self.setWindowTitle("翻译设置 / Cài đặt dịch")
        self.setMinimumWidth(460)
        form = QFormLayout(self)
        self.url = QLineEdit(self.settings["base_url"])
        self.key = QLineEdit(self.settings["api_key"], echoMode=QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("可不填 / Có thể để trống")
        self.model = QComboBox(editable=True)
        self.model.setEditText(self.settings["model"])
        self.model.lineEdit().setPlaceholderText("可不填，自动选 / Để trống sẽ tự chọn")
        self.lang = QComboBox(editable=True)
        self.lang.addItems(["Tiếng Việt / 越南语", "English / 英语", "ไทย / 泰语", "Bahasa Indonesia / 印尼语"])
        self.lang.setEditText(self.settings["target_lang"])
        form.addRow("地址 / Địa chỉ", self.url)
        form.addRow("密钥 / API key", self.key)
        form.addRow("模型 / Mô hình", self.model)
        form.addRow("翻译成 / Dịch sang", self.lang)
        for signal in (self.url.textChanged, self.key.textChanged, self.model.editTextChanged,
                       self.lang.editTextChanged):
            signal.connect(self.changed)
        self.test_button = QPushButton("测试连接 / Kiểm tra kết nối", clicked=lambda: self.call(self.test_backend))
        self.list_button = QPushButton("拉取模型列表 / Lấy danh sách mô hình", clicked=lambda: self.call(self.list_models))
        buttons = QHBoxLayout()
        buttons.addWidget(self.test_button)
        buttons.addWidget(self.list_button)
        form.addRow(buttons)
        self.status = QLabel(wordWrap=True)
        self.status.setMinimumHeight(44)
        form.addRow(self.status)
        self.result_ready.connect(self.done_)

    def changed(self):
        self.settings.update(base_url=self.url.text(), api_key=self.key.text(),
                             model=self.model.currentText(), target_lang=self.lang.currentText())
        self.window_.backend_changed()

    def call(self, action):
        self.test_button.setEnabled(False)
        self.list_button.setEnabled(False)
        self.status.setStyleSheet("")
        self.status.setText("正在连接… / Đang kết nối…")
        translator = core.Translator(self.settings)

        def work():
            try:
                self.result_ready.emit(*action(translator))
            except core.TranslateError as e:
                self.result_ready.emit(str(e), True, None)
            except Exception:
                self.window_.log(traceback.format_exc())
                self.result_ready.emit("连接出错 / Lỗi kết nối", True, None)

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def test_backend(translator):
        started = time.perf_counter()
        result = translator.translate("你好，很高兴认识你")
        return f"连接正常 / Kết nối tốt ({time.perf_counter() - started:.1f}s): {result}", False, None

    @staticmethod
    def list_models(translator):
        models = translator.models()
        return f"找到 {len(models)} 个模型 / Tìm thấy {len(models)} mô hình", False, models

    def done_(self, text, is_error, models):
        self.test_button.setEnabled(True)
        self.list_button.setEnabled(True)
        if models:
            current = self.model.currentText()
            self.model.blockSignals(True)
            self.model.clear()
            self.model.addItems(models)
            self.model.setEditText(current)
            self.model.blockSignals(False)
        self.status.setText(text)
        self.status.setStyleSheet("color: #d32f2f" if is_error else "color: #2e7d32")


def selftest():
    """生成中文字幕图 → OCR → 默认后端翻译，结果写到程序目录的 selftest.txt。"""
    import numpy as np

    lines, ok = [f"sub-overlay selftest {time.strftime('%Y-%m-%d %H:%M:%S')}", f"exe: {sys.executable}"], False
    try:
        expected = "妈，我回来了，你怎么哭了？"
        image = QImage(1000, 160, QImage.Format.Format_RGB888)
        image.fill(QColor("#304050"))
        painter = QPainter(image)
        painter.setFont(QFont("Microsoft YaHei", 32))
        painter.setPen(QColor("white"))
        painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, expected)
        painter.end()
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(160, image.bytesPerLine())[:, :3000]
        bgr = pixels.reshape(160, 1000, 3)[:, :, ::-1].copy()

        t = time.perf_counter()
        ocr = core.Ocr()
        lines.append(f"load OCR: {(time.perf_counter() - t) * 1000:.0f} ms")
        for name in ("first OCR", "second OCR"):
            t = time.perf_counter()
            text = ocr.read(bgr)
            lines.append(f"{name}: {(time.perf_counter() - t) * 1000:.0f} ms -> {text}")
        lines.append(f"OCR correct: {core.normalize(text) == core.normalize(expected)}  (expected {expected})")

        translator = core.Translator(core.load_settings(SETTINGS_PATH))
        lines.append(f"backend: {translator.base}  {translator.model}")
        for source in (text, "你别骗我了，我什么都知道。"):
            t = time.perf_counter()
            result = translator.translate(source)
            lines.append(f"translate: {(time.perf_counter() - t) * 1000:.0f} ms  {source} -> {result}")
        ok = core.normalize(text) == core.normalize(expected)
    except core.TranslateError as e:
        lines.append(f"translate failed: {e}")
    except Exception:
        lines.append(traceback.format_exc())
    lines.append("RESULT: " + ("PASS" if ok else "FAIL"))
    with open(os.path.join(APP_DIR, "selftest.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--region", help="调试：x,y,w,h 物理像素")
    parser.add_argument("--autostart", action="store_true", help="调试：启动后自动开始")
    parser.add_argument("--log", help="调试：把识别、译文和耗时追加到这个文件")
    parser.add_argument("--allow-capture", action="store_true", help="调试：允许被截屏（只为拍演示图）")
    args = parser.parse_args()

    app = QApplication(sys.argv[:1])
    if args.selftest:
        sys.exit(selftest())

    def log(text):
        if args.log:
            with open(args.log, "a", encoding="utf-8") as f:
                f.write(f"{time.time():.3f} {text}\n")

    settings = core.load_settings(SETTINGS_PATH)
    if args.region:
        settings["region"] = [int(v) for v in args.region.split(",")]
    window = SubtitleWindow(settings, log)

    def on_crash(kind, error, trace):
        log("".join(traceback.format_exception(kind, error, trace)))
        window.show_status("程序出了点问题，请重新打开 / Chương trình gặp lỗi, hãy mở lại", True)

    sys.excepthook = on_crash
    if not args.allow_capture:
        excluder = CaptureExcluder(app)
        excluder.failed.connect(lambda: window.show_status(
            "字幕窗请不要盖住中文字幕 / Đừng để cửa sổ dịch che phụ đề tiếng Trung", True))
        app.installEventFilter(excluder)
    window.show()
    if args.autostart:
        window.toggle()
    app.exec()


if __name__ == "__main__":
    main()
