#!/usr/bin/env python3
"""
Video2GIF — simple video → animated GIF converter (PyQt6 + FFmpeg).
Drag a video, tweak duration/FPS/size, preview optional GIF, export or batch convert.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QMouseEvent,
    QMovie,
    QPainter,
    QPen,
)
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v"}
VIDEO_FILTER = "Video files (*.mp4 *.mov *.avi *.webm *.mkv *.m4v);;All files (*)"


class DropVideoWidget(QVideoWidget):
    """接受拖放的视频区域（加载后仍可拖入替换）。"""

    fileDropped = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and Path(path).suffix.lower() in VIDEO_EXTENSIONS:
                self.fileDropped.emit(path)
                break
        event.acceptProposedAction()


class DropHintLabel(QLabel):
    """虚线提示区，拖放打开视频。"""

    fileDropped = pyqtSignal(str)

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and Path(path).suffix.lower() in VIDEO_EXTENSIONS:
                self.fileDropped.emit(path)
                break
        event.acceptProposedAction()


def which(cmd: str) -> str | None:
    return shutil.which(cmd)


def probe_duration_seconds(video_path: str) -> float | None:
    ffprobe = which("ffprobe")
    if not ffprobe:
        return None
    r = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            video_path,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if r.returncode != 0:
        return None
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


class FFmpegJob(QThread):
    finished_ok = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(
        self,
        input_path: str,
        output_path: str,
        start_sec: float,
        duration_sec: float,
        fps: int,
        width: int,
        use_palette: bool,
    ) -> None:
        super().__init__()
        self.input_path = input_path
        self.output_path = output_path
        self.start_sec = start_sec
        self.duration_sec = duration_sec
        self.fps = fps
        self.width = width
        self.use_palette = use_palette

    def run(self) -> None:
        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            self.failed.emit("未找到 ffmpeg，请先安装并加入 PATH（例如 macOS: brew install ffmpeg）")
            return

        scale = f"scale={self.width}:-1:flags=lanczos"
        fps_part = f"fps={self.fps}"
        if self.use_palette:
            vf = (
                f"{fps_part},{scale},split[s0][s1];"
                "[s0]palettegen=stats_mode=full[p];"
                "[s1][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle"
            )
        else:
            vf = f"{fps_part},{scale}"

        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(self.start_sec),
            "-t",
            str(self.duration_sec),
            "-i",
            self.input_path,
            "-vf",
            vf,
            "-y",
            self.output_path,
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            self.failed.emit("转换超时，请缩短时长或降低分辨率/FPS。")
            return
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip() or "未知错误"
            self.failed.emit(err[:800])
            return
        self.finished_ok.emit()


def parse_positive_int(text: str, default: int) -> int:
    try:
        v = int(text.strip())
        return v if v > 0 else default
    except ValueError:
        return default


def format_timecode(sec: float) -> str:
    if sec < 0:
        sec = 0.0
    m = int(sec // 60)
    s = sec - m * 60
    if m >= 60:
        h = m // 60
        m = m % 60
        return f"{h:d}:{m:02d}:{s:05.2f}"
    return f"{m:d}:{s:05.2f}"


class RangeTimelineWidget(QWidget):
    """
    时间轴：显示播放头、可选导出区间 [start, end]。
    拖动左右手柄设置起止；点击轨道跳转播放位置；拖动时 seek 视频预览。
    """

    selectionChanged = pyqtSignal(float, float)  # start_sec, end_sec
    playheadSeek = pyqtSignal(float)  # sec

    HANDLE_PIX = 8
    MIN_GAP_SEC = 0.08

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._duration_sec = 1.0
        self._start_sec = 0.0
        self._end_sec = 1.0
        self._playhead_sec = 0.0
        self._drag: str | None = None  # "start" | "end" | "scrub"
        self.setMinimumHeight(46)
        self.setMouseTracking(True)

    def set_duration(self, sec: float) -> None:
        sec = max(sec, 0.01)
        self._duration_sec = sec
        self._start_sec = max(0.0, min(self._start_sec, sec - self.MIN_GAP_SEC))
        self._end_sec = max(self._start_sec + self.MIN_GAP_SEC, min(self._end_sec, sec))
        self._playhead_sec = min(self._playhead_sec, sec)
        self.update()

    def set_range(self, start_sec: float, end_sec: float) -> None:
        d = self._duration_sec
        lo = 0.0
        hi = d
        self._start_sec = max(lo, min(start_sec, hi - self.MIN_GAP_SEC))
        self._end_sec = max(self._start_sec + self.MIN_GAP_SEC, min(end_sec, hi))
        self.update()

    def set_playhead(self, sec: float) -> None:
        self._playhead_sec = max(0.0, min(sec, self._duration_sec))
        self.update()

    def start_sec(self) -> float:
        return self._start_sec

    def end_sec(self) -> float:
        return self._end_sec

    def duration_sec(self) -> float:
        return self._duration_sec

    def _inner_rect(self) -> QRectF:
        m = self.HANDLE_PIX + 2
        return QRectF(m, 10, max(self.width() - 2 * m, 1), 18)

    def _sec_to_x(self, sec: float, rect: QRectF) -> float:
        if self._duration_sec <= 0:
            return rect.left()
        t = max(0.0, min(sec / self._duration_sec, 1.0))
        return rect.left() + t * rect.width()

    def _x_to_sec(self, x: float, rect: QRectF) -> float:
        if rect.width() <= 0:
            return 0.0
        t = (x - rect.left()) / rect.width()
        t = max(0.0, min(t, 1.0))
        return t * self._duration_sec

    def _handle_hit(self, x: float, rect: QRectF) -> str | None:
        xs = self._sec_to_x(self._start_sec, rect)
        xe = self._sec_to_x(self._end_sec, rect)
        tol = self.HANDLE_PIX + 4
        if abs(x - xs) <= tol:
            return "start"
        if abs(x - xe) <= tol:
            return "end"
        return None

    def paintEvent(self, event) -> None:
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self._inner_rect()

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(230, 230, 230)))
        p.drawRoundedRect(rect, 3, 3)

        x0 = self._sec_to_x(self._start_sec, rect)
        x1 = self._sec_to_x(self._end_sec, rect)
        sel = QRectF(x0, rect.top(), max(x1 - x0, 1.0), rect.height())
        p.setBrush(QBrush(QColor(100, 149, 237, 120)))
        p.drawRoundedRect(sel, 2, 2)

        phx = self._sec_to_x(self._playhead_sec, rect)
        p.setPen(QPen(QColor(220, 60, 60), 2))
        p.drawLine(QPointF(phx, rect.top() - 2), QPointF(phx, rect.bottom() + 2))

        for tag, sec in (("start", self._start_sec), ("end", self._end_sec)):
            hx = self._sec_to_x(sec, rect)
            p.setPen(QPen(QColor(40, 40, 40), 1))
            p.setBrush(QBrush(QColor(255, 255, 255)))
            p.drawEllipse(QRectF(hx - self.HANDLE_PIX / 2, rect.center().y() - self.HANDLE_PIX / 2, self.HANDLE_PIX, self.HANDLE_PIX))
            p.setPen(QPen(QColor(80, 80, 200) if tag == "start" else QColor(200, 80, 80)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(hx - self.HANDLE_PIX / 2, rect.center().y() - self.HANDLE_PIX / 2, self.HANDLE_PIX, self.HANDLE_PIX))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        rect = self._inner_rect()
        x = float(event.position().x())
        hit = self._handle_hit(x, rect)
        if hit:
            self._drag = hit
        else:
            self._drag = "scrub"
            sec = self._x_to_sec(x, rect)
            self.playheadSeek.emit(sec)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._drag:
            super().mouseMoveEvent(event)
            return
        rect = self._inner_rect()
        x = float(event.position().x())
        sec = self._x_to_sec(x, rect)

        if self._drag == "start":
            self._start_sec = max(0.0, min(sec, self._end_sec - self.MIN_GAP_SEC))
            self.selectionChanged.emit(self._start_sec, self._end_sec)
            self.playheadSeek.emit(self._start_sec)
        elif self._drag == "end":
            self._end_sec = max(self._start_sec + self.MIN_GAP_SEC, min(sec, self._duration_sec))
            self.selectionChanged.emit(self._start_sec, self._end_sec)
            self.playheadSeek.emit(self._end_sec)
        elif self._drag == "scrub" and event.buttons() & Qt.MouseButton.LeftButton:
            self.playheadSeek.emit(sec)

        self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
        event.accept()

    def enterEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)


class Video2GIFWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Video2GIF")
        self.setMinimumSize(920, 640)
        self.video_path: str | None = None
        self._duration_sec: float | None = None
        self._worker: FFmpegJob | None = None
        self._preview_path: str | None = None

        self._gif_preview_debounce = QTimer(self)
        self._gif_preview_debounce.setSingleShot(True)
        self._gif_preview_debounce.setInterval(500)
        self._gif_preview_debounce.timeout.connect(self._preview_gif_debounced)

        self._build_ui()
        self._check_tools()
        self.player.positionChanged.connect(self._on_player_position_changed)
        self.player.durationChanged.connect(self._on_player_duration_changed)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)

        # Left: video
        left = QVBoxLayout()
        self.video_widget = DropVideoWidget()
        self.video_widget.fileDropped.connect(self._load_video)
        self.video_widget.setMinimumHeight(320)
        self.player = QMediaPlayer()
        self.audio = QAudioOutput()
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video_widget)

        self.label_drop = DropHintLabel('拖放视频到此处，或点击「选择视频」')
        self.label_drop.fileDropped.connect(self._load_video)
        self.label_drop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label_drop.setStyleSheet(
            "QLabel { color: #666; padding: 16px; border: 2px dashed #aaa; border-radius: 8px; }"
        )
        self.label_drop.setWordWrap(True)

        stack_video = QFrame()
        sv = QVBoxLayout(stack_video)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.addWidget(self.video_widget)
        sv.addWidget(self.label_drop)
        self.video_widget.hide()
        left.addWidget(stack_video, stretch=1)

        self.label_file = QLabel("未选择文件")
        self.label_file.setWordWrap(True)
        self.label_time = QLabel("")
        left.addWidget(self.label_file)
        left.addWidget(self.label_time)

        time_row = QHBoxLayout()
        self.label_playback_clock = QLabel("播放：— / —")
        self.label_playback_clock.setStyleSheet("QLabel { font-family: ui-monospace, monospace; }")
        time_row.addWidget(self.label_playback_clock)
        time_row.addStretch()
        left.addLayout(time_row)

        self.timeline = RangeTimelineWidget()
        self.timeline.setEnabled(False)
        self.timeline.selectionChanged.connect(self._on_timeline_selection_changed)
        self.timeline.playheadSeek.connect(self._on_timeline_seek)
        left.addWidget(self.timeline)

        self.label_range_timeline = QLabel("选区：起点 —  终点 —  （时长 —）｜蓝区为导出范围，圆点为起止，红线为当前播放位置")
        self.label_range_timeline.setWordWrap(True)
        self.label_range_timeline.setStyleSheet("QLabel { color: #444; font-size: 11px; }")
        left.addWidget(self.label_range_timeline)

        play_row = QHBoxLayout()
        self.btn_play = QPushButton("播放 / 暂停")
        self.btn_play.clicked.connect(self._toggle_play)
        play_row.addWidget(self.btn_play)
        play_row.addStretch()
        left.addLayout(play_row)

        root.addLayout(left, stretch=3)

        # Right: tabs + settings
        right = QVBoxLayout()
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_single_tab(), "单个转换")
        self.tabs.addTab(self._build_batch_tab(), "批量转换")
        right.addWidget(self.tabs)
        root.addLayout(right, stretch=2)

        self.setAcceptDrops(True)

    def _build_single_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        enc = QGroupBox("导出设置")
        el = QVBoxLayout(enc)

        self.label_range_summary = QLabel("选区：在左侧时间轴拖动蓝区两端设置起点与终点。")
        self.label_range_summary.setWordWrap(True)
        el.addWidget(self.label_range_summary)

        self.chk_gif_preview_on_drag = QCheckBox("调整起止后自动更新 GIF 预览（约 0.5 秒防抖）")
        self.chk_gif_preview_on_drag.setToolTip("关闭时仅跳转视频画面预览，不重新编码 GIF。")
        el.addWidget(self.chk_gif_preview_on_drag)

        self.fps_slider = QSlider(Qt.Orientation.Horizontal)
        self.fps_slider.setRange(5, 30)
        self.fps_slider.setValue(12)
        self.label_fps = QLabel()
        self.fps_slider.valueChanged.connect(lambda _: self._refresh_labels())

        self.width_input = QLineEdit("480")
        self.width_input.setMaximumWidth(120)

        self.chk_palette = QCheckBox("更小体积、更好颜色（palette，稍慢）")
        self.chk_palette.setChecked(True)

        el.addWidget(self.label_fps)
        el.addWidget(self.fps_slider)
        row_w = QHBoxLayout()
        row_w.addWidget(QLabel("最大宽度（像素）："))
        row_w.addWidget(self.width_input)
        row_w.addStretch()
        el.addLayout(row_w)
        el.addWidget(self.chk_palette)

        layout.addWidget(enc)

        row_btn = QHBoxLayout()
        self.btn_load = QPushButton("选择视频…")
        self.btn_load.clicked.connect(self._pick_video)
        self.btn_preview = QPushButton("预览 GIF（临时文件）")
        self.btn_preview.clicked.connect(self._preview_gif)
        self.btn_preview.setToolTip(
            "与「导出 GIF」使用相同的选区、时长与编码参数；下方区域仅为缩小展示。"
        )
        self.btn_export = QPushButton("导出 GIF…")
        self.btn_export.clicked.connect(self._export_gif)
        row_btn.addWidget(self.btn_load)
        row_btn.addWidget(self.btn_preview)
        row_btn.addWidget(self.btn_export)
        layout.addLayout(row_btn)

        self.preview_movie_label = QLabel("GIF 预览将显示在这里")
        self.preview_movie_label.setMinimumHeight(160)
        self.preview_movie_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_movie_label.setStyleSheet("QLabel { background: #f5f5f5; border: 1px solid #ddd; }")
        self.preview_movie_label.setScaledContents(True)
        layout.addWidget(self.preview_movie_label)

        layout.addStretch()
        self._refresh_labels()
        return w

    def _build_batch_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(
            QLabel(
                "使用右侧 FPS 与 palette 设置；选区按当前视频时间轴上的起点/终点比例，应用到每个文件的时长。"
            )
        )

        self.batch_list = QListWidget()
        layout.addWidget(self.batch_list)

        row = QHBoxLayout()
        self.btn_batch_add = QPushButton("添加视频…")
        self.btn_batch_add.clicked.connect(self._batch_add)
        self.btn_batch_clear = QPushButton("清空列表")
        self.btn_batch_clear.clicked.connect(self.batch_list.clear)
        row.addWidget(self.btn_batch_add)
        row.addWidget(self.btn_batch_clear)
        layout.addLayout(row)

        out_row = QHBoxLayout()
        self.batch_out_dir = QLineEdit()
        self.batch_out_dir.setPlaceholderText("输出目录（留空则写在每个视频同目录）")
        self.btn_batch_out = QPushButton("选择目录…")
        self.btn_batch_out.clicked.connect(self._pick_batch_out)
        out_row.addWidget(self.batch_out_dir)
        out_row.addWidget(self.btn_batch_out)
        layout.addLayout(out_row)

        self.btn_batch_run = QPushButton("开始批量转换")
        self.btn_batch_run.clicked.connect(self._batch_convert)
        layout.addWidget(self.btn_batch_run)
        return w

    def _check_tools(self) -> None:
        if not which("ffmpeg") or not which("ffprobe"):
            QMessageBox.warning(
                self,
                "缺少 FFmpeg",
                "未检测到 ffmpeg / ffprobe。\n\n"
                "macOS 可执行：brew install ffmpeg\n"
                "安装后重启本程序。",
            )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and Path(path).suffix.lower() in VIDEO_EXTENSIONS:
                self._load_video(path)
                break
        event.acceptProposedAction()

    def _on_timeline_selection_changed(self, _start_sec: float, _end_sec: float) -> None:
        self._update_range_labels()
        if self.chk_gif_preview_on_drag.isChecked():
            self._gif_preview_debounce.start()

    def _on_timeline_seek(self, sec: float) -> None:
        self.player.setPosition(int(max(0.0, sec) * 1000))

    def _on_player_position_changed(self, pos_ms: int) -> None:
        sec = pos_ms / 1000.0
        self.timeline.set_playhead(sec)
        self._update_clock_label()

    def _on_player_duration_changed(self, dur_ms: int) -> None:
        d_player = dur_ms / 1000.0
        d_probe = self._duration_sec or 0.0
        ref = max(d_player, d_probe, 0.01)
        self.timeline.set_duration(ref)
        self._update_clock_label()
        self._update_range_labels()

    def _update_clock_label(self) -> None:
        pos = self.player.position() / 1000.0
        dur_ms = self.player.duration()
        tot = dur_ms / 1000.0 if dur_ms > 0 else (self._duration_sec or 0.0)
        if tot <= 0:
            self.label_playback_clock.setText("播放：— / —")
        else:
            self.label_playback_clock.setText(
                f"播放：{format_timecode(pos)} / {format_timecode(tot)}"
            )

    def _update_range_labels(self) -> None:
        s0 = self.timeline.start_sec()
        s1 = self.timeline.end_sec()
        dur = max(s1 - s0, 0.0)
        self.label_range_timeline.setText(
            f"选区：起点 {format_timecode(s0)}  终点 {format_timecode(s1)}  （时长 {dur:.2f} 秒）"
            "｜蓝区为导出范围，紫/红描边为起止手柄，竖线为播放头"
        )
        self.label_range_summary.setText(
            f"当前选区 {format_timecode(s0)} → {format_timecode(s1)}（{dur:.2f} s）"
        )

    def _preview_gif_debounced(self) -> None:
        if not self.video_path or self._worker is not None:
            return
        self._preview_gif()

    def _refresh_labels(self) -> None:
        fps = self.fps_slider.value()
        self.label_fps.setText(f"帧率：{fps} FPS")

    def _toggle_play(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _show_video_area(self) -> None:
        self.label_drop.hide()
        self.video_widget.show()

    def _load_video(self, path: str) -> None:
        self._gif_preview_debounce.stop()
        self.video_path = path
        self.label_file.setText(path)
        self._show_video_area()
        self.player.setSource(QUrl.fromLocalFile(path))
        self._duration_sec = probe_duration_seconds(path)
        if self._duration_sec:
            self.label_time.setText(f"媒体时长约 {self._duration_sec:.2f} 秒（与播放器时长取较大值作为时间轴）")
        else:
            self.label_time.setText("无法读取时长（ffprobe 不可用？将尝试使用播放器时长）")

        ref = max(self._duration_sec or 0.0, self.player.duration() / 1000.0 if self.player.duration() > 0 else 0.0)
        if ref < 0.01:
            ref = 1.0
        self.timeline.setEnabled(True)
        self.timeline.set_duration(ref)
        end_init = min(5.0, ref)
        self.timeline.set_range(0.0, end_init)
        self._update_range_labels()
        self._refresh_labels()
        self._update_clock_label()

    def _pick_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择视频", "", VIDEO_FILTER)
        if path:
            self._load_video(path)

    def _encoding_params(self) -> tuple[float, float, int, int, bool]:
        assert self.video_path
        width = parse_positive_int(self.width_input.text(), 480)
        fps = self.fps_slider.value()
        total = max(
            self._duration_sec or 0.0,
            self.timeline.duration_sec(),
            (self.player.duration() / 1000.0) if self.player.duration() > 0 else 0.0,
        )
        start_sec = self.timeline.start_sec()
        end_sec = self.timeline.end_sec()
        if total > 0:
            end_sec = min(end_sec, total)
            start_sec = min(start_sec, max(end_sec - RangeTimelineWidget.MIN_GAP_SEC, 0.0))
        dur = max(end_sec - start_sec, RangeTimelineWidget.MIN_GAP_SEC)
        use_palette = self.chk_palette.isChecked()
        return start_sec, dur, fps, width, use_palette

    def _pick_batch_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if d:
            self.batch_out_dir.setText(d)

    def _batch_add(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "添加视频", "", VIDEO_FILTER)
        for p in paths:
            self.batch_list.addItem(p)

    def _batch_convert(self) -> None:
        n = self.batch_list.count()
        if n == 0:
            QMessageBox.information(self, "批量转换", "请先添加视频文件。")
            return
        out_base = self.batch_out_dir.text().strip()
        if out_base:
            Path(out_base).mkdir(parents=True, exist_ok=True)

        self.btn_batch_run.setEnabled(False)
        progress = QProgressDialog("批量转换中…", "取消", 0, n, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)

        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            QMessageBox.critical(self, "错误", "未找到 ffmpeg")
            self.btn_batch_run.setEnabled(True)
            return

        try:
            for i in range(n):
                if progress.wasCanceled():
                    break
                item = self.batch_list.item(i)
                src = item.text()
                base = Path(src).stem
                if out_base:
                    dst = str(Path(out_base) / f"{base}.gif")
                else:
                    dst = str(Path(src).with_suffix(".gif"))

                progress.setLabelText(f"{i + 1}/{n}\n{src}")
                progress.setValue(i)
                QApplication.processEvents()

                total = probe_duration_seconds(src) or 0.0
                ref = max(self._duration_sec or 0.0, self.timeline.duration_sec(), 0.01)
                rs = self.timeline.start_sec() / ref
                re = self.timeline.end_sec() / ref
                if total > 0:
                    start_sec = max(0.0, min(rs * total, total - RangeTimelineWidget.MIN_GAP_SEC))
                    end_sec = max(
                        start_sec + RangeTimelineWidget.MIN_GAP_SEC,
                        min(re * total, total),
                    )
                    if end_sec <= start_sec:
                        end_sec = min(start_sec + RangeTimelineWidget.MIN_GAP_SEC, total)
                else:
                    start_sec = 0.0
                    end_sec = RangeTimelineWidget.MIN_GAP_SEC
                dur = max(end_sec - start_sec, RangeTimelineWidget.MIN_GAP_SEC)
                fps = self.fps_slider.value()
                width = parse_positive_int(self.width_input.text(), 480)
                pal = self.chk_palette.isChecked()

                scale = f"scale={width}:-1:flags=lanczos"
                fps_part = f"fps={fps}"
                if pal:
                    vf = (
                        f"{fps_part},{scale},split[s0][s1];"
                        "[s0]palettegen=stats_mode=full[p];"
                        "[s1][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle"
                    )
                else:
                    vf = f"{fps_part},{scale}"
                cmd = [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    str(start_sec),
                    "-t",
                    str(dur),
                    "-i",
                    src,
                    "-vf",
                    vf,
                    "-y",
                    dst,
                ]
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
                if r.returncode != 0:
                    err = (r.stderr or r.stdout or "").strip()[:500]
                    QMessageBox.critical(self, "转换失败", f"{src}\n\n{err}")
                    break

                progress.setValue(i + 1)
            else:
                QMessageBox.information(self, "完成", "批量转换已全部完成。")
        finally:
            self.btn_batch_run.setEnabled(True)

    def _preview_gif(self) -> None:
        if not self.video_path:
            QMessageBox.information(self, "预览", "请先选择视频。")
            return
        start_sec, dur, fps, width, use_palette = self._encoding_params()
        preview_dur = min(dur, 6.0)
        fd, tmp_path = tempfile.mkstemp(suffix=".gif")
        os.close(fd)
        self._clear_preview_movie()

        dlg = QProgressDialog("正在生成预览…", None, 0, 0, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.show()
        QApplication.processEvents()

        self._worker = FFmpegJob(
            self.video_path,
            tmp_path,
            start_sec,
            preview_dur,
            fps,
            width,
            use_palette,
        )

        def ok() -> None:
            dlg.close()
            self._preview_path = tmp_path
            movie = QMovie(tmp_path)
            self.preview_movie_label.setMovie(movie)
            movie.start()
            self._worker = None

        def fail(msg: str) -> None:
            dlg.close()
            if os.path.isfile(tmp_path):
                os.unlink(tmp_path)
            QMessageBox.critical(self, "预览失败", msg)
            self._worker = None

        self._worker.finished_ok.connect(ok)
        self._worker.failed.connect(fail)
        self._worker.finished.connect(lambda: self._set_busy(False))
        self._set_busy(True)
        self._worker.start()

    def _clear_preview_movie(self) -> None:
        m = self.preview_movie_label.movie()
        if m:
            m.stop()
        self.preview_movie_label.setMovie(None)
        if self._preview_path and os.path.isfile(self._preview_path):
            try:
                os.unlink(self._preview_path)
            except OSError:
                pass
        self._preview_path = None

    def _export_gif(self) -> None:
        if not self.video_path:
            QMessageBox.information(self, "导出", "请先选择视频。")
            return
        start_sec, dur, fps, width, use_palette = self._encoding_params()
        default_name = Path(self.video_path).stem + ".gif"
        output_path, _ = QFileDialog.getSaveFileName(
            self, "保存 GIF", default_name, "GIF (*.gif);;All files (*)"
        )
        if not output_path:
            return

        progress = QProgressDialog("正在导出 GIF…", None, 0, 0, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.show()
        QApplication.processEvents()

        self._worker = FFmpegJob(
            self.video_path,
            output_path,
            start_sec,
            dur,
            fps,
            width,
            use_palette,
        )

        def ok() -> None:
            progress.close()
            QMessageBox.information(self, "完成", f"已保存：\n{output_path}")
            self._worker = None

        def fail(msg: str) -> None:
            progress.close()
            QMessageBox.critical(self, "导出失败", msg)
            self._worker = None

        self._worker.finished_ok.connect(ok)
        self._worker.failed.connect(fail)
        self._worker.finished.connect(lambda: self._set_busy(False))
        self._set_busy(True)
        self._worker.start()

    def _set_busy(self, busy: bool) -> None:
        for b in (
            self.btn_load,
            self.btn_preview,
            self.btn_export,
            self.btn_batch_add,
            self.btn_batch_run,
        ):
            b.setEnabled(not busy)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._clear_preview_movie()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Video2GIF")
    w = Video2GIFWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()