"""
Anno 117 Layout Tool - Qt canvas
TkCanvas: a QGraphicsView offering the subset of the tk.Canvas API that
CanvasCore draws with (items addressed by id and tags, window coordinates,
Tk stacking rules), and QtCanvasWidget: the Qt shell around CanvasCore.

Panning ("move('all')") shifts the visible scene rectangle instead of moving
every item, which keeps it cheap with thousands of buildings on screen.
"""
from typing import Optional

from PySide6.QtCore import Qt, QRectF, QPointF, QTimer, QEvent, QPoint
from PySide6.QtGui import (QBrush, QColor, QCursor, QFont, QImage, QKeySequence, QPainter, QPen,
                           QPixmap, QPolygonF, QShortcut)
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QGraphicsEllipseItem,
                               QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsPolygonItem,
                               QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView, QLabel, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from canvas_widget import CanvasCore
from config import BG_MAIN, BG_SECTION, BG_HOVER, BORDER_COLOR, BORDER_GOLD, FG_DIM, FG_GOLD, FG_MAIN
from i18n import tr

# Tk stipple patterns are used as see-through fills; Qt has real alpha.
_STIPPLE_ALPHA = {'gray75': 192, 'gray50': 128, 'gray25': 64, 'gray12': 32}
_CURSORS = {'arrow': Qt.ArrowCursor, 'crosshair': Qt.CrossCursor,
            'fleur': Qt.SizeAllCursor, 'hand2': Qt.PointingHandCursor}


class BoolVar:
    """tk.BooleanVar stand-in: get()/set()/trace_add('write', callback)."""

    def __init__(self, value: bool = False):
        self._value = bool(value)
        self._traces: list = []

    def get(self) -> bool:
        return self._value

    def set(self, value):
        self._value = bool(value)
        for cb in list(self._traces):
            cb('', '', 'write')

    def trace_add(self, mode, callback):
        self._traces.append(callback)
        return str(len(self._traces))


class _Event:
    """Tk-style event record (x, y, x_root, y_root, delta, num, state)."""

    def __init__(self, **kw):
        self.x = self.y = self.x_root = self.y_root = 0
        self.delta = 0
        self.num = 0
        self.state = 0
        self.width = self.height = 0
        self.__dict__.update(kw)


def _flat(args) -> list:
    """Tk coordinate arguments: flat numbers, one list, or (x, y) pairs."""
    if len(args) == 1 and isinstance(args[0], (list, tuple)):
        args = args[0]
    out = []
    for a in args:
        if isinstance(a, (list, tuple)):
            out.extend(a)
        else:
            out.append(a)
    return [float(v) for v in out]


def _qfont(font) -> QFont:
    if isinstance(font, QFont):
        return font
    family, size, *style = font if isinstance(font, (tuple, list)) else ('Marcellus', 10)
    f = QFont(family)
    f.setPointSizeF(abs(size) if size else 10)
    style = ' '.join(style)
    f.setBold('bold' in style)
    f.setItalic('italic' in style)
    return f


class _SmoothEllipse(QGraphicsEllipseItem):
    """Ellipse drawn antialiased (radius rings), the rest of the scene is not."""

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        super().paint(painter, option, widget)
        painter.restore()


class TkCanvas(QGraphicsView):
    """QGraphicsView with the tk.Canvas calls CanvasCore uses."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setItemIndexMethod(QGraphicsScene.BspTreeIndex)
        self.setScene(self._scene)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.NoAnchor)
        self.setOptimizationFlags(QGraphicsView.DontSavePainterState)
        self.setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._items: dict = {}           # id -> QGraphicsItem
        self._item_tags: dict = {}       # id -> tuple of tags
        self._tag_ids: dict = {}         # tag -> set of ids
        self._next_id = 1
        self._z = 0.0
        self._ox = 0.0                   # scene coords of the window's top-left
        self._oy = 0.0
        self._handlers: dict = {}        # tk event name -> callback
        self._pens: dict = {}
        self._brushes: dict = {}
        self._fonts: dict = {}
        self.configure(bg=BG_MAIN)
        self._sync_rect()

    # ── geometry ──────────────────────────────────────────────────────────
    def _sync_rect(self):
        vp = self.viewport()
        self.setSceneRect(QRectF(self._ox, self._oy, max(1, vp.width()), max(1, vp.height())))

    def winfo_width(self) -> int:
        return self.viewport().width()

    def winfo_height(self) -> int:
        return self.viewport().height()

    def winfo_rootx(self) -> int:
        return self.viewport().mapToGlobal(QPoint(0, 0)).x()

    def winfo_rooty(self) -> int:
        return self.viewport().mapToGlobal(QPoint(0, 0)).y()

    # ── configuration ─────────────────────────────────────────────────────
    def configure(self, **kw):
        if 'bg' in kw:
            self.setBackgroundBrush(QBrush(QColor(kw['bg'])))
        if 'cursor' in kw:
            self._cursor = QCursor(_CURSORS.get(kw['cursor'], Qt.ArrowCursor))
            self.viewport().setCursor(self._cursor)

    config = configure

    def bind(self, sequence: str, func, add=None):
        """Bind a Tk event sequence; add='+' keeps the existing handlers."""
        if add and sequence in self._handlers:
            self._handlers[sequence].append(func)
        else:
            self._handlers[sequence] = [func]

    # ── item creation ─────────────────────────────────────────────────────
    def _pen(self, color, width=1.0, dash=None):
        if not color:
            return QPen(Qt.NoPen)
        key = (color, width, dash)
        pen = self._pens.get(key)
        if pen is None:
            pen = QPen(QColor(color))
            pen.setWidthF(float(width) if width else 1.0)
            pen.setJoinStyle(Qt.MiterJoin)
            if dash:
                w = pen.widthF() or 1.0
                pen.setDashPattern([max(0.1, d / w) for d in dash])
            self._pens[key] = pen
        return pen

    def _brush(self, color, stipple=None):
        if not color:
            return QBrush(Qt.NoBrush)
        key = (color, stipple)
        br = self._brushes.get(key)
        if br is None:
            c = QColor(color)
            if stipple:
                c.setAlpha(_STIPPLE_ALPHA.get(stipple, 128))
            br = QBrush(c)
            self._brushes[key] = br
        return br

    def _register(self, item, tags) -> int:
        iid = self._next_id
        self._next_id += 1
        self._z += 1.0
        item.setZValue(self._z)
        self._scene.addItem(item)
        if isinstance(tags, str):
            tags = (tags,) if tags else ()
        tags = tuple(tags or ())
        self._items[iid] = item
        self._item_tags[iid] = tags
        for t in tags:
            self._tag_ids.setdefault(t, set()).add(iid)
        return iid

    def create_polygon(self, *args, fill='black', outline='', width=1, dash=None, stipple=None,
                       tags=(), **_):
        c = _flat(args)
        ox, oy = self._ox, self._oy
        poly = QPolygonF([QPointF(c[i] + ox, c[i + 1] + oy) for i in range(0, len(c) - 1, 2)])
        item = QGraphicsPolygonItem(poly)
        item.setPen(self._pen(outline, width, dash))
        item.setBrush(self._brush(fill, stipple))
        return self._register(item, tags)

    def create_rectangle(self, *args, fill='', outline='black', width=1, dash=None, stipple=None,
                         tags=(), **_):
        x0, y0, x1, y1 = _flat(args)[:4]
        item = QGraphicsRectItem(QRectF(min(x0, x1) + self._ox, min(y0, y1) + self._oy,
                                        abs(x1 - x0), abs(y1 - y0)))
        item.setPen(self._pen(outline, width, dash))
        item.setBrush(self._brush(fill, stipple))
        return self._register(item, tags)

    def create_oval(self, *args, fill='', outline='black', width=1, dash=None, stipple=None,
                    tags=(), **_):
        x0, y0, x1, y1 = _flat(args)[:4]
        item = _SmoothEllipse(QRectF(min(x0, x1) + self._ox, min(y0, y1) + self._oy,
                                     abs(x1 - x0), abs(y1 - y0)))
        item.setPen(self._pen(outline, width, dash))
        item.setBrush(self._brush(fill, stipple))
        return self._register(item, tags)

    def create_line(self, *args, fill='black', width=1, dash=None, tags=(), **_):
        c = _flat(args)
        ox, oy = self._ox, self._oy
        if len(c) == 4:
            item = QGraphicsLineItem(c[0] + ox, c[1] + oy, c[2] + ox, c[3] + oy)
            item.setPen(self._pen(fill, width, dash))
            return self._register(item, tags)
        poly = QPolygonF([QPointF(c[i] + ox, c[i + 1] + oy) for i in range(0, len(c) - 1, 2)])
        from PySide6.QtGui import QPainterPath
        path = QPainterPath()
        path.addPolygon(poly)
        item = self._scene.addPath(path)
        self._scene.removeItem(item)
        item.setPen(self._pen(fill, width, dash))
        return self._register(item, tags)

    def create_image(self, x, y, image=None, anchor='center', tags=(), **_):
        item = QGraphicsPixmapItem(image)
        w, h = image.width(), image.height()
        dx = {'nw': 0, 'w': 0, 'sw': 0, 'n': -w / 2, 'center': -w / 2, 's': -w / 2}.get(anchor, -w)
        dy = {'nw': 0, 'n': 0, 'ne': 0, 'w': -h / 2, 'center': -h / 2, 'e': -h / 2}.get(anchor, -h)
        item.setPos(x + self._ox + dx, y + self._oy + dy)
        return self._register(item, tags)

    def create_text(self, x, y, text='', fill='black', font=None, anchor='center', tags=(), **_):
        item = QGraphicsSimpleTextItem(str(text))
        key = tuple(font) if isinstance(font, (list, tuple)) else font
        f = self._fonts.get(key)
        if f is None:
            f = self._fonts[key] = _qfont(font or ('Marcellus', 10))
        item.setFont(f)
        item.setBrush(QBrush(QColor(fill)))
        r = item.boundingRect()
        w, h = r.width(), r.height()
        dx = {'nw': 0, 'w': 0, 'sw': 0, 'n': -w / 2, 'center': -w / 2, 's': -w / 2}.get(anchor, -w)
        dy = {'nw': 0, 'n': 0, 'ne': 0, 'w': -h / 2, 'center': -h / 2, 'e': -h / 2}.get(anchor, -h)
        item.setPos(x + self._ox + dx, y + self._oy + dy)
        return self._register(item, tags)

    # ── item queries / changes ────────────────────────────────────────────
    def _ids(self, tag_or_id) -> list:
        if tag_or_id is None:
            return []
        if isinstance(tag_or_id, int):
            return [tag_or_id] if tag_or_id in self._items else []
        if tag_or_id == 'all':
            return list(self._items)
        return list(self._tag_ids.get(tag_or_id, ()))

    def find_withtag(self, tag_or_id) -> tuple:
        ids = self._ids(tag_or_id)
        return tuple(sorted(ids, key=lambda i: self._items[i].zValue()))

    def find_all(self) -> tuple:
        return self.find_withtag('all')

    def gettags(self, iid) -> tuple:
        return self._item_tags.get(iid, ())

    def delete(self, *tags_or_ids):
        for t in tags_or_ids:
            if t == 'all':
                self._scene.clear()
                self._items.clear()
                self._item_tags.clear()
                self._tag_ids.clear()
                self._z = 0.0
                continue
            for iid in self._ids(t):
                item = self._items.pop(iid)
                self._scene.removeItem(item)
                for tg in self._item_tags.pop(iid, ()):
                    s = self._tag_ids.get(tg)
                    if s is not None:
                        s.discard(iid)
                        if not s:
                            del self._tag_ids[tg]

    def move(self, tag_or_id, dx, dy):
        if tag_or_id == 'all':
            # shift the view instead of every item
            self._ox -= dx
            self._oy -= dy
            self._sync_rect()
            return
        for iid in self._ids(tag_or_id):
            self._items[iid].moveBy(dx, dy)

    def bbox(self, tag_or_id):
        rect = None
        for iid in self._ids(tag_or_id):
            r = self._items[iid].sceneBoundingRect()
            rect = r if rect is None else rect.united(r)
        if rect is None:
            return None
        return (int(rect.left() - self._ox), int(rect.top() - self._oy),
                int(rect.right() - self._ox + 0.999), int(rect.bottom() - self._oy + 0.999))

    def coords(self, iid):
        item = self._items.get(iid)
        if item is None:
            return []
        r = item.sceneBoundingRect()
        return [r.left() - self._ox, r.top() - self._oy, r.right() - self._ox, r.bottom() - self._oy]

    def lift(self, tag_or_id, above=None):
        if above is not None:
            return self.tag_raise(tag_or_id, above)
        for iid in self.find_withtag(tag_or_id):
            self._z += 1.0
            self._items[iid].setZValue(self._z)

    def tag_raise(self, tag_or_id, above=None):
        """Raise items to the top, or to just above the topmost item of *above*
        (keeping their relative order), as Tk does."""
        ids = self.find_withtag(tag_or_id)
        if not ids:
            return
        if above is None:
            return self.lift(tag_or_id)
        ref = self.find_withtag(above)
        if not ref:
            return
        z_ref = self._items[ref[-1]].zValue()
        higher = [it.zValue() for it in self._items.values() if it.zValue() > z_ref]
        z_next = min(higher) if higher else z_ref + 1.0
        step = (z_next - z_ref) / (len(ids) + 1)
        for k, iid in enumerate(ids, 1):
            self._items[iid].setZValue(z_ref + k * step)

    def lower(self, tag_or_id, below=None):
        ids = self.find_withtag(tag_or_id)
        if not ids:
            return
        z_min = min((it.zValue() for it in self._items.values()), default=0.0)
        for k, iid in enumerate(ids):
            self._items[iid].setZValue(z_min - len(ids) + k)

    tag_lower = lower

    def itemconfigure(self, iid, **kw):
        for i in self._ids(iid):
            item = self._items[i]
            if 'state' in kw:
                item.setVisible(kw['state'] != 'hidden')

    itemconfig = itemconfigure

    # ── events ────────────────────────────────────────────────────────────
    @staticmethod
    def _state(ev) -> int:
        m = ev.modifiers()
        return ((0x1 if m & Qt.ShiftModifier else 0) | (0x4 if m & Qt.ControlModifier else 0)
                | (0x20000 if m & Qt.AltModifier else 0))

    def _mouse_event(self, ev) -> _Event:
        p = ev.position()
        g = ev.globalPosition()
        return _Event(x=int(p.x()), y=int(p.y()), x_root=int(g.x()), y_root=int(g.y()),
                      state=self._state(ev))

    def _fire(self, name, ev):
        hs = self._handlers.get(name)
        if not hs:
            return False
        for h in list(hs):
            h(ev)
        return True

    _BUTTON = {Qt.LeftButton: 1, Qt.MiddleButton: 2, Qt.RightButton: 3}

    def mousePressEvent(self, ev):
        b = self._BUTTON.get(ev.button())
        if b:
            self.setFocus()
            self._fire(f'<ButtonPress-{b}>', self._mouse_event(ev))
        ev.accept()

    def mouseDoubleClickEvent(self, ev):
        b = self._BUTTON.get(ev.button())
        e = self._mouse_event(ev)
        # Tk fires <Double-Button-N> for the second press if bound, else <ButtonPress-N>
        if not (b == 1 and self._fire('<Double-Button-1>', e)) and b:
            self._fire(f'<ButtonPress-{b}>', e)
        ev.accept()

    def mouseReleaseEvent(self, ev):
        b = self._BUTTON.get(ev.button())
        if b:
            self._fire(f'<ButtonRelease-{b}>', self._mouse_event(ev))
        ev.accept()

    def mouseMoveEvent(self, ev):
        # A widget deleted under the mouse (an info-panel button that rebuilt
        # the panel with its own click) can leave its hand cursor on the window
        # until the mouse leaves it - put the canvas cursor back.
        wh = self.window().windowHandle()
        cur = getattr(self, '_cursor', None)
        if wh is not None and cur is not None and wh.cursor().shape() != cur.shape():
            wh.setCursor(cur)
        e = self._mouse_event(ev)
        btns = ev.buttons()
        if btns & Qt.LeftButton and '<B1-Motion>' in self._handlers:
            self._fire('<B1-Motion>', e)
        elif btns & Qt.MiddleButton and '<B2-Motion>' in self._handlers:
            self._fire('<B2-Motion>', e)
        else:
            self._fire('<Motion>', e)
        ev.accept()

    def wheelEvent(self, ev):
        d = ev.angleDelta().y()
        if d:
            p = ev.position()
            self._fire('<MouseWheel>', _Event(x=int(p.x()), y=int(p.y()), delta=d,
                                              state=self._state(ev)))
        ev.accept()

    def leaveEvent(self, ev):
        self._fire('<Leave>', _Event())
        super().leaveEvent(ev)

    def viewportEvent(self, ev):
        if ev.type() == QEvent.Enter and getattr(self, '_cursor', None) is not None:
            # Re-apply the canvas cursor: a widget deleted under the mouse (an
            # info-panel button rebuilt by its own click) can leave its hand
            # cursor showing over the canvas.
            self.viewport().unsetCursor()
            self.viewport().setCursor(self._cursor)
        return super().viewportEvent(ev)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._sync_rect()
        self._fire('<Configure>', _Event(width=self.viewport().width(),
                                         height=self.viewport().height()))

    def keyPressEvent(self, ev):
        # keys are handled by window-wide shortcuts (see QtCanvasWidget.bind_all)
        ev.ignore()


class _OverlayToggle(QCheckBox):
    """Checkbox bound to a BoolVar (bottom-right quick toggles)."""

    def __init__(self, text: str, var: BoolVar, parent=None):
        super().__init__(text, parent)
        self._var = var
        self.setChecked(var.get())
        self.setCursor(Qt.PointingHandCursor)
        self.toggled.connect(lambda on: var.get() != on and var.set(on))
        var.trace_add('write', lambda *_: self.setChecked(var.get()))


# Tk key sequences used by CanvasCore -> Qt shortcuts
_KEYS = {
    '<Delete>': 'Delete', '<comma>': ',', '<period>': '.',
    '<Control-z>': 'Ctrl+Z', '<Control-y>': 'Ctrl+Y', '<Control-c>': 'Ctrl+C',
    '<Control-v>': 'Ctrl+V', '<Control-a>': 'Ctrl+A',
    '<KeyPress-m>': 'M', '<KeyPress-M>': None,
    '<Shift-KeyPress-u>': 'Shift+U', '<Shift-KeyPress-U>': None,
}

OVERLAY_QSS = f"""
QFrame#canvasOverlay {{ background: {BG_SECTION}; border-radius: 4px; }}
QFrame#canvasOverlay QCheckBox {{ color: {FG_DIM}; spacing: 8px; padding: 2px 6px; }}
QFrame#canvasOverlay QCheckBox:hover {{ color: {FG_GOLD}; }}
QFrame#canvasOverlay QCheckBox::indicator {{ width: 11px; height: 11px; border: 1px solid {FG_GOLD};
                                             border-radius: 2px; background: transparent; }}
QFrame#canvasOverlay QCheckBox::indicator:checked {{ background: {FG_GOLD}; }}
QLabel#islandLabel {{ background: {BG_SECTION}; color: {FG_GOLD}; padding: 3px 6px; }}
QFrame#roadSwap {{ background: {BG_SECTION}; border: 1px solid {BORDER_GOLD}; }}
QFrame#roadSwap QLabel {{ color: {FG_GOLD}; padding: 6px 10px; }}
QFrame#roadSwap QPushButton {{ background: {BG_SECTION}; color: {FG_MAIN}; border: none;
                               text-align: left; padding: 5px 12px; }}
QFrame#roadSwap QPushButton:hover {{ background: {BG_HOVER}; color: {FG_GOLD}; }}
"""


class QtCanvasWidget(CanvasCore, QWidget):
    """Qt shell around CanvasCore."""

    def _init_shell(self, master, **kwargs):
        QWidget.__init__(self, master)
        self._timers: dict = {}
        self._timer_seq = 0
        self._shortcuts: list = []

    # ── shell hooks ───────────────────────────────────────────────────────
    def _bool_var(self, value: bool):
        return BoolVar(value)

    def _make_photo(self, img):
        img = img.convert('RGBA')
        qimg = QImage(img.tobytes('raw', 'RGBA'), img.width, img.height, QImage.Format_RGBA8888)
        return QPixmap.fromImage(qimg.copy())

    def _message(self, kind: str, title: str, text: str):
        (QMessageBox.critical if kind == 'error' else QMessageBox.information)(self, title, text)

    def _show_island_label(self, text: Optional[str]):
        if text is None:
            self._island_label.hide()
            return
        self._island_label.setText(text)
        self._island_label.adjustSize()
        self._island_label.move(4, 4)
        self._island_label.show()
        self._island_label.raise_()

    # ── Tk widget API used by CanvasCore ──────────────────────────────────
    def after(self, ms: int, func=None, *args):
        self._timer_seq += 1
        tid = f'after#{self._timer_seq}'
        t = QTimer(self)
        t.setSingleShot(True)

        def _run():
            self._timers.pop(tid, None)
            t.deleteLater()
            func(*args)
        t.timeout.connect(_run)
        self._timers[tid] = t
        t.start(max(0, int(ms)))
        return tid

    def after_idle(self, func, *args):
        return self.after(0, func, *args)

    def after_cancel(self, tid):
        t = self._timers.pop(tid, None)
        if t is not None:
            t.stop()
            t.deleteLater()

    def update_idletasks(self):
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)

    def bind_all(self, sequence: str, func):
        key = _KEYS.get(sequence, sequence)
        if not key:
            return
        sc = QShortcut(QKeySequence(key), self.window() or self)
        sc.setContext(Qt.ApplicationShortcut)
        sc.activated.connect(lambda: func(_Event()))
        self._shortcuts.append(sc)

    # ── UI construction ───────────────────────────────────────────────────
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.canvas = TkCanvas(self)
        self.canvas.configure(cursor='crosshair')
        lay.addWidget(self.canvas)
        self.setStyleSheet(OVERLAY_QSS)

        self._island_source = None
        self._island_label = QLabel(self.canvas)
        self._island_label.setObjectName('islandLabel')
        self._island_label.hide()

        self._overlay_frame = QFrame(self.canvas)
        self._overlay_frame.setObjectName('canvasOverlay')
        ol = QVBoxLayout(self._overlay_frame)
        ol.setContentsMargins(4, 4, 4, 4)
        ol.setSpacing(2)
        for text, var in [(tr("45° Grid"), self.show_45_grid), (tr("Module Icons"), self.module_show_icon),
                          (tr("Road Icons"), self.road_show_icon), (tr("Module Box Fill"), self.module_rect_mode),
                          (tr("Road Line Tool"), self.line_mode), (tr("Villa/Offic. Radius"), self.show_villa_radius),
                          (tr("In-Range Highlight"), self.show_villa_in_range),
                          (tr("Building Slots"), self.show_slots),
                          (tr("Watered/Drained Area"), self.show_water_area),
                          (tr("Ceres: +50% Farm Fields"), self.ceres_modules)]:
            ol.addWidget(_OverlayToggle(text, var, self._overlay_frame))
            var.trace_add('write', lambda *_a: self._redraw())
        self.ceres_modules.trace_add('write', lambda *_a: self._notify_selection())
        self._overlay_frame.adjustSize()

    def _place_overlays(self):
        f = self._overlay_frame
        f.adjustSize()
        f.move(self.canvas.width() - f.width() - 4, self.canvas.height() - f.height() - 4)

    def resizeEvent(self, ev):
        QWidget.resizeEvent(self, ev)
        self._place_overlays()

    def _bind_events(self):
        c = self.canvas
        c.bind("<Configure>", lambda e: (self._place_overlays(), self._on_resize(e)))
        c.bind("<MouseWheel>", self._on_mousewheel)
        c.bind("<ButtonPress-2>", self._on_pan_start)
        c.bind("<B2-Motion>", self._on_pan_move)
        c.bind("<ButtonRelease-2>", self._on_pan_end)
        c.bind("<ButtonPress-1>", self._on_left_click)
        c.bind("<B1-Motion>", self._on_left_drag)
        c.bind("<ButtonRelease-1>", self._on_left_release)
        c.bind("<ButtonPress-3>", self._on_right_click)
        c.bind("<Double-Button-1>", self._on_double_click)
        c.bind("<Motion>", self._on_mouse_move)
        c.bind("<Leave>", self._on_mouse_leave)

        self.bind_all("<Delete>", self._on_delete_key)
        self.bind_all("<comma>", self._on_rotate_ccw)
        self.bind_all("<period>", self._on_rotate_cw)
        self.bind_all("<Control-z>", self._on_undo)
        self.bind_all("<Control-y>", self._on_redo)
        self.bind_all("<Control-c>", self._on_copy)
        self.bind_all("<Control-v>", self._on_paste)
        self.bind_all("<Control-a>", self._on_select_all)
        self.bind_all("<KeyPress-m>", lambda e: self.start_move_mode())
        self.bind_all("<Shift-KeyPress-u>", self._on_road_swap)

    def _show_road_swap_dialog(self, from_guid: int, options: list):
        """Small frameless popup listing road types to swap to."""
        popup = QFrame(self.window(), Qt.Popup)
        popup.setObjectName('roadSwap')
        popup.setStyleSheet(OVERLAY_QSS)
        lay = QVBoxLayout(popup)
        lay.setContentsMargins(1, 1, 1, 4)
        lay.setSpacing(1)
        lay.addWidget(QLabel(tr("Swap ALL roads to:")))
        for guid, name in options:
            btn = QPushButton(name)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, g=guid: (popup.close(), self._swap_all_roads(from_guid, g)))
            lay.addWidget(btn)
        popup.adjustSize()
        c = self.canvas
        popup.move(c.winfo_rootx() + (c.width() - popup.width()) // 2,
                   c.winfo_rooty() + (c.height() - popup.height()) // 2)
        popup.show()
