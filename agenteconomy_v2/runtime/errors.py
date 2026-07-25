class RuntimeAssemblyError(ValueError):
    """Raised when validated configuration cannot assemble a runtime plan."""


class RuntimeExecutionError(RuntimeError):
    """Raised when routed step output violates the runtime contract."""
