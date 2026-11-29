"""Sonnenauf-/-untergang nach dem Almanac-Algorithmus (Port von src/sun.h, +-1-2 Minuten)."""
import math
import time

ZENITH_OFFICIAL = 90.833  # Sonnenauf-/-untergang
ZENITH_CIVIL = 96.0       # buergerliche Daemmerung


def _norm(v, mx):
    return v % mx


def _day_of_year(y, m, d):
    cum = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    n = cum[m - 1] + d
    leap = (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0)
    if leap and m > 2:
        n += 1
    return n


def utc_hours(y, m, d, lat, lon, rising, zenith):
    """UTC-Stunden (0..24) oder -1, wenn das Ereignis an dem Tag nicht stattfindet."""
    rad, deg = math.radians, math.degrees
    n = _day_of_year(y, m, d)
    lng_hour = lon / 15.0
    t = n + ((6.0 if rising else 18.0) - lng_hour) / 24.0
    M = 0.9856 * t - 3.289
    L = _norm(M + 1.916 * math.sin(rad(M)) + 0.020 * math.sin(rad(2 * M)) + 282.634, 360.0)
    RA = _norm(deg(math.atan(0.91764 * math.tan(rad(L)))), 360.0)
    RA = (RA + (math.floor(L / 90.0) * 90.0 - math.floor(RA / 90.0) * 90.0)) / 15.0
    sin_dec = 0.39782 * math.sin(rad(L))
    cos_dec = math.cos(math.asin(sin_dec))
    cos_h = (math.cos(rad(zenith)) - sin_dec * math.sin(rad(lat))) / (cos_dec * math.cos(rad(lat)))
    if cos_h > 1 or cos_h < -1:
        return -1
    H = (360.0 - deg(math.acos(cos_h))) if rising else deg(math.acos(cos_h))
    H /= 15.0
    T = H + RA - 0.06571 * t - 6.622
    return _norm(T - lng_hour, 24.0)


def _days_from_civil(y, m, d):
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def local_minutes(y, m, d, lat, lon, rising, zenith):
    """Ortszeit (Minuten seit Mitternacht, System-Zeitzone) des Ereignisses oder -1."""
    h = utc_hours(y, m, d, lat, lon, rising, zenith)
    if h < 0:
        return -1
    t = _days_from_civil(y, m, d) * 86400 + int(math.floor(h * 3600.0 + 0.5))
    lt = time.localtime(t)
    return (lt.tm_hour * 60 + lt.tm_min) % 1440
