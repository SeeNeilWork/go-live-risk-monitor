"""Errors a caller can fix by editing the snapshot."""


class SnapshotError(ValueError):
    """The snapshot is missing something or contradicts itself."""
