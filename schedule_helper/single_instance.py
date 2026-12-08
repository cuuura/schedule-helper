"""One running app per data profile: a second launch asks the running one to show its window and ends quietly.

The instance name is derived from the workspace the process would open (the default data folder under the current
``LOCALAPPDATA``, or the explicit ``--db`` file), so launches with different isolated profiles never meet.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .instance_pipe import instance_name  # noqa: F401  (re-exported: the Qt-free half lives there)

_SHOW = b"show\n"
_REFRESH = b"refresh\n"


def notify_existing(name: str, *, timeout_ms: int = 700) -> bool:
    """True when a running instance of this profile accepted the request to show its window."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(timeout_ms):
        return False
    socket.write(_SHOW)
    socket.waitForBytesWritten(timeout_ms)
    # The running app answers once it has handled the request. No answer (it is quitting or stuck): start normally.
    acknowledged = socket.waitForReadyRead(timeout_ms * 3) and bytes(socket.readAll()).startswith(b"ok")
    socket.disconnectFromServer()
    return acknowledged


class InstanceServer(QObject):
    """Listens for later launches of this profile and calls ``show`` for each of them.

    ``refresh`` (optional) answers the MCP server process, which tells the running app that it changed the data."""

    def __init__(self, name: str, show, parent=None, refresh=None):
        super().__init__(parent)
        self._show = show
        self._refresh = refresh
        self._server = QLocalServer(self)
        QLocalServer.removeServer(name)  # a name left by a crashed process
        self.listening = self._server.listen(name)
        self._server.newConnection.connect(self._accept)

    def _accept(self):
        while (socket := self._server.nextPendingConnection()) is not None:
            socket.readyRead.connect(lambda s=socket: self._read(s))
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read(socket)

    def _read(self, socket):
        message = bytes(socket.readAll()).strip()
        if message == _SHOW.strip():
            self._show()
        elif message == _REFRESH.strip() and self._refresh is not None:
            try:
                self._refresh()
            except Exception:  # a failed repaint must not leave the sender waiting
                pass
        else:
            return
        socket.write(b"ok\n")
        socket.flush()

    def close(self):
        self._server.close()
