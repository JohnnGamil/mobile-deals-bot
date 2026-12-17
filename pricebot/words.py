"""Egyptian Arabic counting: دقيقة، دقيقتين، 3 دقايق، 11 دقيقة (and the same for ساعة and يوم)."""

_UNITS = {"m": ("دقيقة", "دقيقتين", "دقايق"), "h": ("ساعة", "ساعتين", "ساعات"), "d": ("يوم", "يومين", "أيام")}


def count(n: int | float, unit: str) -> str:
    n = int(round(n))
    one, two, few = _UNITS[unit]
    return one if n <= 1 else two if n == 2 else f"{n} {few}" if n <= 10 else f"{n} {one}"


def ago(seconds: float) -> str:
    """'دقيقتين', '5 ساعات', 'يومين'."""
    s = max(60, int(seconds))
    return count(s // 60, "m") if s < 3600 else count(round(s / 3600), "h") if s < 86400 else count(round(s / 86400), "d")
