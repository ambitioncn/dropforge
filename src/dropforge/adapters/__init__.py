from .base import Adapter, AdapterBlocked, AdapterError, AdapterVisible
from .fallback import BlockedFallbackAdapter
from .openclaw_browser import (
    OpenClawBrowserAdapter,
    OpenClawBrowserClient,
    OpenClawVisibleCatalogAdapter,
)
from .shopify import ShopifyAdapter
from .sfcc import SalesforceCommerceCloudCategoryAdapter

__all__ = [
    "Adapter",
    "AdapterBlocked",
    "AdapterError",
    "AdapterVisible",
    "BlockedFallbackAdapter",
    "OpenClawBrowserAdapter",
    "OpenClawBrowserClient",
    "OpenClawVisibleCatalogAdapter",
    "ShopifyAdapter",
    "SalesforceCommerceCloudCategoryAdapter",
]
