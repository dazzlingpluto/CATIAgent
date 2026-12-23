"""Single-column home and conversation surface."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen, QPolygonF, QTextOption
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget, QTextEdit,
)

from desktop.theme import button, palette

ALIGN = Qt.AlignmentFlag
QUICK_PROMPTS = [
    ("cube", "创建零件", "创建一个直径 50 mm、高 20 mm 的圆柱"),
    ("settings", "查看参数", "查看当前零件的参数"),
    ("measure", "测量模型", "测量当前零件的体积、质量和重心"),
    ("export", "导出 STEP", "将当前模型导出为 STEP"),
]


def row(spacing=8):
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def label(text, name="Hint"):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    return item


def restyle(widget, key, value):
    widget.setProperty(key, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class PartSketch(QWidget):
    """Axonometric through-hole with construction lines. Draw at device resolution."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(154, 92)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = QColor(palette()["accent"])

        def shade(alpha):
            c = QColor(ink)
            c.setAlpha(alpha)
            return c

        p.setPen(QPen(shade(100), 1, Qt.PenStyle.DashLine))
        for x1, y1, x2, y2 in ((6, 69, 141, 3), (13, 3, 147, 69), (77, 1, 77, 91)):
            p.drawLine(x1, y1, x2, y2)
        top = [QPointF(x, y) for x, y in [(27, 35), (77, 10), (127, 35), (77, 60)]]
        offset = QPointF(0, 17)
        p.setPen(QPen(shade(210), 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        for a, b, alpha in [(0, 3, 26), (3, 2, 56)]:
            p.setBrush(shade(alpha))
            p.drawPolygon(QPolygonF([top[a], top[b], top[b]+offset, top[a]+offset]))
        face = QPainterPath()
        face.addPolygon(QPolygonF(top))
        face.closeSubpath()
        face.addEllipse(QRectF(57, 25, 40, 20))
        p.setBrush(shade(15))
        p.drawPath(face)
        p.setPen(QPen(shade(150), 1))
        p.drawArc(QRectF(59, 38, 36, 17), 35*16, 110*16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ef923b"))
        p.drawEllipse(top[2], 3.1, 3.1)
        p.end()


class Prompt(QPlainTextEdit):
    submitted = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Prompt")
        self.setPlaceholderText("描述你的设计需求，或询问 CATIA 问题…")
        self.setAccessibleName("对话输入")
        self.setTabChangesFocus(True)
        self.setFixedHeight(54)
        self.document().documentLayout().documentSizeChanged.connect(self._resize)
        self.composing = False

    def _resize(self, *_):
        height = int(self.document().size().height()*self.fontMetrics().lineSpacing())+14
        self.setFixedHeight(max(54, min(height, 136)))

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self.composing
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(event)


class Message(QTextEdit):
    """Size the bubble from its actual wrapped document, including CJK text."""

    def __init__(self, text, user):
        super().__init__()
        self.user = user
        self.setObjectName("User" if user else "Assistant")
        self.setReadOnly(True)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.ensurePolished()
        self.natural = max([self.fontMetrics().horizontalAdvance(v) for v in text.splitlines()] or [1])+44
        self._fit()

    def _fit(self, *_):
        self.setFixedHeight(int(self.document().size().height()) + (28 if self.user else 6))


class Chat(QWidget):
    submitted = Signal(str, str)
    decision = Signal(bool)
    attach_requested = Signal()
    mode_requested = Signal()
    record = Signal(bool)
    stop_speech = Signal()

    def __init__(self):
        super().__init__()
        self.attachment = ""
        self.busy = self.reviewing = False
        self.setMinimumWidth(470)
        self.setMaximumWidth(804)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 8, 28, 25)
        root.setSpacing(12)
        self.intro = QWidget()
        hero = QVBoxLayout(self.intro)
        hero.setContentsMargins(0, 0, 0, 15)
        hero.setSpacing(12)
        hero.addStretch(5)
        hero.addWidget(PartSketch(), 0, ALIGN.AlignHCenter)
        hero.addWidget(label("想在 CATIA 里做什么？", "Headline"), 0, ALIGN.AlignHCenter)
        root.addWidget(self.intro, 6)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.thread = QWidget()
        self.messages = QVBoxLayout(self.thread)
        self.messages.setContentsMargins(4, 12, 12, 12)
        self.messages.setSpacing(18)
        self.messages.addStretch(1)
        self.scroll.setWidget(self.thread)
        self.scroll.hide()
        root.addWidget(self.scroll, 10)
        self.progress = label("")
        self.progress.setWordWrap(True)
        self.progress.hide()
        root.addWidget(self.progress)
        self.review = QFrame()
        self.review.setObjectName("Review")
        box = QVBoxLayout(self.review)
        box.setContentsMargins(18, 14, 18, 14)
        self.destination = label("", "SectionTitle")
        self.destination.setWordWrap(True)
        self.details = QPlainTextEdit(readOnly=True)
        self.show_tools = QPushButton("工具详情")
        self.show_tools.setCheckable(True)
        self.show_tools.toggled.connect(self._toggle_details)
        self.details.setMaximumHeight(164)
        self.details.setMinimumHeight(80)
        actions = row()
        self.approve = QPushButton("确认执行")
        self.approve.setObjectName("PrimaryBtn")
        self.cancel = QPushButton("取消")
        self.revise = QPushButton("修改需求")
        self.approve.clicked.connect(lambda: self._decide(True))
        self.cancel.clicked.connect(lambda: self._decide(False))
        self.revise.clicked.connect(self._revise)
        actions.addWidget(self.revise)
        actions.addWidget(self.show_tools)
        actions.addStretch()
        actions.addWidget(self.cancel)
        actions.addWidget(self.approve)
        box.addWidget(self.destination)
        box.addWidget(self.details)
        box.addLayout(actions)
        self.review.hide()
        root.addWidget(self.review)

        self.composer = QFrame()
        self.composer.setObjectName("Composer")
        shadow = QGraphicsDropShadowEffect(self.composer)
        shadow.setColor(QColor(20, 28, 48, 23))
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 4)
        self.composer.setGraphicsEffect(shadow)
        form = QVBoxLayout(self.composer)
        form.setContentsMargins(15, 13, 13, 12)
        form.setSpacing(9)
        self.file_row = QWidget()
        files = row(4)
        self.file_row.setLayout(files)
        self.file_label = label("", "File")
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        files.addWidget(self.file_label, 1)
        remove = button("close", tip="移除附件", size=16)
        remove.clicked.connect(lambda: self.set_file(""))
        files.addWidget(remove)
        self.file_row.hide()
        form.addWidget(self.file_row)
        self.input = Prompt()
        self.input.installEventFilter(self)
        self.input.submitted.connect(self.submit)
        form.addWidget(self.input)
        tools = row(5)
        self.add = button("plus", tip="选择模型文件  Ctrl+O", size=21)
        self.add.clicked.connect(self.attach_requested)
        self.mode = button("down", "本地模式", kind="Mode", tone="sub", size=14, tip="选择对话模式")
        self.mode.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.mode.clicked.connect(self.mode_requested)
        self.mic = button("mic", tip="语音输入", tone="sub", size=20)
        self.mic.setCheckable(True)
        self.mic.clicked.connect(self.record)
        self.silence = button("stop", tip="停止播报")
        self.silence.clicked.connect(self.stop_speech)
        self.silence.hide()
        self.send = button("up", kind="Send", tip="发送  Enter · 换行  Shift+Enter", tone="inverse", size=21)
        self.send.clicked.connect(self.submit)
        self.input.textChanged.connect(self._can_send)
        tools.addWidget(self.add)
        tools.addWidget(self.mode)
        tools.addStretch()
        tools.addWidget(self.silence)
        tools.addWidget(self.mic)
        tools.addWidget(self.send)
        form.addLayout(tools)
        root.addWidget(self.composer)

        self.suggestions = QWidget()
        choices = row(9)
        self.suggestions.setLayout(choices)
        choices.addStretch()
        for symbol, title, prompt in QUICK_PROMPTS:
            chip = button(symbol, " " + title, tip=prompt, kind="Chip", tone="sub", size=16)
            chip.clicked.connect(lambda _, text=prompt: self.fill(text))
            choices.addWidget(chip)
        choices.addStretch()
        root.addWidget(self.suggestions)
        self.bottom = QWidget()
        root.addWidget(self.bottom, 4)
        self._can_send()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            restyle(self.composer, "focused", event.type() == QEvent.Type.FocusIn)
        return super().eventFilter(obj, event)

    def fill(self, text):
        self.input.setPlainText(text)
        self.input.setFocus()
        self.input.selectAll()

    def _can_send(self):
        self.send.setEnabled(not self.busy and bool(self.input.toPlainText().strip() or self.attachment))

    def set_file(self, path):
        self.attachment = path
        self.file_label.setText(Path(path).name)
        self.file_label.setToolTip(path)
        self.file_row.setVisible(bool(path))
        self.input.setPlaceholderText("直接发送打开文件，或输入要做的操作…" if path else "描述你的设计需求，或询问 CATIA 问题…")
        self._can_send()
        self.input.setFocus()

    def set_progress(self, text=""):
        self.progress.setText(text)
        self.progress.setVisible(bool(text))

    def set_busy(self, busy):
        self.busy = busy
        self.composer.setEnabled(not busy)
        self.composer.setVisible(not self.reviewing)
        self._can_send()
        if not busy:
            self.set_progress()
            self.input.setFocus()

    def submit(self):
        if not self.send.isEnabled() or self.busy:
            return
        query = self.input.toPlainText().strip() or "打开选中的文档"
        self.previous = (query, self.attachment)
        self.input.clear()
        self.set_file("")
        self.submitted.emit(*self.previous)

    def ask(self, steps, target):
        self.set_progress()
        self.reviewing = True
        self.composer.hide()
        self.destination.setText(f"确认 {len(steps)} 步操作  ·  {Path(target).name}")
        self.destination.setToolTip(target)
        detail, summary = [], []
        keys = {"plane": "基准面", "radius": "半径", "height": "高度", "width": "宽度",
                "depth": "深度", "value": "值", "name": "名称", "file_path": "文件", "view": "方向"}
        for i, s in enumerate(steps, 1):
            params = s["arguments"]
            args = json.dumps(params, ensure_ascii=False) if params else ""
            detail.append(f"{i}. {s['label']}    {s['tool']}  {args}")
            values = []
            for key, value in params.items():
                if key == "file_path" and s["tool"] in {"catia_save_document", "catia_export", "catia_screenshot"}:
                    value = Path(value).name
                unit = " mm" if key in ("radius", "height", "width", "depth", "diameter", "thickness") else ""
                values.append(f"{keys.get(key, key)} {value}{unit}")
            summary.append(f"{i}.  {s['label']}    {'  ·  '.join(values)}")
        self.technical = "\n".join(detail)
        self.readable = "\n".join(summary)
        self.show_tools.setChecked(False)
        self._toggle_details(False)
        self.review.show()
        self.cancel.setFocus()
        self.scroll_end()

    def _toggle_details(self, technical):
        self.details.setPlainText(self.technical if technical else self.readable)
        self.show_tools.setText("简明步骤" if technical else "工具详情")

    def _revise(self):
        query, attachment = self.previous
        self.fill(query)
        self.set_file(attachment)
        self._decide(False)

    def _decide(self, approved):
        if not self.reviewing:
            return
        self.reviewing = False
        self.review.hide()
        self.composer.show()
        self.set_progress("正在执行…" if approved else "")
        self.decision.emit(approved)

    def scroll_end(self):
        bar = self.scroll.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def append(self, item):
        self.intro.hide()
        self.bottom.hide()
        self.suggestions.hide()
        self.scroll.show()
        user = item["role"] == "user"
        text = item["content"]
        if item.get("attachment"):
            text = f"{Path(item['attachment']).name}\n{text}"
        if not user:
            author = label("CATIAgent", "Muted")
            author.setFixedHeight(21)
            self.messages.insertWidget(self.messages.count()-1, author)
        if len(text) > 1400:
            message = QPlainTextEdit(readOnly=True)
            message.setPlainText(text)
            message.setFixedHeight(224)
        else:
            message = Message(text, user)
        if user:
            message.setFixedWidth(min(getattr(message, "natural", 600), int(self.width()*.75)))
            self.messages.insertWidget(self.messages.count()-1, message, 0, ALIGN.AlignRight)
        else:
            self.messages.insertWidget(self.messages.count()-1, message)
        for filename in item.get("files", []):
            path = Path(filename)
            link = button("folder", "  "+path.name, kind="Nav", tone="accent", tip=str(path))
            link.clicked.connect(lambda _, p=path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent))))
            self.messages.insertWidget(self.messages.count()-1, link)
        self.scroll_end()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for message in self.thread.findChildren(Message):
            if message.user:
                message.setFixedWidth(min(message.natural, int(self.width()*.75)))

    def reset(self, messages):
        while self.messages.count() > 1:
            self.messages.takeAt(0).widget().deleteLater()
        self.input.clear()
        self.set_file("")
        self.scroll.hide()
        self.intro.show()
        self.suggestions.show()
        self.bottom.show()
        self.set_progress()
        for message in messages:
            self.append(message)
