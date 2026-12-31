"""
Example demonstrating ZeroMQ Router/Dealer pattern for advanced request/reply
routing.

This example shows how to use the ZeroMQRouterDealer class to create an
advanced messaging system where one ROUTER socket can handle multiple DEALER
clients.

The Router/Dealer pattern is useful for:
- Load balancing between multiple workers
- Advanced request/reply patterns with client identity tracking
- Asynchronous request/reply messaging
- Building proxy servers and message brokers

Run this script to see multiple dealers communicating with a single router.

Dynamic Plugin Configuration:
- Each DealerAgent dynamically creates its ZeroMQ plugin with a unique
  identity
- The identity is passed from the agent's configuration to the plugin
  constructor
- This allows multiple dealers to have distinct identities in the same
  application
"""

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import ConsumerProcessAgent, PeriodicProcessAgent
from PyOrchestrate.plugins import SocketType, ZeroMQRouterDealer


class RouterAgent(ConsumerProcessAgent[list[bytes]]):
    """Agent that acts as a router server, handling multiple dealer clients."""

    class Config(ConsumerProcessAgent.Config):
        """Configuration for the RouterAgent."""

        limit = 15  # End after this many messages

    class Plugin(ConsumerProcessAgent.Plugin):
        """Plugin for the RouterAgent."""

        zmq = ZeroMQRouterDealer("tcp://*:5562", SocketType.ROUTER)

    config: Config
    plugin: Plugin

    def receive(self, timeout):
        return self.plugin.zmq.recv_multipart(timeout=timeout)

    def handle(self, message):
        # The first frame is the identity of the client
        client_identity, text = message[0], message[1].decode()
        self.logger.info(f"Router received from {client_identity.decode()}: {text}")

        # Send response back to specific client
        response = f"ACK from Router: {text}"
        self.plugin.zmq.send_multipart([client_identity, response.encode()])


class DealerAgent(PeriodicProcessAgent):
    """Agent that acts as a dealer client, sending requests to the router."""

    class Config(PeriodicProcessAgent.Config):
        """Configuration for the DealerAgent."""

        limit = 5
        execution_interval = 0.5
        counter: int = 1
        dealer_id: str = "dealer1"

    class Plugin(PeriodicProcessAgent.Plugin):
        """Plugin for the DealerAgent."""

        # Plugin will be created dynamically in setup() method
        zmq: ZeroMQRouterDealer

    config: Config
    plugin: Plugin

    def setup(self):
        # Create the ZeroMQ plugin dynamically with the correct identity
        self.plugin.zmq = ZeroMQRouterDealer(
            "tcp://localhost:5562",
            SocketType.DEALER,
            identity=self.config.dealer_id.encode(),
        )
        # Initialize the plugin manually since it wasn't created during
        # class definition
        self.plugin.zmq.initialize()

    def runner(self):
        # Send request to router
        message = f"Message {self.config.counter} from {self.config.dealer_id}"
        self.logger.info(f"Dealer {self.config.dealer_id} sending: {message}")
        self.plugin.zmq.send(message.encode())

        # Receive response from router
        response = self.plugin.zmq.recv(timeout=0.5)
        if response is None:
            self.logger.warning(f"Dealer {self.config.dealer_id} no response received")
        else:
            self.logger.info(
                f"Dealer {self.config.dealer_id} received: {response.decode()}"
            )

        self.config.counter += 1

    def on_close(self):
        # Manually finalize the plugin since it was created dynamically
        if hasattr(self.plugin, "zmq") and self.plugin.zmq is not None:
            self.plugin.zmq.finalize()
        self.logger.info(f"Dealer {self.config.dealer_id} shutting down")


if __name__ == "__main__":
    with Orchestrator() as orchestrator:
        # Register router agent (server)
        orchestrator.apply(JobSpec("RouterAgent", RouterAgent))

        # Register multiple dealer agents (clients)
        for dealer_id in ["dealer1", "dealer2", "dealer3"]:
            orchestrator.apply(
                JobSpec(
                    f"DealerAgent_{dealer_id}",
                    DealerAgent,
                    config=DealerAgent.Config(
                        dealer_id=dealer_id,
                        execution_interval=0.3 + int(dealer_id[-1]) * 0.1,
                    ),
                )
            )
