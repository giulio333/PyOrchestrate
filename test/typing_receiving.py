"""Type-checked by `mypy` (listed in `[tool.mypy] files`), never run by pytest.

What `recv()` returns depends on its arguments: without a time limit a message always
comes, so the code that uses it at once stays valid. A consumer agent handles messages of
the type that it receives. Each mistake below has an ignore: if
mypy stops reporting it, the ignore is unused, and that is an error here.
"""

# mypy: warn-unused-ignores

from typing import TYPE_CHECKING, assert_type

from PyOrchestrate.agent import ConsumerProcessAgent, ConsumerThreadAgent
from PyOrchestrate.plugins import SocketType, ZeroMQPushPull, ZeroMQRouterDealer


class Worker(ConsumerProcessAgent[bytes]):
    class Plugin(ConsumerProcessAgent.Plugin):
        zmq = ZeroMQPushPull("tcp://127.0.0.1:5560", SocketType.PULL)

    plugin: Plugin

    def receive(self, timeout: float) -> bytes | None:
        return self.plugin.zmq.recv(timeout=timeout)

    def handle(self, message: bytes) -> None:
        self.logger.info(message.decode())


class Mismatched(ConsumerThreadAgent[bytes]):
    def receive(self, timeout: float) -> str | None:  # type: ignore[override]
        return "a text"

    def handle(self, message: dict[str, int]) -> None:  # type: ignore[override]
        ...

    def done(self, message: str) -> None: ...  # type: ignore[override]

    def failed(self, message: str, error: Exception) -> None:  # type: ignore[override]
        ...


class OwnLoop(ConsumerThreadAgent[bytes]):
    def receive(self, timeout: float) -> bytes | None:
        return None

    def handle(self, message: bytes) -> None: ...

    def execute(self) -> None: ...  # type: ignore[misc]


if TYPE_CHECKING:
    pull = ZeroMQPushPull("tcp://127.0.0.1:5560", SocketType.PULL)
    seconds: float | None = None

    assert_type(pull.recv(), bytes)
    assert_type(pull.recv(blocking=False), bytes)
    assert_type(pull.recv(timeout=None), bytes)
    assert_type(pull.recv(timeout=0.5), bytes | None)
    assert_type(pull.recv(timeout=0), bytes | None)
    assert_type(pull.recv(timeout=seconds), bytes | None)
    pull.recv().decode()
    pull.recv(timeout=0.5).decode()  # type: ignore[union-attr]
    pull.recv(timeout="1")  # type: ignore[call-overload]

    router = ZeroMQRouterDealer("tcp://127.0.0.1:5562", SocketType.ROUTER)

    assert_type(router.recv_multipart(), list[bytes])
    assert_type(router.recv_multipart(blocking=False), list[bytes])
    assert_type(router.recv_multipart(timeout=0.5), list[bytes] | None)
    identity, message = router.recv_multipart()

    worker = Worker()
    assert_type(worker.receive(1), bytes | None)
    worker.handle("a text")  # type: ignore[arg-type]
    Worker.Config(receive_timeout=1, limit=10)
    Worker.Config(receive_timeout="1")  # type: ignore[arg-type]
