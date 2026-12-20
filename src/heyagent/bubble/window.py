"""The floating bubble window (Qt). Run it with `heyagent bubble`."""

from __future__ import annotations

import json
import math
import signal
import sys
import threading
import time
from typing import Any

from PySide6.QtCore import QByteArray, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal, QObject
from PySide6.QtGui import (QAction, QColor, QConicalGradient, QFont, QFontMetrics, QGuiApplication, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from heyagent import paths
from heyagent.bubble import hotkey as hk
from heyagent.bubble.icons import svg
from heyagent.bubble.model import STATE_LABEL, BubbleModel
from heyagent.control import ControlClient

FPS = 60  # while something moves quickly
IDLE_FPS = 20  # sleeping / muted / offline: only a slow breath, so spare the CPU for speech
GLOW = 34  # transparent margin around the cloud, for its glow and rings
PILL_MAX = 460
STRIP_H = 34


def qcolor(hex_: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def mix(a: str, b: str, t: float) -> str:
    ca, cb = QColor(a), QColor(b)
    r = ca.red() + (cb.red() - ca.red()) * t
    g = ca.green() + (cb.green() - ca.green()) * t
    bl = ca.blue() + (cb.blue() - ca.blue()) * t
    return QColor(int(r), int(g), int(bl)).name()


# The cloud, in a 64 x 48 design grid: three puffs on a flat base (same shape as the design mockup).
_PUFFS = ((17.0, 29.5, 12.5), (35.0, 21.5, 14.5), (48.0, 31.0, 11.0))
_BASE = (17.0, 29.0, 31.0, 13.0)  # x, y, w, h
_CLOUD_CENTER = (32.5, 25.0)
_CLOUD_W = 56.0


_PATHS: dict[float, QPainterPath] = {}


def cloud_path(center: QPointF, r: float) -> QPainterPath:
    """A cloud about 2.6 r wide and 1.6 r tall, centered on `center`.

    Uniting the puffs is the slow part of a frame, so each size is built once and moved into place.
    """
    key = round(r * 4) / 4
    path = _PATHS.get(key)
    if path is None:
        if len(_PATHS) > 600:
            _PATHS.clear()
        path = _PATHS[key] = _build_cloud(key)
    return path.translated(center.x(), center.y())


def _build_cloud(r: float) -> QPainterPath:
    k = (2.6 * r) / _CLOUD_W
    ox, oy = -_CLOUD_CENTER[0] * k, -_CLOUD_CENTER[1] * k
    bx, by, bw, bh = _BASE
    path = QPainterPath()
    path.addRoundedRect(QRectF(ox + bx * k, oy + by * k, bw * k, bh * k), 2 * k, 2 * k)
    for x, y, pr in _PUFFS:  # union one puff at a time: overlaps in one path would leave holes
        puff = QPainterPath()
        puff.addEllipse(QPointF(ox + x * k, oy + y * k), pr * k, pr * k)
        path = path.united(puff)
    return path.simplified()


def approach(cur: float, target: float, rate: float, dt: float) -> float:
    """Frame-rate independent ease toward target."""
    return target + (cur - target) * math.exp(-rate * dt)


class _Bridge(QObject):
    event = Signal(dict)
    connected = Signal(dict)
    disconnected = Signal()


class DaemonLink:
    """Keeps a connection to the daemon, reconnecting when it goes away."""

    def __init__(self, bridge: _Bridge) -> None:
        self.bridge = bridge
        self.client: ControlClient | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="bubble-link").start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                client = ControlClient(timeout=1.5)
            except Exception:
                self._stop.wait(2.0)
                continue
            with self._lock:
                self.client = client
            self.bridge.connected.emit(client.hello)
            try:
                for ev in client.events():
                    self.bridge.event.emit(ev)
            except OSError:
                pass
            with self._lock:
                self.client = None
            self.bridge.disconnected.emit()
            self._stop.wait(1.0)

    def send(self, cmds: list[dict[str, Any]]) -> None:
        with self._lock:
            client = self.client
        if client is None:
            return
        try:
            for c in cmds:
                client.send(c)
        except OSError:
            pass

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            if self.client:
                self.client.close()


def _position_file():  # noqa: ANN202
    return paths.data_dir() / "bubble.json"


class Bubble(QWidget):
    def __init__(self, cfg: dict[str, Any]) -> None:
        super().__init__(None)
        self.cfg = cfg.get("bubble", {})
        self.S = int(self.cfg.get("size", 60))
        self.model = BubbleModel()
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                 | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("HeyAgent")
        self.setMouseTracking(True)

        self._t0 = time.monotonic()
        self._last = self._t0
        self._expand = 0.0  # 0 = cloud, 1 = pill
        self._width = float(self.S)  # current pill width
        self._level = 0.0
        self._strip = 0.0
        self._color = QColor("#7c8aa5")
        self._icons: dict[tuple[str, str], QSvgRenderer] = {}
        self._buttons: dict[str, QRectF] = {}
        self._press: QPoint | None = None
        self._dragging = False
        self._anchor = self._load_anchor()

        self.title_font = QFont()
        self.title_font.setPixelSize(11)
        self.title_font.setBold(True)
        self.title_font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
        self.text_font = QFont()
        self.text_font.setPixelSize(14)
        self.chip_font = QFont()
        self.chip_font.setPixelSize(12)
        self.chip_font.setBold(True)

        self.bridge = _Bridge()
        self.bridge.event.connect(self._on_event)
        self.bridge.connected.connect(self._on_connected)
        self.bridge.disconnected.connect(self._on_disconnected)
        self.link = DaemonLink(self.bridge)

        self.keys = hk.GlobalHotkeys({
            self.cfg.get("next_agent_key", "ctrl+alt+h"): lambda: self.bridge.event.emit({"type": "_cycle", "step": 1}),
            self.cfg.get("prev_agent_key", "ctrl+alt+shift+h"): lambda: self.bridge.event.emit({"type": "_cycle", "step": -1}),
        }, log=lambda m: print(m, file=sys.stderr))
        self.keys.start()

        self._relayout()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.timer.start(int(1000 / FPS))

    # ------------------------------------------------------------------ daemon events
    def _on_connected(self, hello: dict) -> None:
        self.model.connect(hello)

    def _on_disconnected(self) -> None:
        self.model.disconnect()

    def _on_event(self, ev: dict) -> None:
        if ev.get("type") == "_cycle":
            self.link.send(self.model.cycle(int(ev.get("step", 1))))
            return
        self.model.apply(ev)

    # ------------------------------------------------------------------ geometry
    def _load_anchor(self) -> QPoint:
        try:
            data = json.loads(_position_file().read_text(encoding="utf-8"))
            p = QPoint(int(data["x"]), int(data["y"]))
            if any(s.availableGeometry().contains(p) for s in QGuiApplication.screens()):
                return p
        except (OSError, ValueError, KeyError, TypeError):
            pass
        geo = QGuiApplication.primaryScreen().availableGeometry()
        if self.cfg.get("position") == "top-right":
            return QPoint(geo.right() - 160, geo.top() + 10)
        return QPoint(geo.center().x(), geo.top() + 10)

    def _save_anchor(self) -> None:
        try:
            _position_file().write_text(json.dumps({"x": self._anchor.x(), "y": self._anchor.y()}), encoding="utf-8")
        except OSError:
            pass

    def _content_size(self) -> tuple[int, int]:
        strip_w = 0
        if self._strip > 0.01:
            strip_w = len(self.model.agents) * 30 + 24 + QFontMetrics(self.text_font).horizontalAdvance(self.model.label()) + 24
        w = int(max(self._width, strip_w, self.S * 1.34)) + GLOW * 2
        h = self.S + GLOW * 2 + (STRIP_H + 8 if self._strip > 0.01 else 0)
        return w, h

    def _relayout(self) -> None:
        w, h = self._content_size()
        rect = QRect(self._anchor.x() - w // 2, self._anchor.y() - GLOW + 6, w, h)
        if rect != self.geometry():
            self.setGeometry(rect)

    # ------------------------------------------------------------------ animation
    def _target_width(self) -> float:
        if not self.model.expanded:
            return float(self.S)
        title, text = self.model.pill_text()
        fm_t, fm = QFontMetrics(self.title_font), QFontMetrics(self.text_font)
        text_w = max(fm_t.horizontalAdvance(title), fm.horizontalAdvance(text))
        extra = 130 if self.model.effective_state == "approval" else 56  # buttons, or the voice bars
        return float(min(PILL_MAX, self.S + 14 + text_w + extra + 18))

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        m = self.model
        self._expand = approach(self._expand, 1.0 if m.expanded else 0.0, 10, dt)
        self._width = approach(self._width, self._target_width(), 12, dt)
        self._level = approach(self._level, min(1.0, m.level / 0.06), 14, dt)
        self._strip = approach(self._strip, 1.0 if m.strip_visible(now) else 0.0, 12, dt)
        target = QColor(m.display_color)
        c = self._color
        k = 1 - math.exp(-10 * dt)
        self._color = QColor(int(c.red() + (target.red() - c.red()) * k), int(c.green() + (target.green() - c.green()) * k),
                             int(c.blue() + (target.blue() - c.blue()) * k))
        if not self._dragging:
            self._relayout()
        self.update()
        calm = (m.effective_state in ("idle", "muted", "offline") and abs(self._expand) < 0.01
                and self._strip < 0.01)
        interval = int(1000 / (IDLE_FPS if calm else FPS))
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)

    # ------------------------------------------------------------------ painting
    def _icon(self, name: str, ink: str) -> QSvgRenderer:
        key = (name, ink)
        if key not in self._icons:
            self._icons[key] = QSvgRenderer(QByteArray(svg(name, ink)))
        return self._icons[key]

    def _orb(self, p: QPainter, center: QPointF, r: float, color: QColor, alpha: float, icon: str) -> None:
        base = color.name()
        light, dark = mix(base, "#ffffff", 0.38), mix(base, "#000000", 0.32)
        g = QRadialGradient(QPointF(center.x() - r * 0.45, center.y() - r * 0.6), r * 2.0)
        g.setColorAt(0.0, qcolor(light, alpha))
        g.setColorAt(0.5, qcolor(base, alpha))
        g.setColorAt(1.0, qcolor(dark, alpha))
        p.setPen(QPen(QColor(255, 255, 255, int(70 * alpha)), 1.0))
        p.setBrush(g)
        p.drawPath(cloud_path(center, r))
        s = r * 0.8
        cy = center.y() + r * 0.22  # the icon sits on the cloud's body, under the big puff
        self._icon(icon, "#ffffff").render(p, QRectF(center.x() - s / 2, cy - s / 2, s, s))

    def paintEvent(self, _event) -> None:  # noqa: ANN001
        p = QPainter(self)
        try:
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        m = self.model
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        t = time.monotonic() - self._t0
        state = m.effective_state
        color = self._color
        S, e = self.S, self._expand
        cx = self.width() / 2
        top = GLOW
        r = S / 2

        # The pill grows out of the cloud, centered on where the cloud sits.
        pill_w = self._width
        pill = QRectF(cx - pill_w / 2, top, pill_w, S)
        idle = state in ("idle", "muted", "offline")
        breathe = 1 + (0.035 * math.sin(t * 2.0) if state == "idle" else 0)
        orb_r = (r * breathe) * (1 - e) + (r - 8) * e
        orb_c = QPointF(cx * (1 - e) + (pill.left() + r + 3) * e, top + r)

        # Glow
        room = r + GLOW - 8  # the glow and rings must stay inside the window
        glow_r = min(room - 6, orb_r + (8 if idle else 16 + 12 * self._level * (state == "hearing")))
        if e < 0.98:
            gg = QRadialGradient(orb_c, glow_r + 6)
            gg.setColorAt(0.55, qcolor(color.name(), (0.16 if idle else 0.42) * (1 - e)))
            gg.setColorAt(1.0, qcolor(color.name(), 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(gg)
            p.drawEllipse(orb_c, (glow_r + 6) * 1.3, glow_r + 6)

        # Pill background
        if e > 0.02:
            path = QPainterPath()
            path.addRoundedRect(pill, S / 2, S / 2)
            p.setPen(QPen(qcolor(color.name(), 0.55 * e), 1.2))
            p.setBrush(QColor(12, 15, 22, int(236 * e)))
            p.drawPath(path)

        # Listening / hearing: cloud outlines pulse out
        if state in ("listening", "hearing") and e < 0.5:
            for k in range(2):
                ph = ((t / 1.6) + k * 0.5) % 1.0
                rr = min(room, orb_r * (1 + 0.6 * ph + (0.2 * self._level if state == "hearing" else 0)))
                p.setPen(QPen(qcolor(color.name(), 0.7 * (1 - ph) * (1 - e)), 2.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(cloud_path(orb_c, rr))

        # Thinking: a light sweeps around the edge
        if state == "thinking" and e < 0.5:
            cg = QConicalGradient(orb_c, -(t * 260) % 360)
            cg.setColorAt(0.0, QColor(255, 255, 255, 230))
            cg.setColorAt(0.12, qcolor(color.name(), 0.9))
            cg.setColorAt(0.45, qcolor(color.name(), 0.0))
            cg.setColorAt(1.0, qcolor(color.name(), 0.0))
            p.setPen(QPen(cg, 3.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(cloud_path(orb_c, orb_r + 3))

        self._orb(p, orb_c, orb_r, color, 0.62 if idle else 1.0, m.icon())
        if state == "muted":
            pen = QPen(QColor(239, 68, 68, 230), 2.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            d = orb_r * 0.72
            p.drawLine(QPointF(orb_c.x() - d, orb_c.y() + d), QPointF(orb_c.x() + d, orb_c.y() - d))

        # Pill content
        self._buttons = {}
        if e > 0.35:
            a = min(1.0, (e - 0.35) / 0.5)
            title, text = m.pill_text()
            x0 = pill.left() + S + 6
            right = pill.right() - 18
            if state == "approval":
                right -= 118
                self._draw_buttons(p, QPointF(right + 10, top + S / 2), a)
            elif state == "speaking":
                right -= 44
                self._draw_bars(p, QPointF(right + 8, top + S / 2), color, t, a)
            width = max(10, int(right - x0))
            p.setFont(self.title_font)
            p.setPen(qcolor(color.name(), a))
            p.drawText(QPointF(x0, top + S / 2 - 5), QFontMetrics(self.title_font).elidedText(title, Qt.TextElideMode.ElideRight, width))
            p.setFont(self.text_font)
            p.setPen(qcolor("#f3f4f6", a))
            fm = QFontMetrics(self.text_font)
            # Long replies scroll by: show the latest words.
            shown = text if fm.horizontalAdvance(text) <= width else fm.elidedText(text, Qt.TextElideMode.ElideLeft, width)
            p.drawText(QPointF(x0, top + S / 2 + 14), shown)

        # Agent strip after switching
        if self._strip > 0.01:
            self._draw_strip(p, top + S + 8, self._strip)

        if state == "offline":
            tip = STATE_LABEL["offline"] + ". Start it with `heyagent start`."
        else:
            tip = (f"{m.label()} · {STATE_LABEL.get(state, state)}\n"
                   f"{hk.pretty(self.cfg.get('next_agent_key', 'ctrl+alt+h'))}: next agent")
        if tip != self.toolTip():
            self.setToolTip(tip)

    def _draw_bars(self, p: QPainter, at: QPointF, color: QColor, t: float, a: float) -> None:
        heights = [10, 20, 14, 26, 12, 22, 16]
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor(color.name(), a))
        for i, h in enumerate(heights):
            k = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 7 + i * 0.9))
            hh = max(4.0, h * k)
            p.drawRoundedRect(QRectF(at.x() + i * 6, at.y() - hh / 2, 4, hh), 2, 2)

    def _draw_buttons(self, p: QPainter, at: QPointF, a: float) -> None:
        p.setFont(self.chip_font)
        x = at.x()
        for key, label, fg in (("allow", "Allow", "#86efac"), ("deny", "Deny", "#fca5a5")):
            w = QFontMetrics(self.chip_font).horizontalAdvance(label) + 22
            rect = QRectF(x, at.y() - 15, w, 30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(31, 37, 51, int(255 * a)))
            p.drawRoundedRect(rect, 9, 9)
            p.setPen(qcolor(fg, a))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            self._buttons[key] = rect
            x += w + 8

    def _draw_strip(self, p: QPainter, y: float, a: float) -> None:
        m = self.model
        label = m.label()
        fm = QFontMetrics(self.text_font)
        w = len(m.agents) * 30 + 18 + fm.horizontalAdvance(label) + 8
        rect = QRectF(self.width() / 2 - w / 2, y, w, STRIP_H)
        p.setPen(QPen(QColor(38, 45, 61, int(255 * a)), 1))
        p.setBrush(QColor(12, 15, 22, int(236 * a)))
        p.drawRoundedRect(rect, STRIP_H / 2, STRIP_H / 2)
        x = rect.left() + 6
        for a_info in m.agents:
            name = a_info["name"]
            col = m.color(name)
            cur = name == m.focus
            c = QPointF(x + 12, y + STRIP_H / 2)
            if cur:
                p.setPen(QPen(qcolor(col, a), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, 13.5, 13.5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor(col if cur else "#1f2533", a))
            p.drawEllipse(c, 10.5, 10.5)
            p.setOpacity(a)
            self._icon(m.icon(name), "#ffffff" if cur else col).render(p, QRectF(c.x() - 7, c.y() - 7, 14, 14))
            p.setOpacity(1.0)
            x += 30
        p.setFont(self.text_font)
        p.setPen(qcolor(m.color(), a))
        p.drawText(QPointF(x + 6, y + STRIP_H / 2 + 5), label)

    # ------------------------------------------------------------------ input
    def mousePressEvent(self, ev) -> None:  # noqa: ANN001
        if ev.button() == Qt.MouseButton.LeftButton:
            self._press = ev.globalPosition().toPoint()
            self._press_anchor = QPoint(self._anchor)
            self._dragging = False

    def mouseMoveEvent(self, ev) -> None:  # noqa: ANN001
        if self._press is None:
            return
        delta = ev.globalPosition().toPoint() - self._press
        if not self._dragging and delta.manhattanLength() > 5:
            self._dragging = True
        if self._dragging:
            self._anchor = self._press_anchor + delta
            w, h = self._content_size()
            self.move(self._anchor.x() - w // 2, self._anchor.y() - GLOW + 6)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: ANN001
        if ev.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        self._press = None
        if self._dragging:
            self._dragging = False
            self._save_anchor()
            return
        pos = ev.position()
        for key, rect in self._buttons.items():
            if rect.contains(pos) and self.model.approval:
                self.link.send([{"cmd": "approval_decide", "id": self.model.approval.get("id"), "decision": key}])
                return
        self.link.send(self.model.click())

    def wheelEvent(self, ev) -> None:  # noqa: ANN001
        dy = ev.angleDelta().y()
        if dy:
            self.link.send(self.model.cycle(-1 if dy > 0 else 1))

    def contextMenuEvent(self, ev) -> None:  # noqa: ANN001
        m = self.model
        menu = QMenu(self)
        for a in m.agents:
            act = QAction(a.get("label") or a["name"], menu, checkable=True)
            act.setChecked(a["name"] == m.focus)
            act.triggered.connect(lambda _=False, n=a["name"]: self._pick(n))
            menu.addAction(act)
        if m.agents:
            menu.addSeparator()
        if m.connected:
            menu.addAction("Unmute" if m.muted else "Mute", lambda: self.link.send([{"cmd": "mute", "value": not m.muted}]))
            if m.active:
                menu.addAction("End call", lambda: self.link.send([{"cmd": "hangup"}]))
            menu.addSeparator()
        menu.addAction("Close bubble", QApplication.quit)
        menu.exec(ev.globalPos())

    def _pick(self, name: str) -> None:
        names = [a["name"] for a in self.model.agents]
        if name in names and self.model.focus in names:
            step = names.index(name) - names.index(self.model.focus)
            if step:
                self.link.send(self.model.cycle(step))

    def closeEvent(self, ev) -> None:  # noqa: ANN001
        self.keys.stop()
        self.link.close()
        super().closeEvent(ev)


def run_bubble(cfg: dict[str, Any]) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("HeyAgent")
    app.setQuitOnLastWindowClosed(True)
    bubble = Bubble(cfg)
    bubble.show()
    # Ctrl+C in the terminal: quit cleanly. Python's default handler would raise KeyboardInterrupt
    # inside whatever Qt callback runs next (the animation timer), which printed an error.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    code = app.exec()
    bubble.keys.stop()
    bubble.link.close()
    return code
