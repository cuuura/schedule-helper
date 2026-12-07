"""Native list rows for dated work, review requests, and saved sources."""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import QStyle, QStyledItemDelegate


HEADING_ROLE = Qt.ItemDataRole.UserRole + 7  # a group heading row (not a task)


class WorkListDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        if index.data(HEADING_ROLE):
            return QSize(160, option.fontMetrics.height() + 12)
        return QSize(160, max(56, option.fontMetrics.height() * 2 + 16))

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        if index.data(HEADING_ROLE):
            painter.fillRect(rect, QColor("#EEF2F7"))
            heading = QFont(option.font)
            heading.setBold(True)
            painter.setFont(heading)
            painter.setPen(QColor("#334A63"))
            painter.drawText(rect.adjusted(14, 0, -14, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data())
            painter.restore()
            return
        selected = bool(option.state & QStyle.State_Selected)
        focused = bool(option.state & QStyle.State_HasFocus)
        painter.fillRect(rect, QColor("#e6effa" if selected else "#ffffff"))
        painter.fillRect(QRect(rect.left(), rect.bottom(), rect.width(), 1), QColor("#e2e8ef"))
        if selected or focused:
            painter.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()), QColor("#245c97"))

        title, _, detail = index.data().partition("\n")
        area = rect.adjusted(14, 5, -36, -5)
        heading = QFont(option.font)
        heading.setBold(True)
        painter.setFont(heading)
        metrics = QFontMetrics(heading)
        upper = QRect(area.x(), area.y(), area.width(), area.height() // 2)
        painter.setPen(QColor("#1e344e"))
        painter.drawText(upper, Qt.AlignLeft | Qt.AlignVCenter, metrics.elidedText(title, Qt.ElideRight, area.width()))
        painter.setFont(option.font)
        painter.setPen(QColor("#52677d"))
        lower = upper.translated(0, upper.height())
        painter.drawText(lower, Qt.AlignLeft | Qt.AlignVCenter, option.fontMetrics.elidedText(detail, Qt.ElideRight, area.width()))
        painter.setPen(QColor("#70849a"))
        painter.drawText(rect.adjusted(0, 0, -14, 0), Qt.AlignRight | Qt.AlignVCenter, "›")
        painter.restore()
