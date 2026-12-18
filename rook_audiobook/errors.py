class RookError(Exception):
    """Base error for governed failures."""


class ConfigurationError(RookError):
    """Project or profile configuration is invalid."""


class AuthorizationError(RookError):
    """Production authorization is missing, invalid, expired, or out of scope."""


class IntegrityError(RookError):
    """A source or derivative failed integrity verification."""


class ValidationError(RookError):
    """An output failed its technical profile."""
