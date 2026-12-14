#!/usr/bin/env python3
# Website     : www.Adeept.com
import argparse
import json
import re
import signal
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRect, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QColorDialog, QComboBox, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QSizePolicy, QSlider, QToolButton, QVBoxLayout, QWidget,
)

LOGO = Path(__file__).resolve().with_name("logo.png")

STYLE = """
QWidget { background:#161a1d; color:#e1f5fe; font-family:"Segoe UI","PingFang SC","Noto Sans CJK SC","DejaVu Sans","Helvetica Neue",sans-serif; font-size:12px; }
QGroupBox { border:1px solid #263238; border-radius:6px; margin-top:9px; padding-top:6px; }
QGroupBox::title { subcontrol-origin:margin; left:8px; padding:0 4px; color:#81d4fa; }
QToolButton, QPushButton { background:#0277bd; border:none; border-radius:4px; padding:4px 6px; }
QToolButton:hover, QPushButton:hover { background:#0288d1; }
QToolButton:pressed, QPushButton:pressed { background:#01579b; }
QToolButton:disabled, QPushButton:disabled { background:#37474f; color:#78909c; }
QLineEdit, QComboBox { background:#0f1214; border:1px solid #37474f; border-radius:3px; padding:3px 6px; }
QSlider::groove:horizontal { height:4px; background:#37474f; border-radius:2px; }
QSlider::handle:horizontal { width:14px; margin:-5px 0; border-radius:7px; background:#4fc3f7; }
QPlainTextEdit { border:1px solid #263238; border-radius:4px; background:#0f1214; font-family:Consolas; font-size:11px; }
QLabel#brand { background:transparent; }
"""

BOX_STYLE = """
QGroupBox {{ border:1px solid {border}; }}
QGroupBox::title {{ color:{title}; }}
QToolButton, QPushButton {{ background:{base}; }}
QToolButton:hover, QPushButton:hover {{ background:{hover}; }}
QToolButton:pressed, QPushButton:pressed {{ background:{press}; }}
QToolButton:checked {{ background:{checked}; }}
"""

ACCENTS = {
    "drive": "#1565c0",
    "gait": "#6d4c41",
    "gimbal": "#00796b",
    "balance": "#00897b",
    "modes": "#5e35b1",
    "aux": "#546e7a",
    "led": "#c62828",
    "lights": "#ef6c00",
    "find": "#00838f",
    "vision": "#00838f",
}


def nice(name):
    tokens = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|[0-9]+", name)
    return " ".join(token[0].upper() + token[1:] for token in tokens)


class CommandLink(QObject):
    PORT = 8888
    online_changed = Signal(bool)
    reply = Signal(str, object)
    notice = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._online = False
        self._socket = QWebSocket(parent=self)
        self._socket.connected.connect(self._opened)
        self._socket.disconnected.connect(self._closed)
        self._socket.textMessageReceived.connect(self._received)
        self._socket.errorOccurred.connect(self._failed)

    @property
    def online(self):
        return self._online

    def open(self, host):
        self.close()
        self._socket.open(QUrl("ws://%s:%d" % (host, self.PORT)))

    def close(self):
        self._socket.close()

    def send(self, command):
        if not self._online:
            return False
        self._socket.sendTextMessage(command)
        return True

    def send_object(self, payload):
        return self.send(json.dumps(payload, ensure_ascii=False))

    def _opened(self):
        self._online = True
        self.online_changed.emit(True)

    def _closed(self):
        if self._online:
            self._online = False
            self.online_changed.emit(False)

    def _failed(self, _error):
        self._closed()
        self.notice.emit("control link error: %s" % self._socket.errorString())

    def _received(self, text):
        try:
            message = json.loads(text)
        except ValueError:
            self.notice.emit(text.strip())
            return
        if message.get("status") != "ok":
            self.notice.emit(str(message.get("data")))
            return
        self.reply.emit(message.get("title") or "", message.get("data"))


class VideoFeed(QObject):
    PORT = 5000
    frame = Signal(QImage)
    online_changed = Signal(bool)
    notice = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._net = QNetworkAccessManager(self)
        self._reply = None
        self._buffer = b""
        self._host = None
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(2000)
        self._retry.timeout.connect(self._request)

    @property
    def online(self):
        return self._reply is not None

    def open(self, host):
        self.close()
        self._host = host
        self._request()

    def close(self):
        self._retry.stop()
        self._host = None
        self._drop()

    def _drop(self):
        reply, self._reply = self._reply, None
        self._buffer = b""
        if reply is None:
            return
        reply.abort()
        reply.deleteLater()
        self.online_changed.emit(False)

    def _request(self):
        if not self._host or self._reply is not None:
            return
        request = QNetworkRequest(QUrl("http://%s:%d/video_feed" % (self._host, self.PORT)))
        request.setRawHeader(b"Cache-Control", b"no-cache")
        reply = self._net.get(request)
        reply.setReadBufferSize(0)
        reply.readyRead.connect(self._read)
        reply.finished.connect(self._finished)
        self._reply = reply
        self.online_changed.emit(True)

    def _read(self):
        if self._reply is None:
            return
        data = self._reply.readAll().data()
        if not data:
            return
        self._buffer += data
        while True:
            head = self._buffer.find(b"\r\n\r\n")
            if head < 0:
                break
            tail = self._buffer.find(b"\xff\xd9", head + 4)
            if tail < 0:
                break
            jpeg = self._buffer[head + 4:tail + 2]
            self._buffer = self._buffer[tail + 2:]
            image = QImage.fromData(jpeg, "JPG")
            if not image.isNull():
                self.frame.emit(image)
        if len(self._buffer) > 1 << 20:
            self._buffer = self._buffer[-4096:]

    def _finished(self):
        reply, self._reply = self._reply, None
        if reply is None:
            return
        code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        if code is not None and int(code) != 200:
            self.notice.emit("video: HTTP %s, vision not running" % code)
        elif reply.error() != QNetworkReply.NoError:
            self.notice.emit("video: %s" % reply.errorString())
        else:
            self.notice.emit("video stream ended")
        reply.deleteLater()
        self.online_changed.emit(False)
        if self._host:
            self._retry.start()


class VideoView(QWidget):
    picked = Signal(int, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image = None
        self.setMinimumSize(620, 360)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)

    def show_frame(self, image):
        self._image = image
        self.update()

    def clear(self):
        self._image = None
        self.update()

    def _frame_rect(self):
        if self._image is None or self._image.isNull():
            return QRect()
        scale = min(self.width() / self._image.width(), self.height() / self._image.height())
        width = max(1, int(self._image.width() * scale))
        height = max(1, int(self._image.height() * scale))
        return QRect((self.width() - width) // 2, (self.height() - height) // 2, width, height)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.black)
        if self._image is None:
            painter.setPen(QColor("#78909c"))
            painter.drawText(self.rect(), Qt.AlignCenter, "camera offline — connect to see the stream")
            return
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(self._frame_rect(), self._image)

    def mousePressEvent(self, event):
        rect = self._frame_rect()
        point = event.position().toPoint()
        if self._image is None or not rect.contains(point):
            return
        x = (point.x() - rect.x()) * self._image.width() // rect.width()
        y = (point.y() - rect.y()) * self._image.height() // rect.height()
        color = self._image.pixelColor(x, y)
        self.picked.emit(color.red(), color.green(), color.blue())


class Client(QWidget):
    KEYS = {
        Qt.Key_Up: "forward",
        Qt.Key_Down: "backward",
        Qt.Key_Left: "left",
        Qt.Key_Right: "right",
    }
    SPEED = (0, 100, 60)

    def __init__(self, host=""):
        super().__init__()
        self.setWindowTitle("Adeept RaspClaws Metal — App Client")
        self.resize(1340, 932)
        self.setMinimumSize(1200, 908)
        self.setStyleSheet(STYLE)
        mark = QPixmap(str(LOGO))
        if not mark.isNull():
            self.setWindowIcon(QIcon(mark))
        self._store = QSettings("Adeept", "Adeept RaspClaws-Metal App")
        self._link = CommandLink(self)
        self._video = VideoFeed(self)
        self._modes = QButtonGroup(self)
        self._modes.setExclusive(False)
        self._gaits = QButtonGroup(self)
        self._gaits.setExclusive(True)
        self._lights = QButtonGroup(self)
        self._lights.setExclusive(True)
        self._active_mode = None
        self._suppress_modes = False
        self._held = set()
        self._rgb = QColor(str(self._store.value("lightColor", "#0288d1")))
        self._effect = "breath"
        self._build()
        self._wire()
        QApplication.instance().installEventFilter(self)
        if host:
            self._host.setText(host)
            self._toggle()

    def _box(self, title, layout, accent):
        box = QGroupBox(title)
        base = QColor(accent)
        box.setStyleSheet(BOX_STYLE.format(
            border=base.name(), title=base.lighter(150).name(), base=base.name(),
            hover=base.lighter(118).name(), press=base.darker(118).name(),
            checked=base.lighter(155).name()))
        box.setLayout(layout)
        return box

    def _hold(self, text, command, release, size=(64, 38)):
        button = QToolButton()
        button.setText(text)
        button.setToolTip(command)
        button.setMinimumSize(*size)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        button.pressed.connect(lambda: self._command(command))
        button.released.connect(lambda: self._command(release))
        return button

    def _mode_button(self, text, command, stop, tip=None, height=32):
        button = QToolButton()
        button.setText(text)
        button.setToolTip(tip or "%s / %s" % (command, stop))
        button.setCheckable(True)
        button.setMinimumHeight(height)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        button.setProperty("command", command)
        button.setProperty("stop", stop)
        button.toggled.connect(lambda on, btn=button: self._mode_toggled(btn, on))
        self._modes.addButton(button)
        return button

    def _brand(self):
        label = QLabel()
        label.setObjectName("brand")
        pixmap = QPixmap(str(LOGO))
        if not pixmap.isNull():
            label.setPixmap(pixmap.scaledToHeight(30, Qt.SmoothTransformation))
            label.setToolTip("Adeept RaspClaws Metal")
        else:
            label.setText("Adeept")
        return label

    def _build(self):
        self._host = QLineEdit(str(self._store.value("host", "192.168.4.1")))
        self._host.setPlaceholderText("Robot Server IP")
        self._host.setFixedWidth(150)
        self._toggle_button = QPushButton("Connect")
        self._toggle_button.setFixedWidth(96)
        self._state = QLabel("offline")
        self._temp = QLabel("TEMP --")
        self._load = QLabel("LOAD --")
        self._ram = QLabel("RAM --")
        self._battery = QLabel("BATT --")
        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(self._brand())
        bar.addWidget(QLabel("Robot Server IP:"))
        bar.addWidget(self._host)
        bar.addWidget(self._toggle_button)
        bar.addWidget(self._state)
        bar.addStretch(1)
        for label in (self._temp, self._load, self._ram, self._battery):
            label.setStyleSheet("color:#4fc3f7;padding-left:10px")
            bar.addWidget(label)
        self._video_view = VideoView()
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(300)
        self._log.setFixedHeight(182)
        left = QVBoxLayout()
        left.setContentsMargins(9, 9, 9, 0)
        left.setSpacing(8)
        for box in (self._drive_box(), self._gait_box(), self._gimbal_box(), self._balance_box(),
                    self._mode_box(), self._aux_box(), self._led_box(), self._light_box()):
            left.addWidget(box)
        left.addStretch(1)
        panel = QWidget()
        panel.setLayout(left)
        panel.setFixedWidth(380)
        vision = QHBoxLayout()
        vision.setSpacing(8)
        vision.addWidget(self._find_box(), 1)
        vision.addWidget(self._line_box(), 1)
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self._video_view, 1)
        right.addLayout(vision)
        right.addWidget(self._log)
        body = QHBoxLayout()
        body.addWidget(panel)
        body.addLayout(right, 1)
        root = QVBoxLayout(self)
        root.addLayout(bar)
        root.addLayout(body, 1)
        self._paint_state(False)

    def _drive_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self._hold("Forward", "forward", "stop"), 0, 0, 1, 2)
        grid.addWidget(self._hold("Turn Left", "left", "stop"), 1, 0)
        grid.addWidget(self._hold("Turn Right", "right", "stop"), 1, 1)
        grid.addWidget(self._hold("Backward", "backward", "stop"), 2, 0, 1, 2)
        low, high, start = self.SPEED
        self._speed_label = QLabel("--")
        self._speed_label.setFixedWidth(30)
        self._speed = QSlider(Qt.Horizontal)
        self._speed.setRange(low, high)
        self._speed.setSingleStep(5)
        self._speed.setPageStep(10)
        self._speed.setValue(max(low, min(high, int(self._store.value("speed", start)))))
        self._speed_label.setText(str(self._speed.value()))
        self._speed.valueChanged.connect(self._speed_changed)
        row = QHBoxLayout()
        row.setContentsMargins(0, 10, 0, 0)
        row.addWidget(QLabel("Speed"))
        row.addWidget(self._speed, 1)
        row.addWidget(self._speed_label)
        grid.addLayout(row, 3, 0, 1, 2)
        return self._box("Drive", grid, ACCENTS["drive"])

    def _gait_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        for column, (text, command, gait) in enumerate((("Fast", "fast", "tripod"), ("Slow", "slow", "ripple"))):
            button = QToolButton()
            button.setText(text)
            button.setToolTip("%s — %s gait" % (command, gait))
            button.setCheckable(True)
            button.setMinimumHeight(32)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.toggled.connect(lambda on, cmd=command: on and self._command(cmd))
            self._gaits.addButton(button)
            grid.addWidget(button, 0, column)
        self._gaits.buttons()[0].setChecked(True)
        return self._box("Gait", grid, ACCENTS["gait"])

    def _gimbal_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self._hold("Cam Up", "up", "udstop", (150, 32)), 0, 0, 1, 2)
        grid.addWidget(self._hold("Cam Left", "lookleft", "lrstop", (150, 32)), 1, 0)
        grid.addWidget(self._hold("Cam Right", "lookright", "lrstop", (150, 32)), 1, 1)
        grid.addWidget(self._hold("Cam Down", "down", "udstop", (150, 32)), 2, 0, 1, 2)
        return self._box("Gimbal", grid, ACCENTS["gimbal"])

    def _balance_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.addWidget(self._mode_button("Steady", "steadycamera", "steadycameraOff",
                                         "MPU6050 levelling of the six legs", 30), 0, 0)
        return self._box("Balance", grid, ACCENTS["balance"])

    def _mode_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self._mode_button("Automatic", "automatic", "stop"), 0, 0)
        grid.addWidget(self._mode_button("Keep Distance", "keepDistance", "stop"), 0, 1)
        grid.addWidget(self._mode_button("Motion Get", "motionGet", "stop"), 1, 0, 1, 2)
        return self._box("Modes", grid, ACCENTS["modes"])

    def _find_box(self):
        row = QHBoxLayout()
        row.setSpacing(5)
        self._find = self._mode_button("Find Color", "findColor", "stopCV", "findColor / stopCV")
        self._find_rgb = QColor(str(self._store.value("findColor", "#e53935")))
        self._find_swatch = QToolButton()
        self._find_swatch.setFixedSize(38, 32)
        self._find_swatch.setToolTip("colour to track, click the video to sample")
        self._find_swatch.clicked.connect(self._pick_find_rgb)
        self._find_label = QLabel(self._find_rgb.name().upper())
        self._find_label.setStyleSheet("color:#8fb3ba")
        pick = QPushButton("RGB")
        pick.setFixedWidth(44)
        pick.clicked.connect(self._pick_find_rgb)
        row.addWidget(self._find, 1)
        row.addWidget(self._find_swatch)
        row.addWidget(self._find_label)
        row.addWidget(pick)
        self._refresh_find_swatch()
        return self._box("Find Color", row, ACCENTS["find"])

    def _line_box(self):
        row = QHBoxLayout()
        row.setSpacing(6)
        self._line = self._mode_button("Line Follow", "CVFL", "stopCV", "CVFL / stopCV")
        self._line_color = QComboBox()
        self._line_color.setFixedWidth(96)
        self._line_color.addItems(("White line", "Black line"))
        self._line_color.currentIndexChanged.connect(
            lambda index: self._command("CVFLColorSet %d" % (1 - index)))
        row.addWidget(self._line, 1)
        row.addWidget(self._line_color)
        return self._box("Line Follower", row, ACCENTS["vision"])

    def _aux_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        home = QPushButton("Home")
        home.setToolTip("DTS — every joint back to its calibrated neutral")
        home.clicked.connect(lambda: self._command("DTS"))
        self._buzzer = QToolButton()
        self._buzzer.setText("Buzzer Music")
        self._buzzer.setToolTip("Buzzer_Music / Buzzer_Music_Off")
        self._buzzer.setCheckable(True)
        self._buzzer.setMinimumHeight(30)
        self._buzzer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._buzzer.toggled.connect(self._buzzer_changed)
        grid.addWidget(home, 0, 0)
        grid.addWidget(self._buzzer, 0, 1)
        return self._box("Auxiliary", grid, ACCENTS["aux"])

    def _led_box(self):
        row = QHBoxLayout()
        row.setSpacing(4)
        for port in (1, 2, 3):
            button = QToolButton()
            button.setText("P%d" % port)
            button.setToolTip("switch_%d_on / switch_%d_off" % (port, port))
            button.setCheckable(True)
            button.setMinimumHeight(30)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.toggled.connect(lambda on, p=port: self._command("switch_%d_%s" % (p, "on" if on else "off")))
            row.addWidget(button)
        return self._box("Onboard LED", row, ACCENTS["led"])

    def _light_box(self):
        grid = QGridLayout()
        grid.setSpacing(4)
        for column, effect in enumerate(("police", "rainbow", "flowing", "breath")):
            button = QToolButton()
            button.setText(nice(effect))
            button.setToolTip(effect)
            button.setCheckable(True)
            button.setMinimumHeight(28)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.toggled.connect(lambda on, name=effect: on and self._light_effect(name))
            self._lights.addButton(button)
            grid.addWidget(button, 0, column)
            grid.setColumnStretch(column, 1)
        self._light_swatch = QToolButton()
        self._light_swatch.setFixedSize(38, 28)
        self._light_swatch.setToolTip("colour sent to flowing / breath")
        self._light_swatch.clicked.connect(self._pick_rgb)
        self._rgb_label = QLabel(self._rgb.name().upper())
        self._rgb_label.setStyleSheet("color:#8fb3ba")
        pick = QPushButton("RGB")
        pick.clicked.connect(self._pick_rgb)
        off = QPushButton("Off")
        off.setToolTip("policeOff — back to gentle blue breathing")
        off.clicked.connect(self._light_off)
        grid.addWidget(self._light_swatch, 1, 0)
        grid.addWidget(self._rgb_label, 1, 1)
        grid.addWidget(pick, 1, 2)
        grid.addWidget(off, 1, 3)
        self._refresh_swatch()
        return self._box("WS2812 Lights", grid, ACCENTS["lights"])

    def _wire(self):
        self._toggle_button.clicked.connect(self._toggle)
        self._link.online_changed.connect(self._paint_state)
        self._link.reply.connect(self._on_reply)
        self._link.notice.connect(self._log_line)
        self._video.frame.connect(self._video_view.show_frame)
        self._video.notice.connect(self._log_line)
        self._video_view.picked.connect(self._sample_color)
        self._poll = QTimer(self)
        self._poll.setInterval(3000)
        self._poll.timeout.connect(self._poll_info)

    def _toggle(self):
        if self._link.online:
            self._link.send("stop")
            self._poll.stop()
            self._link.close()
            self._video.close()
            self._video_view.clear()
            self._clear_modes()
            self._log_line("disconnected")
            return
        host = self._host.text().strip()
        if not host:
            self._log_line("enter the robot IP first")
            return
        self._store.setValue("host", host)
        self._log_line("connecting to %s" % host)
        self._link.open(host)
        self._video.open(host)
        self._poll.start()

    def _paint_state(self, online):
        self._state.setText("online" if online else "offline")
        self._state.setStyleSheet("color:%s;font-weight:600" % ("#66bb6a" if online else "#ef5350"))
        self._toggle_button.setText("Disconnect" if online else "Connect")
        if online:
            self._command("get_info", quiet=True)
            self._command("wsB %d" % self._speed.value(), quiet=True)

    def _command(self, text, quiet=False):
        if not self._link.send(text):
            return False
        if not quiet:
            self._log_line("> " + text)
        return True

    def _speed_changed(self, value):
        self._speed_label.setText(str(value))
        self._store.setValue("speed", value)
        self._command("wsB %d" % value, quiet=True)

    def _clear_modes(self):
        self._suppress_modes = True
        for button in self._modes.buttons():
            button.setChecked(False)
        self._suppress_modes = False
        self._active_mode = None

    def _start_mode(self, button):
        command = button.property("command")
        self._active_mode = command
        self._suppress_modes = True
        for other in self._modes.buttons():
            other.setChecked(other is button)
        self._suppress_modes = False
        if command == "findColor":
            self._send_find_color()
        self._command(command)

    def _mode_toggled(self, button, on):
        if self._suppress_modes:
            return
        if on:
            self._start_mode(button)
        elif self._active_mode == button.property("command"):
            self._active_mode = None
            self._command(button.property("stop"))

    def _stop_all(self):
        self._clear_modes()
        self._command("stop")

    def _light_effect(self, effect):
        self._effect = effect
        payload = {"lightMode": effect}
        if effect in ("flowing", "breath"):
            payload["data"] = [self._rgb.red(), self._rgb.green(), self._rgb.blue()]
        if self._link.send_object(payload):
            self._log_line("> %s %s" % (effect, self._rgb.name().upper()))

    def _light_off(self):
        self._lights.setExclusive(False)
        for button in self._lights.buttons():
            button.setChecked(False)
        self._lights.setExclusive(True)
        self._effect = "breath"
        self._command("policeOff")

    def _pick_rgb(self):
        color = QColorDialog.getColor(self._rgb, self, "Light RGB")
        if not color.isValid():
            return
        self._rgb = color
        self._store.setValue("lightColor", color.name())
        self._refresh_swatch()
        if self._effect in ("flowing", "breath"):
            self._light_effect(self._effect)

    def _refresh_swatch(self):
        self._light_swatch.setStyleSheet("background:%s;border:1px solid %s;border-radius:4px"
                                         % (self._rgb.name(), self._rgb.darker(140).name()))
        self._rgb_label.setText(self._rgb.name().upper())

    def _refresh_find_swatch(self):
        self._find_swatch.setStyleSheet("background:%s;border:1px solid %s;border-radius:4px"
                                        % (self._find_rgb.name(),
                                           self._find_rgb.darker(140).name()))
        self._find_label.setText(self._find_rgb.name().upper())

    def _send_find_color(self):
        red, green, blue = self._find_rgb.red(), self._find_rgb.green(), self._find_rgb.blue()
        if self._link.send_object({"title": "findColorSet", "data": [red, green, blue]}):
            self._log_line("> findColorSet %s" % self._find_rgb.name().upper())
        return [red, green, blue]

    def _pick_find_rgb(self):
        color = QColorDialog.getColor(self._find_rgb, self, "Find Color RGB")
        if not color.isValid():
            return
        self._find_rgb = color
        self._store.setValue("findColor", color.name())
        self._refresh_find_swatch()
        if self._find.isChecked():
            self._send_find_color()

    def _buzzer_changed(self, on):
        self._command("Buzzer_Music" if on else "Buzzer_Music_Off")

    def _sample_color(self, red, green, blue):
        self._find_rgb = QColor(red, green, blue)
        self._store.setValue("findColor", self._find_rgb.name())
        self._refresh_find_swatch()
        self._link.send_object({"title": "findColorSet", "data": [red, green, blue]})
        self._log_line("colour sampled %s" % self._find_rgb.name().upper())

    def _poll_info(self):
        if self._link.online:
            self._link.send("get_info")

    def _on_reply(self, title, data):
        if title == "get_info" and isinstance(data, list):
            self._show_info(data)
        elif title == "gait" and data:
            self._log_line("gait: %s" % data)

    def _show_info(self, data):
        values = ["--"] * 4
        for index, value in enumerate(data[:4]):
            values[index] = "--" if value is None else value
        self._temp.setText("TEMP %s°C" % values[0])
        self._load.setText("LOAD %s%%" % values[1])
        self._ram.setText("RAM %s%%" % values[2])
        self._battery.setText("BATT %s%%" % values[3])

    def _log_line(self, text):
        self._log.appendPlainText(text)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.KeyPress, QEvent.KeyRelease):
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QLineEdit, QComboBox, QPlainTextEdit)):
                if event.key() == Qt.Key_Escape and event.type() == QEvent.KeyPress:
                    self._stop_all()
                    return True
                if event.key() in self.KEYS:
                    self._drive_key(event.key(), event)
                    return True
        return super().eventFilter(watched, event)

    def _drive_key(self, key, event):
        if event.isAutoRepeat():
            return
        if event.type() == QEvent.KeyPress:
            self._held.add(key)
            self._command(self.KEYS[key], quiet=True)
            return
        self._held.discard(key)
        if not self._held:
            self._command("stop", quiet=True)

    def shutdown(self):
        if self._link.online:
            self._link.send("stop")
        self._poll.stop()
        self._link.close()
        self._video.close()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Adeept RaspClaws Metal app-mode desktop client")
    parser.add_argument("--host", default="192.168.4.1", help="Robot Server IP, connect immediately")
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    window = Client(args.host)

    def _quit(*_):
        window.shutdown()
        app.quit()

    signal.signal(signal.SIGINT, _quit)
    pulse = QTimer()
    pulse.timeout.connect(lambda: None)
    pulse.start(200)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
