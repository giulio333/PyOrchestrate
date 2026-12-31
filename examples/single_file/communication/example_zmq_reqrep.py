from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import ConsumerProcessAgent, PeriodicProcessAgent
from PyOrchestrate.plugins import SocketType, ZeroMQReqRep


class RequestAgent(PeriodicProcessAgent):

    class Config(PeriodicProcessAgent.Config):

        limit = 100
        execution_interval = 0.05
        counter: int = 1

    class Plugin(PeriodicProcessAgent.Plugin):
        zmq = ZeroMQReqRep("tcp://localhost:5561", SocketType.REQ)

    config: Config
    plugin: Plugin

    def runner(self):
        last = self.config.counter == self.config.limit
        message = "END" if last else f"Message {self.config.counter}"
        self.logger.info(f"Sending: {message}")
        self.plugin.zmq.send(message.encode())

        response = self.plugin.zmq.recv(timeout=5)
        if response is None:
            # A REQ socket cannot send again without the reply: the agent ends here,
            # and another attempt would open a new socket.
            raise TimeoutError("No reply within 5 seconds")
        self.logger.info(f"Received response: {response.decode()}")
        self.config.counter += 1


class ReplyAgent(ConsumerProcessAgent[bytes]):

    class Plugin(ConsumerProcessAgent.Plugin):

        zmq = ZeroMQReqRep("tcp://localhost:5561", SocketType.REP)

    plugin: Plugin

    def receive(self, timeout):
        return self.plugin.zmq.recv(timeout=timeout)

    def handle(self, message):
        self.logger.info(f"Received message: {message.decode()}")

        if message == b"END":
            self.plugin.zmq.send(b"OK: END")
            self.stop()
        else:
            self.plugin.zmq.send(b"ACK")

    def failed(self, message, error):
        # A REP socket cannot receive again before it has replied.
        self.plugin.zmq.send(b"ERROR")


if __name__ == "__main__":
    with Orchestrator() as orchestrator:
        # register agents
        orchestrator.apply(JobSpec("RequestAgent", RequestAgent))
        orchestrator.apply(JobSpec("ReplyAgent", ReplyAgent))
