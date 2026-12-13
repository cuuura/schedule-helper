"""Native list rows for dated work, review requests, and saved sources."""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from .theme import color


HEADING_ROLE = Qt.ItemDataRole.UserRole + 7  # a group heading row (not a task); "sub", "note", "summary" are its quieter forms


class WorkListDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        kind = index.data(HEADING_ROLE)
        if kind:
            extra = {"sub": 8, "note": 10, "summary": 22}.get(kind, 12)
            return QSize(160, option.fontMetrics.height() + extra)
        return QSize(160, max(56, option.fontMetrics.height() * 2 + 16))

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        kind = index.data(HEADING_ROLE)
        if kind:
            heading = QFont(option.font)
            if kind == "note":
                heading.setItalic(True)
                painter.fillRect(rect, color("surface"))
                painter.setPen(color("ink_muted"))
            elif kind == "sub":
                heading.setBold(True)
                painter.fillRect(rect, color("surface"))
                painter.fillRect(QRect(rect.left(), rect.bottom(), rect.width(), 1), color("line_soft"))
                painter.setPen(color("ink_muted"))
            else:
                heading.setBold(True)
                painter.fillRect(rect, color("surface_header"))
                painter.setPen(color("ink_strong" if kind == "summary" else "ink_soft"))
            if kind == "summary":
                heading.setPointSizeF(heading.pointSizeF() * 1.1)
            painter.setFont(heading)
            if option.state & QStyle.State_Selected:  # a folding heading takes the keyboard focus
                painter.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()), color("accent"))
            indent = {"sub": 26, "note": 26}.get(kind, 14)
            painter.drawText(rect.adjusted(indent, 0, -14, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data())
            painter.restore()
            return
        selected = bool(option.state & QStyle.State_Selected)
        focused = bool(option.state & QStyle.State_HasFocus)
        painter.fillRect(rect, color("selection_bg" if selected else "surface"))
        painter.fillRect(QRect(rect.left(), rect.bottom(), rect.width(), 1), color("line_soft"))
        if selected or focused:
            painter.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()), color("accent"))

        title, _, detail = index.data().partition("\n")
        area = rect.adjusted(14, 5, -36, -5)
        heading = QFont(option.font)
        heading.setBold(True)
        painter.setFont(heading)
        metrics = QFontMetrics(heading)
        upper = QRect(area.x(), area.y(), area.width(), area.height() // 2)
        painter.setPen(color("ink_strong"))
        painter.drawText(upper, Qt.AlignLeft | Qt.AlignVCenter, metrics.elidedText(title, Qt.ElideRight, area.width()))
        painter.setFont(option.font)
        painter.setPen(color("ink_muted"))
        lower = upper.translated(0, upper.height())
        painter.drawText(lower, Qt.AlignLeft | Qt.AlignVCenter, option.fontMetrics.elidedText(detail, Qt.ElideRight, area.width()))
        painter.setPen(color("ink_muted"))
        painter.drawText(rect.adjusted(0, 0, -14, 0), Qt.AlignRight | Qt.AlignVCenter, "›")
        painter.restore()
