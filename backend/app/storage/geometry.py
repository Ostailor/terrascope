from statistics import fmean


def _longitude_extent(longitudes: list[float]) -> tuple[float, float, float]:
    """Return west, east and mean on the shortest arc enclosing all sites."""
    ordered = sorted(longitudes)
    # Cut the circle in its largest empty gap, including the gap across ±180°.
    gaps = [b - a for a, b in zip(ordered, ordered[1:])]
    gaps.append(ordered[0] + 360 - ordered[-1])
    cut = gaps.index(max(gaps))
    west, east = ordered[(cut + 1) % len(ordered)], ordered[cut]
    center = fmean(lon if lon >= west else lon + 360 for lon in ordered)
    return west, east, center if center <= 180 else center - 360
