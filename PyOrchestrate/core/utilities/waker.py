"""A way to interrupt a thread that waits on sockets."""

import socket
import threading


class Waker:
    """Interrupts, from any thread, a thread that waits on sockets.

    What it waits on, a ZeroMQ socket or the lines of the agents, belongs to that
    thread alone. So it also waits on a plain socket, which the others may write to.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending = False
        # Not a pipe: on Windows only sockets can be polled.
        self._reader, self._writer = socket.socketpair()

    @property
    def reader(self) -> socket.socket:
        """The socket to wait on: it is readable from `set` to `clear`."""
        return self._reader

    def set(self) -> None:
        """End the wait, or the next one if there is none; does nothing once closed."""
        with self._lock:
            if self._pending or self._writer.fileno() == -1:
                return
            self._writer.send(b"\0")
            self._pending = True

    def clear(self) -> None:
        """Forget the wake-ups so far. Only for the thread that waits."""
        with self._lock:
            if self._pending:
                self._reader.recv(1)
                self._pending = False

    def close(self) -> None:
        """Close the sockets. Calling it more than once is safe."""
        with self._lock:
            self._pending = False
            self._reader.close()
            self._writer.close()
