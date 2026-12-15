from .amazon import Amazon
from .base import Product, Store, StoreBlocked, StoreUnavailable, looks_like_phone
from .phones7 import Phones7
from .feeds import Noon
from .jumia import Jumia
from .btech import BTech
from .dream2000 import Dream2000

STORE_LABELS = {"amazon": "Amazon.eg", "jumia": "Jumia", "noon": "Noon", "btech": "B.TECH",
                "dream2000": "Dream 2000"}

__all__ = ["BTech", "Dream2000", "Phones7", "Amazon", "Jumia", "Noon", "Product", "Store", "StoreBlocked", "StoreUnavailable",
           "STORE_LABELS", "looks_like_phone"]
