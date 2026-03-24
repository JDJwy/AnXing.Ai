from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path


def test_repo_root_does_not_shadow_docker_sdk() -> None:
    spec = find_spec("docker")
    errors_spec = find_spec("docker.errors")

    assert spec is not None
    assert spec.origin is not None
    assert errors_spec is not None
    assert errors_spec.origin is not None
    assert Path(spec.origin).name == "__init__.py"
    assert "site-packages/docker/__init__.py" in spec.origin
    assert "site-packages/docker/errors.py" in errors_spec.origin
