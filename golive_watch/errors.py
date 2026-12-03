"""Errors a caller can fix by editing the snapshot."""


class SnapshotError(ValueError):
    """The snapshot is missing something or contradicts itself."""


class DeliveryError(RuntimeError):
    """The check ran, but one or more alerts could not be delivered."""
