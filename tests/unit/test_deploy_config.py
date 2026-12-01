"""The deployment config (infra/k8s, infra/terraform) agrees with the application.

pydantic-settings ignores unknown environment variables, so a misspelled key in a
ConfigMap would be silently dropped. These tests catch that, a missing secret, and
version drift between the package, the API, and the deployed image.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from app import __version__
from app.core.config import Settings
from tests.conftest import make_settings

ROOT = Path(__file__).resolve().parents[2]
K8S = ROOT / "infra/k8s"
CONFIG_FILES = sorted(K8S.rglob("config.env"))
PREFIX = "SNIPVAULT_"


def env_file(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if line.strip() and not line.startswith("#"))
    return {key.strip(): value.strip() for key, value in pairs}


def field_name(env_key: str) -> str:
    return env_key.removeprefix(PREFIX).lower()


def test_config_files_exist() -> None:
    assert {p.relative_to(K8S).as_posix() for p in CONFIG_FILES} == {
        "base/config.env",
        "overlays/production/config.env",
    }


def test_every_configmap_key_is_a_setting() -> None:
    for path in CONFIG_FILES:
        for key in env_file(path):
            assert key.startswith(PREFIX), f"{path}: {key}"
            assert field_name(key) in Settings.model_fields, f"{path}: unknown setting {key}"


def test_production_config_values_are_valid() -> None:
    merged = env_file(K8S / "base/config.env") | env_file(K8S / "overlays/production/config.env")

    settings = make_settings(**{field_name(key): value for key, value in merged.items()})

    assert settings.environment == "prod"
    assert settings.log_json is True


def test_terraform_secret_provides_exactly_the_required_settings() -> None:
    app_tf = (ROOT / "infra/terraform/app.tf").read_text(encoding="utf-8")
    secret_keys = set(re.findall(r"^\s+(SNIPVAULT_[A-Z_]+)\s+=", app_tf, flags=re.MULTILINE))
    required = {name for name, field in Settings.model_fields.items() if field.is_required()}

    assert {field_name(key) for key in secret_keys} == required


def test_worker_metrics_port_matches_the_manifest() -> None:
    port = env_file(K8S / "base/config.env")["SNIPVAULT_WORKER_METRICS_PORT"]
    worker = (K8S / "base/worker.yaml").read_text(encoding="utf-8")

    assert f"containerPort: {port}" in worker
    assert f'prometheus.io/port: "{port}"' in worker


def test_versions_agree() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    tags = {
        match
        for path in K8S.rglob("kustomization.yaml")
        for match in re.findall(r"newTag:\s*(\S+)", path.read_text(encoding="utf-8"))
    }

    assert pyproject["project"]["version"] == __version__
    assert tags == {__version__}
