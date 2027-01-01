Web Interface
=============

The monitoring server (``pyorchestrate-web``) exposes orchestrator state and
optional workload control. The embedded HTTP gateway exposes allowlisted
Service capabilities. Both require the ``web`` extra.

PyOrchestrate.web_interface.server
----------------------------------

.. automodule:: PyOrchestrate.web_interface.server

PyOrchestrate.web_interface.hosts
---------------------------------

.. automodule:: PyOrchestrate.web_interface.hosts

PyOrchestrate.web_interface.pages
---------------------------------

.. automodule:: PyOrchestrate.web_interface.pages
   :exclude-members: add_page_routes

.. The signature is written here: the default is a path of the machine that
.. builds the reference.

.. autofunction:: PyOrchestrate.web_interface.pages.add_page_routes(app: FastAPI, folder: Path = <package>/app) -> None

PyOrchestrate.web_interface.console_api
---------------------------------------

.. automodule:: PyOrchestrate.web_interface.console_api

PyOrchestrate.web_interface.manifest_api
----------------------------------------

.. automodule:: PyOrchestrate.web_interface.manifest_api

PyOrchestrate.web_interface.gateway_routes
------------------------------------------

.. automodule:: PyOrchestrate.web_interface.gateway_routes
   :members: GatewayConfig, RouteSpec
   :exclude-members: as_tuple

PyOrchestrate.web_interface.gateway
-----------------------------------

.. automodule:: PyOrchestrate.web_interface.gateway
   :members: create_gateway_app
