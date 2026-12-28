"""Capabilities: agent methods an AI client can call through the orchestrator."""

from PyOrchestrate.core.capabilities.declaration import (
    CapabilityError,
    CapabilitySpec,
    ErrorSpec,
    capability,
    collect_capabilities,
)
from PyOrchestrate.core.capabilities.errors import ServiceError
from PyOrchestrate.core.capabilities.server import CapabilityServer, capability_request

__all__ = [
    "capability",
    "capability_request",
    "CapabilityError",
    "CapabilityServer",
    "CapabilitySpec",
    "ErrorSpec",
    "ServiceError",
    "collect_capabilities",
]
