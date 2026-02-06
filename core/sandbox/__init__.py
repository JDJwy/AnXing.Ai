from __future__ import annotations

from app.config import Config

from .runtime import AbstractRuntime


class SandboxInitializationError(RuntimeError):
    def __init__(self, message: str, details: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


_RUNTIME: AbstractRuntime | None = None


def get_runtime() -> AbstractRuntime:
    global _RUNTIME
    if _RUNTIME is None:
        backend = (Config.get("specter_runtime_backend") or "docker").lower()
        if backend == "docker":
            from .docker_runtime import DockerRuntime

            _RUNTIME = DockerRuntime()
        else:
            raise SandboxInitializationError(
                f"Unsupported runtime backend: {backend}",
                "Set SPECTER_RUNTIME_BACKEND to 'docker' or install a supported runtime.",
            )
    return _RUNTIME


def cleanup_runtime() -> None:
    global _RUNTIME
    if _RUNTIME is None:
        return
    try:
        _RUNTIME.cleanup()
    except Exception:
        pass
    _RUNTIME = None


__all__ = ["SandboxInitializationError", "get_runtime", "cleanup_runtime"]
