"""Module for managing plugin initialization and finalization."""

from collections import OrderedDict
import inspect

from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol
from PyOrchestrate.core.base.base import BaseClassPlugin


class PluginManager:
    """
    Class responsible for managing plugins, providing methods for initialization and finalization.
    """

    def __init__(self, plugins: BaseClassPlugin):
        """
        Initialize the PluginManager with the provided plugins instance.

        Parameters:
            plugins: An object containing plugin instances defined as attributes.
        """
        self.plugins: BaseClassPlugin = plugins
        self._owner = None  # Reference to the owner (agent/orchestrator)

        # Plugin instances will be extracted lazily to avoid serialization issues
        # with multiprocessing (ZMQ contexts are not picklable)
        self._plugin_instances: list[tuple[str, PluginProtocol]] | None = None
        self._started_plugins: list[tuple[str, PluginProtocol]] | None = None

    def _extract_plugin_instances(self):
        plugins = self.plugins
        merged: OrderedDict[str, PluginProtocol] = OrderedDict()

        def is_plugin_instance(val) -> bool:
            if val is None:
                return False
            if inspect.isfunction(val) or inspect.ismethod(val) or inspect.isclass(val):
                return False
            return True

        # A dict, not a set: plugins start in the order they are defined, from
        # the base class down, then the ones given to the constructor.
        keys: dict[str, None] = {}
        for klass in reversed(type(plugins).__mro__):
            keys.update(dict.fromkeys(vars(klass)))
        keys.update(dict.fromkeys(vars(plugins)))
        keys.update(dict.fromkeys(getattr(plugins, "_custom_attr", ())))

        # Use getattr to resolve each attribute (respects __getattribute__ priority)
        for key in keys:
            if key.startswith("_"):
                continue
            try:
                value = getattr(plugins, key)
                if is_plugin_instance(value):
                    merged[key] = value
            except AttributeError:
                continue

        return list(merged.items())

    def set_owner(self, owner):
        """
        Set the owner (agent/orchestrator) reference for plugins that need it.

        This is called by the agent or orchestrator during initialization to provide
        plugins with access to the owner instance.

        Args:
            owner: The agent or orchestrator instance that owns these plugins
        """
        self._owner = owner

        # Extract plugins lazily when setting owner (ensures we're in the correct process)
        if self._plugin_instances is None:
            self._plugin_instances = self._extract_plugin_instances()

        # Pass owner reference to plugins using the cached plugin instances
        for name, plugin_instance in self._plugin_instances:
            try:
                plugin_instance.set_owner(owner)
            except Exception as e:
                self._log_error(
                    f"Failed to set owner reference for plugin '{name}': {e}"
                )

    def plugin_info(self):
        """
        Log information about all managed plugins.

        This method iterates through all cached plugin instances and logs their names and types.
        """
        # Ensure plugins are extracted before logging info
        if self._plugin_instances is None:
            self._plugin_instances = self._extract_plugin_instances()

        if self._owner:
            self._owner.logger.info(
                f"PluginManager: Managing {len(self._plugin_instances)} plugins:"
            )
            for name, plugin_instance in self._plugin_instances:
                self._owner.logger.info(
                    f" - Plugin '{name}': {type(plugin_instance).__name__}"
                )

    def _log_error(self, message):
        """Helper method to log errors using owner's logger or print as fallback."""
        if self._owner:
            self._owner.logger.error(message)
        else:
            print(f"PluginManager ERROR: {message}")

    def initialize_plugins(self, *, enforce_required: bool = False) -> None:
        """
        Initialize all plugins using the cached plugin instances.

        Agents enable enforce_required to stop on required plugin failures and
        clean up optional plugins that fail to initialize.
        """
        # Extract plugins lazily to avoid serialization issues with multiprocessing
        if self._plugin_instances is None:
            self._plugin_instances = self._extract_plugin_instances()

        if self._owner:
            self._owner.logger.debug(
                f"PluginManager: Initializing {len(self._plugin_instances)} plugins"
            )

        self._started_plugins = [] if enforce_required else None
        for name, plugin_instance in self._plugin_instances:
            if self._owner:
                self._owner.logger.debug(
                    f"PluginManager: Initializing plugin '{name}' ({type(plugin_instance).__name__})"
                )
            if self._started_plugins is not None:
                self._started_plugins.append((name, plugin_instance))
            try:
                plugin_instance.initialize()
            except Exception as error:
                message = f"Failed to initialize plugin '{name}': {error}"
                if self._started_plugins is not None and getattr(
                    plugin_instance, "required", False
                ):
                    raise RuntimeError(message) from error
                self._log_error(message)
                if self._started_plugins is not None:
                    self._started_plugins.pop()
                    try:
                        plugin_instance.finalize()
                    except Exception as cleanup_error:
                        self._log_error(
                            f"Failed to finalize plugin '{name}': {cleanup_error}"
                        )
            else:
                if self._owner:
                    self._owner.logger.debug(
                        f"PluginManager: Plugin '{name}' initialized successfully"
                    )

    def finalize_plugins(self, *, raise_errors: bool = False) -> None:
        """
        Finalize all plugins using the cached plugin instances.

        Calls every finalizer. With raise_errors, propagate the first failure
        after the remaining plugins have had a chance to clean up.
        """
        # If plugins were never initialized, nothing to finalize
        if self._plugin_instances is None:
            return

        plugins = (
            self._started_plugins
            if self._started_plugins is not None
            else self._plugin_instances
        )
        first_error: Exception | None = None
        for name, plugin_instance in plugins:
            try:
                plugin_instance.finalize()
            except Exception as e:
                self._log_error(f"Failed to finalize plugin '{name}': {e}")
                if first_error is None:
                    first_error = e
        if raise_errors and first_error is not None:
            raise first_error

    def get_plugin(self, plugin_name: str) -> PluginProtocol | None:
        """
        Get a specific plugin instance by name.

        Args:
            plugin_name: The name of the plugin to retrieve.

        Returns:
            The plugin instance if found, otherwise None.
        """
        # Extract plugins lazily if not done yet
        if self._plugin_instances is None:
            self._plugin_instances = self._extract_plugin_instances()

        for name, plugin_instance in self._plugin_instances:
            if name == plugin_name:
                return plugin_instance
        return None
