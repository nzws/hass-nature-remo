"""Errors raised by the Nature API client."""

from datetime import datetime


class NatureRemoError(Exception):
    """Base class of all client errors."""


class AuthError(NatureRemoError):
    """The access token was rejected."""


class ApiError(NatureRemoError):
    """The API answered with an error status or an unusable body."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class RequestRejectedError(ApiError):
    """The API refused this particular request. The service itself is reachable."""


class ConnectionFailedError(NatureRemoError):
    """The API could not be reached."""


class RateLimitError(NatureRemoError):
    """The request limit is exhausted, or would be by this request."""

    def __init__(self, reset_at: datetime | None) -> None:
        super().__init__("rate limit reached")
        self.reset_at = reset_at
