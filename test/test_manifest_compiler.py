"""Compilation of manifest data into the orchestrator's own specs."""

from copy import deepcopy
from typing import Any

import pytest

from PyOrchestrate import ConfigMapRef, ConfigMapSpec, RouteSpec, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.utilities.validation import check
from PyOrchestrate.core.workloads.config_map import (
    PreparedConfigMap,
    prepare_config_map,
)
from PyOrchestrate.core.workloads.spec import prepare_spec
from PyOrchestrate.manifest.compiler import CommandsConfig, compile_manifest
from PyOrchestrate.manifest.yaml_loader import ManifestError

SENTINEL = "sentinel-value"


class ReportWorker(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        suffix: str = "summarized"
        timeout: float = 1.0
        checked: str = "ok"
        raising: str = "ok"

        @check("raising", "could not check value")
        def check_raising(self) -> bool:
            if self.raising != "ok":
                raise ValueError(f"cannot use {self.raising}")
            return True

        @check("checked", f"cannot use {SENTINEL}")
        def check_value(self) -> bool:
            return self.checked == "ok"

    config: Config

    def execute(self):
        super().execute()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} {self.config.suffix}"

    @capability(description="Delete a report", side_effects=True)
    def delete(self, title: str) -> str:
        return title


AGENTS = {"ReportWorker": ReportWorker}

DOCUMENT: dict[str, Any] = {
    "version": 1,
    "orchestrator": {"maxWorkers": 2},
    "configMaps": {"report-settings": {"suffix": "summarized"}},
    "deployments": {
        "report-workers": {
            "agent": "ReportWorker",
            "replicas": 2,
            "configRefs": {"suffix": {"configMap": "report-settings"}},
        }
    },
    "services": {"reports": {"workload": "report-workers"}},
    "gateway": {
        "port": 8001,
        "routes": [
            {"path": "/reports", "service": "reports", "capabilities": ["summarize"]}
        ],
    },
}
MISSING = object()
WORKERS = ("deployments", "report-workers")


def changed(*path_and_value: Any) -> dict[str, Any]:
    """Copy the document with one value set, or removed when MISSING."""
    *path, last, value = path_and_value
    document = deepcopy(DOCUMENT)
    target: Any = document
    for step in path:
        target = target[step]
    if value is MISSING:
        del target[last]
    else:
        target[last] = value
    return document


def bound(field: str, value: Any) -> dict[str, Any]:
    """The document with ``field`` of the Config bound to ``value``."""
    document = changed("configMaps", "report-settings", {"value": value})
    document["deployments"]["report-workers"]["configRefs"] = {
        field: {"configMap": "report-settings", "key": "value"}
    }
    return document


def inline(field: str, value: Any) -> dict[str, Any]:
    """The document with ``field`` of the Config set in the Deployment."""
    document = changed(*WORKERS, "config", {field: value})
    del document["deployments"]["report-workers"]["configRefs"]
    return document


def published(key: str, value: Any) -> dict[str, PreparedConfigMap]:
    name = "report-settings"
    return {name: prepare_config_map(ConfigMapSpec(name, {key: value}))}


def error_of(document: Any) -> str:
    with pytest.raises(ManifestError) as caught:
        compile_manifest(document, AGENTS)
    return str(caught.value)


def test_compiles_report_resources():
    manifest = compile_manifest(DOCUMENT, AGENTS)

    (deployment,) = manifest.deployments
    assert deployment.name == "report-workers"
    assert deployment.replicas == 2
    assert deployment.template.agent_class is ReportWorker
    assert deployment.template.config_refs == {
        "suffix": ConfigMapRef("report-settings", "suffix")
    }
    assert manifest.max_workers == 2
    assert manifest.config_maps == (
        ConfigMapSpec("report-settings", {"suffix": "summarized"}),
    )
    assert manifest.services == (ServiceSpec("reports", "report-workers"),)
    assert manifest.gateway is not None
    assert (manifest.gateway.host, manifest.gateway.port) == ("127.0.0.1", 8001)
    assert manifest.gateway.routes == (
        RouteSpec(service="reports", path="/reports", capabilities=("summarize",)),
    )


def test_optional_sections_have_defaults():
    manifest = compile_manifest(
        {
            "version": 1,
            "deployments": {"app": {"agent": "ReportWorker", "replicas": 0}},
        },
        AGENTS,
    )

    assert manifest.config_maps == manifest.services == ()
    assert manifest.gateway is None
    assert manifest.max_workers == 5
    assert (
        compile_manifest(changed("gateway", "port", MISSING), AGENTS).gateway
        == compile_manifest(DOCUMENT, AGENTS).gateway
    )


ROUTE = ("gateway", "routes", 0)
OTHER = {"agent": "ReportWorker", "replicas": 0}


@pytest.mark.parametrize(
    ("document", "where"),
    [
        ([], "manifest"),
        (changed("version", True), "version"),
        (changed("version", 2), "version"),
        (changed("version", MISSING), "version"),
        (changed("jobs", None), "jobs"),
        (changed("jobs", {" job": {"agent": "ReportWorker"}}), "jobs. job"),
        (changed("deployments", {}), "deployments"),
        (changed("deployments", None), "deployments"),
        (changed("configMaps", None), "configMaps"),
        (changed("deployments", " app", OTHER), "deployments"),
        (changed(*WORKERS, "replicas", True), "deployments.report-workers.replicas"),
        (changed(*WORKERS, "replicas", -1), "deployments.report-workers.replicas"),
        (changed(*WORKERS, "replicas", MISSING), "deployments.report-workers.replicas"),
        (changed(*WORKERS, "image", "x"), "deployments.report-workers.image"),
        (
            changed(*WORKERS, "agent", "untrusted.module:Worker"),
            "deployments.report-workers.agent",
        ),
        (changed(*WORKERS, "agent", ["a"]), "deployments.report-workers.agent"),
        (
            changed(
                "deployments",
                "second",
                {**OTHER, "configRefs": {"suffix": {"configMap": "absent"}}},
            ),
            "deployments.second",
        ),
        (
            changed(*WORKERS, "configRefs", {"suffix": "report-settings"}),
            "deployments.report-workers.configRefs.suffix",
        ),
        (
            changed(*WORKERS, "configRefs", {"suffix": {"key": "suffix"}}),
            "deployments.report-workers.configRefs.suffix.configMap",
        ),
        (
            changed(*WORKERS, "config", {"suffix": "x"}),
            "deployments.report-workers.configRefs.suffix",
        ),
        (changed(*WORKERS, "config", None), "deployments.report-workers.config"),
        (inline("absent", SENTINEL), "config.absent"),
        (inline("_private", SENTINEL), "_private"),
        (inline("suffix", 5), "config.suffix"),
        (inline("timeout", SENTINEL), "config.timeout"),
        (inline("timeout", float("inf")), "deployments.report-workers.config"),
        (inline("checked", SENTINEL), "checked"),
        (inline("raising", SENTINEL), "deployments.report-workers"),
        (bound("absent", "x"), "deployments.report-workers"),
        (bound("suffix", 5), "deployments.report-workers"),
        (bound("timeout", SENTINEL), "deployments.report-workers"),
        (bound("suffix", float("inf")), "configMaps.report-settings"),
        (changed("services", "reports", "workload", "absent"), "services.reports"),
        (changed("gateway", "port", 70000), "gateway.port"),
        (changed("gateway", "port", True), "gateway.port"),
        (changed("gateway", "host", "0.0.0.0"), "gateway.host"),
        (changed("gateway", "routes", []), "gateway.routes"),
        (changed("gateway", "routes", DOCUMENT["gateway"]["routes"] * 2), "routes[1]"),
        (changed(*ROUTE, "path", "reports"), "gateway.routes[0]"),
        (changed(*ROUTE, "path", 5), "gateway.routes[0].path"),
        (changed(*ROUTE, "service", "absent"), "gateway.routes[0].service"),
        (changed(*ROUTE, "service", ["a"]), "gateway.routes[0].service"),
        (changed(*ROUTE, "capabilities", []), "gateway.routes[0]"),
        (changed(*ROUTE, "capabilities", "summarize"), "routes[0].capabilities"),
        (changed(*ROUTE, "capabilities", ["absent"]), "routes[0].capabilities"),
        (changed(*ROUTE, "capabilities", ["delete"]), "routes[0].capabilities"),
        (changed(*ROUTE, "capabilities", [["a"]]), "routes[0].capabilities"),
    ],
)
def test_rejects_invalid_resources(document, where):
    message = error_of(document)

    assert where in message
    assert SENTINEL not in message


def test_inline_config_sets_the_fields_of_one_deployment():
    document = changed(*WORKERS, "config", {"timeout": 5.0, "checked": "ok"})
    document["deployments"]["second"] = OTHER

    first, second = compile_manifest(document, AGENTS).deployments

    assert isinstance(first.template.config, ReportWorker.Config)
    assert first.template.config.timeout == 5.0
    prepared = prepare_spec(first, config_maps=published("suffix", "shared"))
    config, _ = prepared.revision(1).copy_inputs()
    assert isinstance(config, ReportWorker.Config)
    assert (config.timeout, config.suffix) == (5.0, "shared")
    assert second.template.config is None
    assert ReportWorker.Config.timeout == 1.0


def test_config_ref_key_defaults_to_the_field():
    document = changed("configMaps", "report-settings", {"suffix": "a", "other": "b"})

    def key() -> str:
        (deployment,) = compile_manifest(document, AGENTS).deployments
        assert deployment.template.config_refs is not None
        return deployment.template.config_refs["suffix"].key

    assert key() == "suffix"
    refs = document["deployments"]["report-workers"]["configRefs"]
    refs["suffix"]["key"] = "other"
    assert key() == "other"


def test_rejects_replicas_over_capacity():
    document = changed("orchestrator", MISSING)
    document["deployments"]["report-workers"]["replicas"] = 4
    document["deployments"]["second"] = {**OTHER, "replicas": 4}

    message = error_of(document)
    assert "8" in message and "5" in message and "orchestrator.maxWorkers" in message

    document["orchestrator"] = {"maxWorkers": 8}
    assert compile_manifest(document, AGENTS).max_workers == 8


@pytest.mark.parametrize("value", [0, True, "2", None])
def test_rejects_invalid_max_workers(value):
    message = error_of(changed("orchestrator", "maxWorkers", value))

    assert "orchestrator.maxWorkers" in message


def test_integer_for_float_suggests_decimal():
    message = error_of(bound("timeout", 5))

    assert "timeout" in message and "decimal" in message
    assert "decimal" not in error_of(bound("suffix", 5))
    compile_manifest(bound("timeout", 5.0), AGENTS)
    assert "decimal" in error_of(inline("timeout", 5))


@pytest.mark.parametrize("field", ["checked", "raising"])
def test_config_validator_message_is_redacted(field):
    message = error_of(bound(field, SENTINEL))

    assert "deployments.report-workers" in message
    assert SENTINEL not in message
    if field == "checked":
        assert "checked" in message


def test_command_interface_is_off_unless_the_manifest_asks_for_it():
    assert compile_manifest(DOCUMENT, AGENTS).commands is None

    for value, expected in (
        ({}, CommandsConfig(5555, "production")),
        ({"port": 6000}, CommandsConfig(6000, "production")),
        ({"allow": "development"}, CommandsConfig(5555, "development")),
        ({"allow": "Development"}, CommandsConfig(5555, "development")),
        ({"allow": {"mcp": "Monitoring"}}, CommandsConfig(5555, {"mcp": "monitoring"})),
    ):
        document = changed("orchestrator", "commands", value)
        assert compile_manifest(document, AGENTS).commands == expected


@pytest.mark.parametrize(
    "allow, permissions, described",
    [
        ("monitoring", "monitoring", "monitoring"),
        # Without `cli` the orchestrator would allow it everything: a manifest does not.
        (
            {"console": "development"},
            {"cli": "production", "console": "development"},
            "console: development",
        ),
        (
            {"mcp": "production", "cli": "development"},
            {"cli": "development", "mcp": "production"},
            "cli: development, mcp: production",
        ),
    ],
)
def test_what_a_manifest_allows_to_each_client(allow, permissions, described):
    document = changed("orchestrator", "commands", {"allow": allow})
    commands = compile_manifest(document, AGENTS).commands
    assert commands.allow == allow
    assert commands.permissions() == permissions
    assert commands.described() == described


@pytest.mark.parametrize(
    ("value", "where"),
    [
        (None, "orchestrator.commands"),
        ({"port": 0}, "orchestrator.commands.port"),
        ({"port": 65536}, "orchestrator.commands.port"),
        ({"port": True}, "orchestrator.commands.port"),
        ({"allow": "everything"}, "orchestrator.commands.allow"),
        ({"allow": ["ps"]}, "orchestrator.commands.allow"),
        ({"allow": {}}, "orchestrator.commands.allow: names no client"),
        ({"allow": {"web": "production"}}, "orchestrator.commands.allow.web"),
        ({"allow": {"mcp": "everything"}}, "orchestrator.commands.allow.mcp"),
        ({"allow": {"mcp": ["ps"]}}, "orchestrator.commands.allow.mcp"),
        ({"allow": {"mcp": None}}, "orchestrator.commands.allow.mcp"),
        ({"host": "0.0.0.0"}, "orchestrator.commands.host"),
    ],
)
def test_rejects_invalid_commands(value, where):
    assert where in error_of(changed("orchestrator", "commands", value))


@pytest.mark.parametrize(
    ("value", "where"),
    [
        (None, "orchestrator.logger"),
        ({"level": "LOUD"}, "orchestrator.logger.level"),
        ({"level": 10}, "orchestrator.logger.level"),
        ({"filename": ""}, "orchestrator.logger.filename"),
        ({"path": "/tmp"}, "orchestrator.logger.path"),
    ],
)
def test_rejects_invalid_logger(value, where):
    assert where in error_of(changed("orchestrator", "logger", value))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"level": "WARNING"}, LoggerConfig(level="WARNING")),
        ({"filename": "main"}, LoggerConfig(filename="main")),
    ],
)
def test_logger_of_the_orchestrator(value, expected):
    document = changed("orchestrator", "logger", value)
    assert compile_manifest(document, AGENTS).logger == expected


@pytest.mark.parametrize(
    ("value", "where"),
    [
        (None, "orchestrator.logs"),
        ({"collectLevel": "LOUD"}, "orchestrator.logs.collectLevel"),
        ({"collectLevel": 10}, "orchestrator.logs.collectLevel"),
        ({"level": "INFO"}, "orchestrator.logs.level"),
    ],
)
def test_rejects_invalid_logs(value, where):
    assert where in error_of(changed("orchestrator", "logs", value))


def test_level_of_the_logs_collected():
    document = changed("orchestrator", "logs", {"collectLevel": "INFO"})
    assert compile_manifest(document, AGENTS).logs_collect_level == "INFO"


JOBS_ONLY: dict[str, Any] = {
    "version": 1,
    "jobs": {"report": {"agent": "ReportWorker"}},
}


def only_job(**fields: Any) -> dict[str, Any]:
    """A document with one Job and nothing else."""
    return {"version": 1, "jobs": {"report": {"agent": "ReportWorker", **fields}}}


def test_a_job_has_defaults():
    manifest = compile_manifest(JOBS_ONLY, AGENTS)

    (job,) = manifest.jobs
    assert (job.name, job.max_attempts, job.start) == ("report", 1, "auto")
    assert job.template.agent_class is ReportWorker
    assert job.template.config is None
    assert manifest.deployments == ()
    assert compile_manifest(DOCUMENT, AGENTS).jobs == ()


def test_a_job_takes_settings_and_references():
    document = only_job(
        config={"timeout": 5.0},
        configRefs={"suffix": {"configMap": "report-settings"}},
        maxAttempts=3,
        start="manual",
    )
    document["configMaps"] = {"report-settings": {"suffix": "shared"}}

    (job,) = compile_manifest(document, AGENTS).jobs

    assert (job.max_attempts, job.start) == (3, "manual")
    assert isinstance(job.template.config, ReportWorker.Config)
    assert job.template.config.timeout == 5.0
    refs = {"suffix": ConfigMapRef("report-settings", "suffix")}
    assert job.template.config_refs == refs


@pytest.mark.parametrize(
    ("job", "message"),
    [
        ({}, "jobs.report.agent: required field is missing"),
        ({"agent": "ReportWorker", "replicas": 1}, "jobs.report.replicas: unknown"),
        ({"agent": "Absent"}, "jobs.report.agent: unknown agent 'Absent'"),
        *(
            (
                {"agent": "ReportWorker", "maxAttempts": value},
                "jobs.report.maxAttempts: must be an integer >= 1",
            )
            for value in (0, True, "2", None)
        ),
        *(
            (
                {"agent": "ReportWorker", "start": value},
                "jobs.report.start: must be auto or manual",
            )
            for value in ("later", None, True, ["auto"])
        ),
        (
            {"agent": "ReportWorker", "configRefs": {"suffix": {"configMap": "gone"}}},
            "jobs.report: ",
        ),
        (
            {"agent": "ReportWorker", "config": {"raising": SENTINEL}},
            "jobs.report: ",
        ),
    ],
)
def test_rejects_invalid_jobs(job, message):
    error = error_of({"version": 1, "jobs": {"report": job}})

    assert error.startswith(message)
    assert SENTINEL not in error


def test_a_name_is_of_a_deployment_or_of_a_job():
    document = {**JOBS_ONLY, "deployments": {"report": OTHER}}

    assert error_of(document) == "jobs.report: a Deployment has this name"


@pytest.mark.parametrize(
    "sections", [{}, {"jobs": {}}, {"deployments": {}}, {"deployments": {}, "jobs": {}}]
)
def test_something_to_run_is_required(sections):
    assert error_of({"version": 1, **sections}) == (
        "deployments: at least one Deployment or Job is required"
    )


def test_jobs_need_a_slot_that_the_replicas_leave_free():
    document = {**DOCUMENT, **JOBS_ONLY}

    assert error_of(document) == (
        "jobs: the replicas take all the worker slots (2), so no Job could start"
    )
    document["orchestrator"] = {"maxWorkers": 3}
    assert len(compile_manifest(document, AGENTS).jobs) == 1


def test_a_service_cannot_point_at_a_job():
    document = {**JOBS_ONLY, "services": {"reports": {"workload": "report"}}}

    assert "no Deployment named 'report'" in error_of(document)
