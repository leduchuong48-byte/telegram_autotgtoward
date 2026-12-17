from __future__ import annotations

from forwarding.runtime import ForwardingRuntime


_runtime: ForwardingRuntime | None = None


def configure_forwarding_runtime(runtime: ForwardingRuntime) -> None:
    global _runtime
    _runtime = runtime


def get_forwarding_runtime() -> ForwardingRuntime:
    if _runtime is None:
        raise RuntimeError("forwarding runtime is not configured")
    return _runtime

