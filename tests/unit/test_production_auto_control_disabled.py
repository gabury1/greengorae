from pathlib import Path

from app.common.config import Settings


COMPOSE_PATH = Path(__file__).resolve().parents[2] / "compose.prod.yaml"
MAIN_PATH = Path(__file__).resolve().parents[2] / "app" / "main.py"
CONTAINER_PATH = Path(__file__).resolve().parents[2] / "app" / "common" / "container.py"


def _compose_environment_value(name: str) -> str | None:
    prefix = f"{name}:"
    for raw_line in COMPOSE_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith(prefix):
            value = line.removeprefix(prefix).split("#", 1)[0].strip()
            return value.strip("\"'")
    return None


def test_production_auto_control_has_both_startup_gates_disabled() -> None:
    assert _compose_environment_value("TEMPIO_CONTROL_STORE_ALLOWLIST") == ""
    assert _compose_environment_value("TEMPIO_RULE_CONTROL_ENABLED") == "false"


def test_current_runtime_accepts_the_forward_compatible_kill_switch(monkeypatch) -> None:
    monkeypatch.setenv("TEMPIO_CONTROL_STORE_ALLOWLIST", "")
    monkeypatch.setenv("TEMPIO_RULE_CONTROL_ENABLED", "false")

    settings = Settings()
    assert settings.control_store_allowlist_ids == []
    assert settings.rule_control_enabled is False


def test_application_startup_cannot_launch_the_auto_control_scheduler() -> None:
    main_source = MAIN_PATH.read_text(encoding="utf-8")

    assert "control_scheduler.run(" not in main_source


def test_application_container_does_not_construct_or_expose_a_scheduler() -> None:
    container_source = CONTAINER_PATH.read_text(encoding="utf-8")

    assert "ControlScheduler" not in container_source
    assert "ScheduledAutoControlUsecase" not in container_source
    assert "RuleAutoControlUsecase" not in container_source
    assert "control_scheduler" not in container_source
    assert "scheduled_auto_control_usecase" not in container_source
