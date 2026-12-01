from __future__ import annotations

from typing import Protocol

from ..models import DropTarget, Product


class AdapterError(RuntimeError):
    pass


class AdapterBlocked(AdapterError):
    pass


class AdapterVisible(AdapterError):
    """Storefront cards are visible, but inventory and variants are unverified."""


class Adapter(Protocol):
    def discover(self, target: DropTarget) -> list[Product]: ...
