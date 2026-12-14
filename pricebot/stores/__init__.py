from .amazon import Amazon
from .base import Product, Store, StoreBlocked, StoreUnavailable, looks_like_phone
from .feeds import Noon
from .jumia import Jumia

STORE_LABELS = {"amazon": "Amazon.eg", "jumia": "Jumia", "noon": "Noon"}

__all__ = ["Amazon", "Jumia", "Noon", "Product", "Store", "StoreBlocked", "StoreUnavailable",
           "STORE_LABELS", "looks_like_phone"]
