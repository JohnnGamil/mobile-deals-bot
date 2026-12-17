from .amazon import Amazon
from .base import Product, Store, StoreBlocked, StoreUnavailable, looks_like_phone
from .phones7 import Phones7
from .feeds import Noon
from .jumia import Jumia
from .btech import BTech
from .dream2000 import Dream2000
from .vodafone import Vodafone
from .alsheikh import AlSheikh
from .mobilaty import Mobilaty
from .twob import TwoB
from .orange import Orange
from .raya import Raya
from .tradeline import Tradeline
from .xprs import Xprs
from .kimo import Kimo

STORE_LABELS = {"amazon": "Amazon.eg", "jumia": "Jumia", "noon": "Noon", "btech": "B.TECH",
                "dream2000": "Dream 2000", "vodafone": "Vodafone", "alsheikh": "Alsheikh",
                "mobilaty": "Mobilaty", "twob": "2B", "orange": "Orange",
                "raya": "Raya Shop", "tradeline": "Tradeline", "kimo": "Kimo Store", "xprs": "XPRS"}

__all__ = ["Xprs", "AlSheikh", "Orange", "Raya", "Tradeline", "Kimo", "Mobilaty", "TwoB", "Vodafone", "BTech", "Dream2000", "Phones7", "Amazon", "Jumia", "Noon", "Product", "Store", "StoreBlocked", "StoreUnavailable",
           "STORE_LABELS", "looks_like_phone"]
