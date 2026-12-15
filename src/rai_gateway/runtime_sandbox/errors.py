"""Runtime sandbox module errors."""

from __future__ import annotations


class SandboxError(Exception):
    status_code = 400
    error_code = "SANDBOX_ERROR"

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class SandboxNotFoundError(SandboxError):
    status_code = 404
    error_code = "NOT_FOUND"


class SandboxConflictError(SandboxError):
    status_code = 409
    error_code = "CONFLICT"


class SandboxDeniedError(SandboxError):
    status_code = 403
    error_code = "DENIED"
