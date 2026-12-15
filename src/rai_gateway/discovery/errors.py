"""Discovery module errors."""

from __future__ import annotations


class DiscoveryError(Exception):
    status_code = 400
    error_code = "DISCOVERY_ERROR"

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class DiscoveryNotFoundError(DiscoveryError):
    status_code = 404
    error_code = "NOT_FOUND"


class DiscoveryConflictError(DiscoveryError):
    status_code = 409
    error_code = "CONFLICT"


class DiscoveryLimitError(DiscoveryError):
    status_code = 422
    error_code = "COVERAGE_LIMIT"
