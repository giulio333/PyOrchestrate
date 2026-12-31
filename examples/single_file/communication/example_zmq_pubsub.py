from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import ConsumerProcessAgent, PeriodicProcessAgent
from PyOrchestrate.plugins import SocketType, ZeroMQPubSub


class Publisher(PeriodicProcessAgent):

    class Config(PeriodicProcessAgent.Config):

        limit = 100
        execution_interval = 0.05
        counter: int = 1

    class Plugin(PeriodicProcessAgent.Plugin):
        zmq = ZeroMQPubSub("tcp://*:5556", SocketType.PUB)

    config: Config
    plugin: Plugin

    def runner(self):
        self.logger.info("Sending message")
        self.plugin.zmq.send(f"Message {self.config.counter}".encode())
        self.config.counter += 1

    def on_close(self):
        self.plugin.zmq.send(b"END")


class Subscriber(ConsumerProcessAgent[bytes]):

    class Plugin(ConsumerProcessAgent.Plugin):

        zmq = ZeroMQPubSub("tcp://localhost:5556", SocketType.SUB)

    plugin: Plugin

    def receive(self, timeout):
        return self.plugin.zmq.recv(timeout=timeout)

    def handle(self, message):
        self.logger.info(f"Received message: {message.decode()}")

        if message == b"END":
            self.stop()


if __name__ == "__main__":
    with Orchestrator() as orchestrator:
        # register agents
        orchestrator.apply(JobSpec("Publisher", Publisher))
        orchestrator.apply(JobSpec("Subscriber", Subscriber))
