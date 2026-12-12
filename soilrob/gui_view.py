"""Independent native-coordinate image viewers for the desktop workbench."""
from __future__ import annotations

import math
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PIL import Image


def pixmap(image: Image.Image) -> G.QPixmap:
    rgb = image.convert("RGB")
    pixels = rgb.tobytes()
    qimage = G.QImage(pixels, rgb.width, rgb.height, 3 * rgb.width, G.QImage.Format.Format_RGB888)
    return G.QPixmap.fromImage(qimage.copy())


class NativeView(W.QGraphicsView):
    hovered = C.Signal(object)
    region_created = C.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(W.QGraphicsScene(self))
        self.setBackgroundBrush(G.QColor("#202c31"))
        self.setFrameShape(W.QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setAccessibleName("Image viewer, native coordinates")
        self.setTransformationAnchor(W.QGraphicsView.AnchorUnderMouse)
        self.setRenderHint(G.QPainter.SmoothPixmapTransform, False)
        self.setDragMode(W.QGraphicsView.ScrollHandDrag)
        self.shape = (0, 0)
        self.drawing = "Pan"
        self.vertices = []
        self.native = False
        self.show_grid = False
        self.fitting = True
        self.message = ""
        self.regions = []
        self.labels = True
        self.extrema = []
        self.contours = []

    def put(self, image, native=False, message=""):
        old_shape = self.shape
        self.scene().clear()
        self.native = native
        self.vertices = []
        self.message = message
        self.shape = (image.height, image.width) if image is not None else (0, 0)
        if image is not None:
            self.scene().addPixmap(pixmap(image))
            self.setSceneRect(0, 0, image.width, image.height)
        else:
            self.setSceneRect(0, 0, 1, 1)
        if self.fitting or self.shape != old_shape:
            self.fit()
        self.viewport().update()

    def fit(self):
        self.fitting = True
        if all(self.shape):
            self.fitInView(self.sceneRect(), C.Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitting:
            self.fit()

    def wheelEvent(self, event):
        self.zoom(1.25 if event.angleDelta().y() > 0 else .8)
        event.accept()

    def zoom(self, factor):
        if all(self.shape) and .04 <= self.transform().m11() * factor <= 180:
            self.fitting = False
            self.scale(factor, factor)
            self.viewport().update()

    def set_tool(self, name):
        self.drawing = name
        self.vertices = []
        self.setDragMode(W.QGraphicsView.ScrollHandDrag if name == "Pan" else W.QGraphicsView.NoDrag)
        self.viewport().update()

    def pixel_at(self, viewport_position):
        p = self.mapToScene(viewport_position)
        x, y = math.floor(p.x()), math.floor(p.y())
        h, w = self.shape
        return (x, y) if 0 <= x < w and 0 <= y < h else None

    def mouseMoveEvent(self, event):
        self.hovered.emit(self.pixel_at(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.hovered.emit(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        p = self.pixel_at(event.position().toPoint())
        if self.native and self.drawing != "Pan" and event.button() == C.Qt.LeftButton and p is not None:
            x, y = p
            if self.drawing == "Spot":
                self.region_created.emit({"kind": "spot", "x": x, "y": y})
            elif self.drawing == "Rectangle" and self.vertices:
                x0, y0 = self.vertices.pop()
                self.region_created.emit(dict(kind="rectangle", x0=min(x, x0), y0=min(y, y0),
                                              x1=max(x, x0)+1, y1=max(y, y0)+1))
            elif not self.vertices or self.vertices[-1] != p:
                self.vertices.append(p)
            self.viewport().update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def finish_polygon(self):
        if self.drawing == "Polygon" and len(set(self.vertices)) >= 3:
            # Vertex clicks denote pixel centres in the grid corner-based reference.
            self.region_created.emit({"kind": "polygon", "points": [[x+.5, y+.5] for x, y in self.vertices]})
        self.vertices = []
        self.viewport().update()

    def mouseDoubleClickEvent(self, event):
        if self.native and self.drawing == "Polygon":
            self.finish_polygon()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (C.Qt.Key_Enter, C.Qt.Key_Return):
            self.finish_polygon()
        elif event.key() == C.Qt.Key_Escape:
            self.vertices = []
            self.viewport().update()
        else:
            super().keyPressEvent(event)

    def drawForeground(self, painter, rect):
        painter.save()
        if self.message:
            painter.resetTransform()
            painter.setPen(G.QColor("#e4e9e9"))
            area = self.viewport().rect().adjusted(14, 14, -14, -14)
            painter.drawText(area, C.Qt.AlignCenter | C.Qt.TextWordWrap, self.message)
        elif self.native:
            h, w = self.shape
            def pen(color, width=1):
                p = G.QPen(G.QColor(color))
                p.setCosmetic(True)
                p.setWidthF(width)
                painter.setPen(p)
            if self.show_grid and self.transform().m11() >= 5:
                pen("#60819393")
                for x in range(max(0, int(rect.left())), min(w, math.ceil(rect.right()))+1):
                    painter.drawLine(C.QPointF(x, 0), C.QPointF(x, h))
                for y in range(max(0, int(rect.top())), min(h, math.ceil(rect.bottom()))+1):
                    painter.drawLine(C.QPointF(0, y), C.QPointF(w, y))
            pen("#f8f6df")
            for line in self.contours:
                painter.drawPolyline(G.QPolygonF([C.QPointF(x+.5, y+.5) for x, y in line]))
            pen("#d5fc88", 1.5)
            texts = []
            for r in self.regions:
                kind = r.get("kind")
                if kind == "spot":
                    x, y = r["x"], r["y"]
                    painter.drawRect(C.QRectF(x, y, 1, 1))
                elif kind == "rectangle":
                    x, y = r["x0"], r["y0"]
                    painter.drawRect(C.QRectF(x, y, r["x1"]-x, r["y1"]-y))
                elif kind == "polygon" and r.get("points"):
                    x, y = r["points"][0]
                    painter.drawPolygon(G.QPolygonF([C.QPointF(*v) for v in r["points"]]))
                else:
                    continue
                texts.append((x, y, r.get("name", r.get("label", ""))))
            if self.vertices:
                pen("#f4ce79", 2)
                painter.drawPolyline(G.QPolygonF([C.QPointF(x+.5,y+.5) for x,y in self.vertices]))
                for x,y in self.vertices:
                    painter.drawRect(C.QRectF(x, y, 1, 1))
            pen("#ffffff", 2)
            for x, y, label in self.extrema:
                painter.drawLine(C.QPointF(x-1,y+.5), C.QPointF(x+2,y+.5))
                painter.drawLine(C.QPointF(x+.5,y-1), C.QPointF(x+.5,y+2))
                texts.append((x, y, label))
            if self.labels:
                positions = [(painter.transform().map(C.QPointF(x, y)), t) for x,y,t in texts if t]
                painter.resetTransform()
                painter.setFont(G.QFont("Segoe UI", 9))
                for p, label in positions:
                    painter.fillRect(C.QRectF(p.x(), p.y()-18, painter.fontMetrics().horizontalAdvance(label)+8,18),G.QColor("#dc253036"))
                    painter.setPen(G.QColor("white"))
                    painter.drawText(p+C.QPointF(4,-4), label)
        painter.restore()


class Histogram(W.QWidget):
    def __init__(self):
        super().__init__()
        self.bins = []
        self.setMinimumHeight(72)
        self.setAccessibleName("Distribution of finite whole-frame temperatures")

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.fillRect(self.rect(), G.QColor("#e6ebe7"))
        if len(self.bins) and max(self.bins):
            width = self.width()/len(self.bins)
            peak = max(self.bins)
            for i, count in enumerate(self.bins):
                h = (self.height()-4)*count/peak
                p.fillRect(C.QRectF(i*width, self.height()-h, max(1,width-1), h), G.QColor("#32695e"))
        p.end()


class Scale(W.QWidget):
    def __init__(self):
        super().__init__()
        self.colors = None
        self.setFixedHeight(8)
        self.setAccessibleName("Colour scale from lower to upper limit")

    def paintEvent(self, event):
        if self.colors is not None:
            p = G.QPainter(self)
            p.drawPixmap(self.rect(), self.colors)
            p.end()

