"""Exceptions for the Gree ducted protocol."""


class GreeError(Exception):
    """Base exception for the integration."""


class GreeCommandVerificationError(GreeError):
    """An acknowledged command did not produce the requested controller state."""


class GreeCommunicationError(GreeError):
    """A network-level request failure."""


class GreeTimeoutError(GreeCommunicationError):
    """The controller did not respond before the timeout."""


class GreeEncryptionError(GreeError):
    """A packet could not be encrypted or decrypted."""


class GreeProtocolError(GreeError):
    """A packet did not conform to the expected protocol."""


class GreeResponseAlignmentError(GreeProtocolError):
    """Returned columns cannot be safely aligned with their values."""
