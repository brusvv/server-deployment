"""Resource ownership contracts and ledger primitives.

The ledger records provenance; it does not replace live resource inspection.
"""
from .schema import OwnershipError, validate_ledger

__all__ = ["OwnershipError", "validate_ledger"]
