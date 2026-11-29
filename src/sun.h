#pragma once
// Sonnenauf-/-untergang nach dem Almanac-Algorithmus (US Naval Observatory / Ed Williams).
// Genauigkeit ca. +-1-2 Minuten, voellig ausreichend fuer Rolllaeden.
#include <math.h>
#include <time.h>

namespace sun {

// Zenitwinkel
static const double ZENITH_OFFICIAL = 90.833;  // Sonnenauf-/-untergang
static const double ZENITH_CIVIL    = 96.0;    // buergerliche Daemmerung

static inline double deg2rad(double d) { return d * M_PI / 180.0; }
static inline double rad2deg(double r) { return r * 180.0 / M_PI; }
static inline double norm(double v, double max) {
  while (v < 0) v += max;
  while (v >= max) v -= max;
  return v;
}

static inline int dayOfYear(int y, int m, int d) {
  static const int cum[] = {0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334};
  int n = cum[m - 1] + d;
  bool leap = (y % 4 == 0 && y % 100 != 0) || (y % 400 == 0);
  if (leap && m > 2) n++;
  return n;
}

// Liefert Uhrzeit in UTC-Stunden (0..24) oder -1, wenn das Ereignis an dem Tag nicht stattfindet.
static inline double utcHours(int y, int m, int d, double lat, double lon, bool rising, double zenith) {
  int N = dayOfYear(y, m, d);
  double lngHour = lon / 15.0;
  double t = N + ((rising ? 6.0 : 18.0) - lngHour) / 24.0;
  double M = 0.9856 * t - 3.289;
  double L = norm(M + 1.916 * sin(deg2rad(M)) + 0.020 * sin(deg2rad(2 * M)) + 282.634, 360.0);
  double RA = norm(rad2deg(atan(0.91764 * tan(deg2rad(L)))), 360.0);
  double Lq = floor(L / 90.0) * 90.0;
  double RAq = floor(RA / 90.0) * 90.0;
  RA = (RA + (Lq - RAq)) / 15.0;
  double sinDec = 0.39782 * sin(deg2rad(L));
  double cosDec = cos(asin(sinDec));
  double cosH = (cos(deg2rad(zenith)) - sinDec * sin(deg2rad(lat))) / (cosDec * cos(deg2rad(lat)));
  if (cosH > 1 || cosH < -1) return -1;
  double H = rising ? 360.0 - rad2deg(acos(cosH)) : rad2deg(acos(cosH));
  H /= 15.0;
  double T = H + RA - 0.06571 * t - 6.622;
  return norm(T - lngHour, 24.0);
}

// Tage seit 1970-01-01 fuer ein Kalenderdatum (Howard Hinnant).
static inline long daysFromCivil(int y, unsigned m, unsigned d) {
  y -= m <= 2;
  const long era = (y >= 0 ? y : y - 399) / 400;
  const unsigned yoe = (unsigned)(y - era * 400);
  const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return era * 146097 + (long)doe - 719468;
}

// Liefert die Ortszeit (Minuten seit Mitternacht) des Ereignisses am lokalen Datum y-m-d,
// oder -1. Nutzt die eingestellte Zeitzone (TZ) inkl. Sommerzeit.
static inline int localMinutes(int y, int m, int d, double lat, double lon, bool rising, double zenith) {
  double h = utcHours(y, m, d, lat, lon, rising, zenith);
  if (h < 0) return -1;
  time_t t = (time_t)daysFromCivil(y, m, d) * 86400 + (time_t)lround(h * 3600.0);
  struct tm lt;
  localtime_r(&t, &lt);
  // Bei Ost-/Westverschiebung kann das UTC-Ergebnis auf den Vor-/Folgetag fallen
  int mins = lt.tm_hour * 60 + lt.tm_min;
  if (lt.tm_mday != d) {
    // Tagesgrenze ueberschritten: sinnvoll in 0..1439 zurueckklappen
    mins = ((mins % 1440) + 1440) % 1440;
  }
  return mins;
}

}  // namespace sun
