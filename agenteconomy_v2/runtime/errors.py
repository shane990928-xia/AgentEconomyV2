class RuntimeAssemblyError(ValueError):
    """Raised when validated configuration cannot assemble a runtime plan."""


class RuntimeExecutionError(RuntimeError):
    """Raised when routed step output violates the runtime contract."""


class InvariantViolationError(RuntimeExecutionError):
    """Raised when a declared accounting identity does not hold for a month.

    A subclass of :class:`RuntimeExecutionError` so the existing fail-closed
    path applies unchanged: the step aborts before any replay write.
    """
