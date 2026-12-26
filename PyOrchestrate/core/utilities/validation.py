from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal, TypeVar


class _ValidationSeverity(Enum):
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


@dataclass(frozen=True)
class _ValidationResult:
    field: str
    message: str
    severity: _ValidationSeverity

    def __str__(self) -> str:
        return f"{self.severity.value.upper()}: [{self.field}] {self.message}"


_CheckMethod = TypeVar("_CheckMethod", bound=Callable[[Any], bool])


def check(
    field: str,
    message: str,
    *,
    severity: Literal["warning", "error", "critical"] = "error",
) -> Callable[[_CheckMethod], _CheckMethod]:
    """Declare a configuration rule on an instance method that returns a boolean.

    The rule passes when the method returns True. Config subclasses inherit rules
    and can replace a rule by declaring a method of the same name.

    Args:
        field: Field label to include in a failure report.
        message: Explanation to report when the rule fails.
        severity: Failure level evaluated by the configuration's validation policy.
    """
    result = _ValidationResult(field, message, _ValidationSeverity(severity))

    def decorate(method: _CheckMethod) -> _CheckMethod:
        setattr(method, "_config_check", result)
        return method

    return decorate


class ConfigValidationError(Exception):
    """Base exception for configuration validation errors."""

    def __init__(
        self, message: str, results: list[_ValidationResult], config_class: str = ""
    ):
        """
        Initialize a ConfigValidationError.

        Args:
            message (str): Summary message for the validation failure.
            results: Detailed list of validation results.
            config_class (str): Name of the configuration class being validated.
        """
        self.message = message
        self.results = results
        self.config_class = config_class

        # Group results by severity
        self.errors = [r for r in results if r.severity == _ValidationSeverity.ERROR]
        self.warnings = [
            r for r in results if r.severity == _ValidationSeverity.WARNING
        ]
        self.criticals = [
            r for r in results if r.severity == _ValidationSeverity.CRITICAL
        ]

        # Build detailed message
        detailed_message = f"{message} in {config_class}:\n"
        for r in results:
            detailed_message += f"  - {str(r)}\n"

        super().__init__(detailed_message)


class ConfigValidationWarning(Warning):
    """Warning for configuration validation issues that don't block execution."""

    def __init__(
        self, message: str, results: list[_ValidationResult], config_class: str = ""
    ):
        """
        Initialize a ConfigValidationWarning.

        Args:
            message (str): Summary message for the validation issues.
            results: Detailed list of validation results.
            config_class (str): Name of the configuration class being validated.
        """
        self.message = message
        self.results = results
        self.config_class = config_class

        # Group results by severity
        self.errors: list[_ValidationResult] = []
        self.warnings = [
            r for r in results if r.severity == _ValidationSeverity.WARNING
        ]

        # Build detailed message
        detailed_message = f"{message} in {config_class}:\n"
        for r in results:
            detailed_message += f"  - {str(r)}\n"

        super().__init__(detailed_message)


class ValidationPolicy:
    """
    Policy that determines when to raise an exception on validation failures.

    The validation policy determines how to handle errors and warnings during validation:

    - If `ignore_warnings` is True: warnings are logged as ConfigValidationWarning (logged but don't block execution)
    - If `ignore_warnings` is False: warnings are treated as errors (`ConfigValidationError`, blocking execution)

    - If `ignore_errors` is True: errors are completely ignored
    - If `ignore_errors` is False: errors raise `ConfigValidationError` (blocking execution)

    Critical errors (CRITICAL) always raise `ConfigValidationError`, regardless of the policy settings.
    """

    def __init__(
        self,
        ignore_warnings: bool = True,
        ignore_errors: bool = False,
    ):
        """
        Initialize the ValidationPolicy.

        Args:
            ignore_warnings (bool): If True, warnings are ignored.
            ignore_errors (bool): If True, errors are ignored.
        """
        self.ignore_warnings = ignore_warnings
        self.ignore_errors = ignore_errors

    def should_raise(
        self, results: list[_ValidationResult]
    ) -> Literal["error", "warning"] | None:
        """
        Determine what kind of exception should be raised based on validation results and policy.

        Args:
            results: List of validation results.

        Returns:
            Literal["error", "warning"] | None:
                - "error" if a ConfigValidationError should be raised
                - "warning" if a ConfigValidationWarning should be raised
                - None if no exception should be raised
        """
        has_criticals = any(r.severity == _ValidationSeverity.CRITICAL for r in results)
        has_errors = any(r.severity == _ValidationSeverity.ERROR for r in results)
        has_warnings = any(r.severity == _ValidationSeverity.WARNING for r in results)

        # Always raise error on critical failures
        if has_criticals:
            return "error"

        # Raise error on errors if not set to ignore them
        if has_errors and not self.ignore_errors:
            return "error"

        # If there are warnings and we're not ignoring them, treat them as errors
        if has_warnings and not self.ignore_warnings:
            return "error"

        # Raise warning if there are warnings
        if has_warnings:
            return "warning"

        return None
