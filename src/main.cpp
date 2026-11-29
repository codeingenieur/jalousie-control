// Rollladen-Steuerung fuer Nobily / Dooya 433,92 MHz Funkmotoren
// Hardware: ESP32 + CC1101 (433 MHz)
// Funktionen: Weboberflaeche, Code-Anlernen von der Original-Fernbedienung,
//             Zeitschaltuhr (feste Uhrzeit, Sonnenauf-/-untergang, Daemmerung +- Minuten)

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#include <ArduinoOTA.h>
#include <LittleFS.h>
#include <ArduinoJson.h>
#include <WiFiManager.h>
#include <ELECHOUSE_CC1101_SRC_DRV.h>
#include <soc/gpio_struct.h>
#include <vector>

#include "sun.h"
#include "web_ui.h"

#define FW_VERSION "1.0"

// ---------------- Pins (ESP32 DevKit <-> CC1101) ----------------
#define PIN_SCK  18
#define PIN_MISO 19
#define PIN_MOSI 23
#define PIN_CSN  5
#define PIN_GDO0 4  // Datenleitung: Senden und Empfangen

#define HOSTNAME "rollladen"
#define AP_NAME  "Rollladen-Setup"
#define CONFIG_FILE "/config.json"

enum Btn : uint8_t { BTN_UP = 0, BTN_STOP = 1, BTN_DOWN = 2 };
static const char* BTN_KEYS[3] = {"up", "stop", "down"};
static const char* BTN_NAMES[3] = {"Hoch", "Stopp", "Runter"};

enum SchedType : uint8_t { ST_TIME = 0, ST_SUNRISE, ST_SUNSET, ST_DAWN, ST_DUSK };
static const char* TYPE_NAMES[5] = {"Uhrzeit", "Sonnenaufgang", "Sonnenuntergang", "Morgendaemmerung", "Abenddaemmerung"};

// ---------------- Konfiguration ----------------
struct Timing {
  uint16_t hh = 4800;  // Startimpuls high (us)
  uint16_t hl = 1500;  // Startimpuls low
  uint16_t s = 350;    // kurzer Puls
  uint16_t l = 750;    // langer Puls
  uint16_t gap = 1000; // Pause nach jedem Telegramm
};

struct Device {
  String name;
  std::vector<uint64_t> codes[3];
};

struct Schedule {
  bool en = true;
  uint8_t days = 0x7F;   // Bit0 = Montag ... Bit6 = Sonntag
  uint8_t type = ST_TIME;
  int16_t time = 420;    // Minuten seit Mitternacht (nur bei ST_TIME)
  int16_t off = 0;       // Versatz in Minuten (nur Sonne)
  int16_t minT = -1;     // fruehestens (Minuten) oder -1
  int16_t maxT = -1;     // spaetestens (Minuten) oder -1
  uint8_t act = BTN_UP;
  int8_t dev = -1;       // -1 = alle
  int32_t lastDay = -1;  // nicht gespeichert: Tag der letzten Ausfuehrung
};

struct Config {
  double lat = 51.16;
  double lon = 10.45;
  String tz = "CET-1CEST,M3.5.0,M10.5.0/3";
  uint8_t repeats = 6;
  bool paused = false;
  Timing tm;
  std::vector<Device> devs;
  std::vector<Schedule> sch;
} cfg;

WebServer server(80);
bool radioOk = false;
std::vector<String> logLines;

// ---------------- Hilfsfunktionen ----------------
static String codeToHex(uint64_t c) {
  char b[16];
  snprintf(b, sizeof(b), "%02X%08lX", (unsigned)((c >> 32) & 0xFF), (unsigned long)(c & 0xFFFFFFFFUL));
  return String(b);
}

static bool hexToCode(const char* s, uint64_t& out) {
  if (!s) return false;
  size_t n = strlen(s);
  if (n == 0 || n > 10) return false;
  uint64_t v = 0;
  for (size_t i = 0; i < n; i++) {
    char ch = s[i];
    int d;
    if (ch >= '0' && ch <= '9') d = ch - '0';
    else if (ch >= 'a' && ch <= 'f') d = ch - 'a' + 10;
    else if (ch >= 'A' && ch <= 'F') d = ch - 'A' + 10;
    else return false;
    v = (v << 4) | d;
  }
  out = v;
  return true;
}

static bool timeValid() { return time(nullptr) > 1700000000; }

static String nowStr(const char* fmt) {
  time_t t = time(nullptr);
  struct tm lt;
  localtime_r(&t, &lt);
  char b[40];
  strftime(b, sizeof(b), fmt, &lt);
  return String(b);
}

static String minToStr(int m) {
  if (m < 0) return "--:--";
  char b[8];
  snprintf(b, sizeof(b), "%02d:%02d", m / 60, m % 60);
  return String(b);
}

static void addLog(const String& msg) {
  String line = (timeValid() ? nowStr("%d.%m. %H:%M") : String("--")) + "  " + msg;
  Serial.println(line);
  logLines.insert(logLines.begin(), line);
  if (logLines.size() > 25) logLines.pop_back();
}

// ---------------- Speichern / Laden ----------------
static void saveConfig() {
  JsonDocument d;
  d["lat"] = cfg.lat;
  d["lon"] = cfg.lon;
  d["tz"] = cfg.tz;
  d["repeats"] = cfg.repeats;
  d["paused"] = cfg.paused;
  JsonObject t = d["timing"].to<JsonObject>();
  t["hh"] = cfg.tm.hh; t["hl"] = cfg.tm.hl; t["s"] = cfg.tm.s; t["l"] = cfg.tm.l; t["gap"] = cfg.tm.gap;
  JsonArray da = d["devices"].to<JsonArray>();
  for (auto& dv : cfg.devs) {
    JsonObject o = da.add<JsonObject>();
    o["name"] = dv.name;
    for (int b = 0; b < 3; b++) {
      JsonArray ca = o[BTN_KEYS[b]].to<JsonArray>();
      for (auto c : dv.codes[b]) ca.add(codeToHex(c));
    }
  }
  JsonArray sa = d["schedules"].to<JsonArray>();
  for (auto& s : cfg.sch) {
    JsonObject o = sa.add<JsonObject>();
    o["en"] = s.en; o["days"] = s.days; o["type"] = s.type; o["time"] = s.time;
    o["off"] = s.off; o["minT"] = s.minT; o["maxT"] = s.maxT; o["act"] = s.act; o["dev"] = s.dev;
  }
  File f = LittleFS.open(CONFIG_FILE, "w");
  if (!f) { Serial.println("Konfiguration konnte nicht gespeichert werden"); return; }
  serializeJson(d, f);
  f.close();
}

// Uebernimmt Konfiguration aus JSON (Datei oder Web). Fehlende Felder bleiben unveraendert.
static void applyConfigJson(JsonDocument& d) {
  if (d["lat"].is<double>()) cfg.lat = d["lat"].as<double>();
  if (d["lon"].is<double>()) cfg.lon = d["lon"].as<double>();
  if (d["tz"].is<const char*>()) cfg.tz = d["tz"].as<const char*>();
  if (d["repeats"].is<int>()) cfg.repeats = constrain(d["repeats"].as<int>(), 1, 20);
  if (d["paused"].is<bool>()) cfg.paused = d["paused"].as<bool>();
  if (d["timing"].is<JsonObject>()) {
    JsonObject t = d["timing"];
    cfg.tm.hh = constrain(t["hh"] | (int)cfg.tm.hh, 1000, 12000);
    cfg.tm.hl = constrain(t["hl"] | (int)cfg.tm.hl, 300, 5000);
    cfg.tm.s = constrain(t["s"] | (int)cfg.tm.s, 100, 1500);
    cfg.tm.l = constrain(t["l"] | (int)cfg.tm.l, 200, 3000);
    cfg.tm.gap = constrain(t["gap"] | (int)cfg.tm.gap, 0, 20000);
  }
  if (d["devices"].is<JsonArray>()) {
    cfg.devs.clear();
    for (JsonObject o : d["devices"].as<JsonArray>()) {
      Device dv;
      dv.name = o["name"] | "Rollladen";
      for (int b = 0; b < 3; b++) {
        JsonArray arr = o[BTN_KEYS[b]].as<JsonArray>();
        for (JsonVariant v : arr) {
          uint64_t c;
          if (hexToCode(v.as<const char*>(), c)) dv.codes[b].push_back(c);
        }
      }
      cfg.devs.push_back(dv);
    }
  }
  if (d["schedules"].is<JsonArray>()) {
    cfg.sch.clear();
    for (JsonObject o : d["schedules"].as<JsonArray>()) {
      Schedule s;
      s.en = o["en"] | true;
      s.days = o["days"] | 0x7F;
      s.type = constrain(o["type"] | 0, 0, 4);
      s.time = constrain(o["time"] | 420, 0, 1439);
      s.off = constrain(o["off"] | 0, -240, 240);
      s.minT = constrain(o["minT"] | -1, -1, 1439);
      s.maxT = constrain(o["maxT"] | -1, -1, 1439);
      s.act = constrain(o["act"] | 0, 0, 2);
      s.dev = o["dev"] | -1;
      cfg.sch.push_back(s);
    }
  }
  if (cfg.devs.empty()) {
    Device dv;
    dv.name = "Rollladen";
    cfg.devs.push_back(dv);
  }
}

static void loadConfig() {
  File f = LittleFS.open(CONFIG_FILE, "r");
  JsonDocument d;
  if (f) {
    DeserializationError e = deserializeJson(d, f);
    f.close();
    if (e) Serial.printf("Konfigurationsfehler: %s\n", e.c_str());
  }
  applyConfigJson(d);
}

// ---------------- Zeitplan-Berechnung ----------------
static int sunMinutes(uint8_t type, int y, int m, int d) {
  switch (type) {
    case ST_SUNRISE: return sun::localMinutes(y, m, d, cfg.lat, cfg.lon, true, sun::ZENITH_OFFICIAL);
    case ST_SUNSET:  return sun::localMinutes(y, m, d, cfg.lat, cfg.lon, false, sun::ZENITH_OFFICIAL);
    case ST_DAWN:    return sun::localMinutes(y, m, d, cfg.lat, cfg.lon, true, sun::ZENITH_CIVIL);
    case ST_DUSK:    return sun::localMinutes(y, m, d, cfg.lat, cfg.lon, false, sun::ZENITH_CIVIL);
  }
  return -1;
}

// Ausloesezeit eines Eintrags an einem lokalen Datum (Minuten) oder -1
static int triggerMinute(const Schedule& s, int y, int m, int d) {
  int t;
  if (s.type == ST_TIME) {
    t = s.time;
  } else {
    int base = sunMinutes(s.type, y, m, d);
    if (base < 0) return -1;
    t = base + s.off;
    if (s.minT >= 0 && t < s.minT) t = s.minT;
    if (s.maxT >= 0 && t > s.maxT) t = s.maxT;
  }
  return constrain(t, 0, 1439);
}

static int dayKey(const struct tm& lt) { return (lt.tm_year + 1900) * 1000 + lt.tm_yday; }
static int weekdayIdx(const struct tm& lt) { return (lt.tm_wday + 6) % 7; }  // 0 = Montag

// Naechste Ausfuehrung als Text ("Heute 07:12", "Morgen 16:40", "Mo 07:00")
static String nextRun(const Schedule& s, int* key = nullptr) {
  if (key) *key = -1;
  if (!s.en || !timeValid()) return "";
  static const char* WD[7] = {"Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"};
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  int curMin = lt.tm_hour * 60 + lt.tm_min;
  struct tm noon = lt;
  noon.tm_hour = 12; noon.tm_min = 0; noon.tm_sec = 0;
  time_t base = mktime(&noon);
  for (int off = 0; off <= 7; off++) {
    time_t t = base + (time_t)off * 86400;
    struct tm dt;
    localtime_r(&t, &dt);
    if (!(s.days & (1 << weekdayIdx(dt)))) continue;
    int m = triggerMinute(s, dt.tm_year + 1900, dt.tm_mon + 1, dt.tm_mday);
    if (m < 0) continue;
    if (off == 0 && (m < curMin || s.lastDay == dayKey(lt))) continue;
    if (key) *key = off * 1440 + m;
    String prefix = off == 0 ? "Heute" : off == 1 ? "Morgen" : WD[weekdayIdx(dt)];
    return prefix + " " + minToStr(m);
  }
  return "";
}

// Eintraege, deren Zeit heute schon vorbei ist, als erledigt markieren (nach Aenderung/Start)
static void markPastAsDone() {
  if (!timeValid()) return;
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  int curMin = lt.tm_hour * 60 + lt.tm_min;
  for (auto& s : cfg.sch) {
    int m = triggerMinute(s, lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday);
    if (m >= 0 && m < curMin) s.lastDay = dayKey(lt);
  }
}

// ---------------- Funk: Senden ----------------
static portMUX_TYPE txMux = portMUX_INITIALIZER_UNLOCKED;

static inline void IRAM_ATTR pinHigh() { GPIO.out_w1ts = (1UL << PIN_GDO0); }
static inline void IRAM_ATTR pinLow() { GPIO.out_w1tc = (1UL << PIN_GDO0); }

static void txFrame(uint64_t code) {
  const Timing& t = cfg.tm;
  portENTER_CRITICAL(&txMux);
  pinHigh(); delayMicroseconds(t.hh);
  pinLow();  delayMicroseconds(t.hl);
  for (int i = 39; i >= 0; i--) {
    bool one = (code >> i) & 1;
    pinHigh(); delayMicroseconds(one ? t.l : t.s);
    pinLow();  delayMicroseconds(one ? t.s : t.l);
  }
  portEXIT_CRITICAL(&txMux);
  if (t.gap) delayMicroseconds(t.gap);
}

static void stopRx();

static bool sendButton(int dev, uint8_t btn) {
  if (!radioOk || btn > 2) return false;
  stopRx();
  ELECHOUSE_cc1101.SetTx();
  pinMode(PIN_GDO0, OUTPUT);
  pinLow();
  bool any = false;
  for (int i = 0; i < (int)cfg.devs.size(); i++) {
    if (dev >= 0 && dev != i) continue;
    auto& codes = cfg.devs[i].codes[btn];
    for (size_t k = 0; k < codes.size(); k++) {
      int reps = (k == 0) ? cfg.repeats : min<int>(cfg.repeats, 4);
      for (int r = 0; r < reps; r++) txFrame(codes[k]);
      any = true;
    }
    if (dev < 0) delay(30);
  }
  pinLow();
  ELECHOUSE_cc1101.setSidle();
  return any;
}

// ---------------- Funk: Empfangen / Anlernen ----------------
static const int RB_SIZE = 1024;  // Zweierpotenz
static volatile uint16_t rbDur[RB_SIZE];
static volatile uint8_t rbLvl[RB_SIZE];
static volatile uint16_t rbHead = 0;
static uint16_t rbTail = 0;
static volatile uint32_t lastEdgeUs = 0;
static bool rxOn = false;

static void IRAM_ATTR onEdge() {
  uint32_t now = micros();
  uint32_t d = now - lastEdgeUs;
  lastEdgeUs = now;
  // Pegel des gerade beendeten Pulses = Gegenteil des aktuellen Pegels
  uint8_t lvl = ((GPIO.in >> PIN_GDO0) & 1) ? 0 : 1;
  uint16_t h = rbHead;
  rbDur[h] = d > 65000 ? 65000 : (uint16_t)d;
  rbLvl[h] = lvl;
  rbHead = (h + 1) & (RB_SIZE - 1);
}

struct SeenFrame { uint64_t code; int count; };

struct Learn {
  bool active = false;
  int dev = 0;
  uint8_t btn = 0;
  uint32_t startMs = 0;
  uint32_t lastFrameMs = 0;
  std::vector<SeenFrame> seen;
  // Timing-Statistik
  uint32_t sumHH = 0, sumHL = 0, nH = 0;
  uint32_t sumS = 0, nS = 0, sumL = 0, nL = 0;
  String msg;
  bool ok = false;
} learn;

static const uint32_t LEARN_TIMEOUT_MS = 15000;

static void startRx() {
  if (!radioOk || rxOn) return;
  ELECHOUSE_cc1101.SetRx();
  pinMode(PIN_GDO0, INPUT);
  rbTail = rbHead;
  lastEdgeUs = micros();
  attachInterrupt(digitalPinToInterrupt(PIN_GDO0), onEdge, CHANGE);
  rxOn = true;
}

static void stopRx() {
  if (!rxOn) return;
  detachInterrupt(digitalPinToInterrupt(PIN_GDO0));
  ELECHOUSE_cc1101.setSidle();
  rxOn = false;
}

// Dekoder-Zustand
enum RxState { RX_IDLE, RX_HDR_LOW, RX_BIT_HIGH, RX_BIT_LOW };
static RxState rxSt = RX_IDLE;
static uint64_t rxCode = 0;
static int rxBits = 0;
static uint32_t fHH, fHL, fSumS, fNS, fSumL, fNL;

static void frameDone(uint64_t code) {
  learn.lastFrameMs = millis();
  for (auto& f : learn.seen) {
    if (f.code == code) { f.count++; goto stats; }
  }
  if (learn.seen.size() < 8) learn.seen.push_back({code, 1});
stats:
  learn.sumHH += fHH; learn.sumHL += fHL; learn.nH++;
  learn.sumS += fSumS; learn.nS += fNS;
  learn.sumL += fSumL; learn.nL += fNL;
}

static void notePulse(uint16_t d) {
  if (d < 550) { fSumS += d; fNS++; } else { fSumL += d; fNL++; }
}

static void decodePulse(uint16_t d, uint8_t lvl) {
  for (int pass = 0; pass < 2; pass++) {
    switch (rxSt) {
      case RX_IDLE:
        if (lvl == 1 && d >= 3500 && d <= 7000) { fHH = d; rxSt = RX_HDR_LOW; }
        return;
      case RX_HDR_LOW:
        if (lvl == 0 && d >= 900 && d <= 2500) {
          fHL = d; rxCode = 0; rxBits = 0;
          fSumS = fNS = fSumL = fNL = 0;
          rxSt = RX_BIT_HIGH;
          return;
        }
        break;
      case RX_BIT_HIGH:
        if (lvl == 1 && d >= 150 && d <= 1200) {
          rxCode = (rxCode << 1) | (d >= 550 ? 1 : 0);
          notePulse(d);
          if (++rxBits == 40) { frameDone(rxCode); rxSt = RX_IDLE; }
          else rxSt = RX_BIT_LOW;
          return;
        }
        break;
      case RX_BIT_LOW:
        if (lvl == 0 && d >= 150 && d <= 1200) { notePulse(d); rxSt = RX_BIT_HIGH; return; }
        break;
    }
    rxSt = RX_IDLE;  // ungueltig: Puls nochmal als moeglichen Start pruefen
  }
}

static void finishLearn() {
  stopRx();
  learn.active = false;
  std::vector<uint64_t> codes;
  for (auto& f : learn.seen)
    if (f.count >= 2) codes.push_back(f.code);
  if (codes.empty()) {
    learn.ok = false;
    learn.msg = learn.seen.empty()
        ? "Kein Signal empfangen. Naeher ran und Taste etwas laenger druecken."
        : "Signal nur unvollstaendig empfangen. Bitte nochmal versuchen.";
    addLog("Anlernen fehlgeschlagen");
    return;
  }
  if (learn.dev >= 0 && learn.dev < (int)cfg.devs.size()) {
    cfg.devs[learn.dev].codes[learn.btn] = codes;
  }
  // Gemessenes Timing der Original-Fernbedienung uebernehmen
  if (learn.nH >= 2 && learn.nS > 20 && learn.nL > 20) {
    cfg.tm.hh = learn.sumHH / learn.nH;
    cfg.tm.hl = learn.sumHL / learn.nH;
    cfg.tm.s = learn.sumS / learn.nS;
    cfg.tm.l = learn.sumL / learn.nL;
  }
  saveConfig();
  learn.ok = true;
  String list;
  for (auto c : codes) list += (list.length() ? ", " : "") + codeToHex(c);
  learn.msg = String("Gespeichert: ") + list;
  addLog(String("Angelernt: ") + cfg.devs[learn.dev].name + " " + BTN_NAMES[learn.btn] + " = " + list);
}

static void processRx() {
  if (!learn.active) return;
  while (rbTail != rbHead) {
    uint16_t d = rbDur[rbTail];
    uint8_t l = rbLvl[rbTail];
    rbTail = (rbTail + 1) & (RB_SIZE - 1);
    decodePulse(d, l);
  }
  uint32_t now = millis();
  if (!learn.seen.empty() && now - learn.lastFrameMs > 1500) finishLearn();
  else if (now - learn.startMs > LEARN_TIMEOUT_MS) finishLearn();
}

static void startLearn(int dev, uint8_t btn) {
  learn = Learn();
  learn.active = true;
  learn.dev = dev;
  learn.btn = btn;
  learn.startMs = millis();
  learn.msg = "Warte auf Signal...";
  rxSt = RX_IDLE;
  startRx();
}

// ---------------- Zeitplan ausfuehren ----------------
static void runScheduler() {
  static int lastMin = -1;
  if (!timeValid()) return;
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  int curMin = lt.tm_hour * 60 + lt.tm_min;
  if (curMin == lastMin) return;
  lastMin = curMin;
  if (cfg.paused || learn.active) return;
  int dk = dayKey(lt);
  int wd = weekdayIdx(lt);
  for (auto& s : cfg.sch) {
    if (!s.en || !(s.days & (1 << wd)) || s.lastDay == dk) continue;
    int m = triggerMinute(s, lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday);
    if (m < 0) continue;
    // bis zu 2 Minuten nachholen (z.B. nach Zeitsynchronisierung)
    if (curMin >= m && curMin - m <= 2) {
      s.lastDay = dk;
      sendButton(s.dev, s.act);
      String who = (s.dev < 0 || s.dev >= (int)cfg.devs.size()) ? String("Alle") : cfg.devs[s.dev].name;
      addLog(String(BTN_NAMES[s.act]) + " (" + who + ", Zeitplan: " + TYPE_NAMES[s.type] + ")");
      delay(50);
    }
  }
}

// ---------------- Web-API ----------------
static void sendJson(JsonDocument& d) {
  String out;
  serializeJson(d, out);
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", out);
}

static void handleState() {
  JsonDocument d;
  d["version"] = FW_VERSION;
  d["radioOk"] = radioOk;
  d["timeOk"] = timeValid();
  d["ip"] = WiFi.localIP().toString();
  d["rssi"] = WiFi.RSSI();
  d["paused"] = cfg.paused;
  if (timeValid()) {
    d["time"] = nowStr("%H:%M");
    d["date"] = nowStr("%d.%m.%Y");
    time_t now = time(nullptr);
    struct tm lt;
    localtime_r(&now, &lt);
    d["minute"] = lt.tm_hour * 60 + lt.tm_min;
    d["weekday"] = weekdayIdx(lt);
    int y = lt.tm_year + 1900, m = lt.tm_mon + 1, dd = lt.tm_mday;
    JsonObject sn = d["sun"].to<JsonObject>();
    sn["sunrise"] = sunMinutes(ST_SUNRISE, y, m, dd);
    sn["sunset"] = sunMinutes(ST_SUNSET, y, m, dd);
    sn["dawn"] = sunMinutes(ST_DAWN, y, m, dd);
    sn["dusk"] = sunMinutes(ST_DUSK, y, m, dd);
  }
  JsonObject c = d["cfg"].to<JsonObject>();
  c["lat"] = cfg.lat;
  c["lon"] = cfg.lon;
  c["repeats"] = cfg.repeats;
  JsonObject t = c["timing"].to<JsonObject>();
  t["hh"] = cfg.tm.hh; t["hl"] = cfg.tm.hl; t["s"] = cfg.tm.s; t["l"] = cfg.tm.l; t["gap"] = cfg.tm.gap;
  JsonArray da = d["devices"].to<JsonArray>();
  for (auto& dv : cfg.devs) {
    JsonObject o = da.add<JsonObject>();
    o["name"] = dv.name;
    for (int b = 0; b < 3; b++) {
      JsonArray ca = o[BTN_KEYS[b]].to<JsonArray>();
      for (auto code : dv.codes[b]) ca.add(codeToHex(code));
    }
  }
  JsonArray sa = d["schedules"].to<JsonArray>();
  for (auto& s : cfg.sch) {
    JsonObject o = sa.add<JsonObject>();
    o["en"] = s.en; o["days"] = s.days; o["type"] = s.type; o["time"] = s.time;
    o["off"] = s.off; o["minT"] = s.minT; o["maxT"] = s.maxT; o["act"] = s.act; o["dev"] = s.dev;
    int key;
    o["next"] = nextRun(s, &key);
    o["nextKey"] = key;
  }
  JsonArray lg = d["log"].to<JsonArray>();
  for (auto& l : logLines) lg.add(l);
  JsonObject le = d["learn"].to<JsonObject>();
  le["active"] = learn.active;
  le["ok"] = learn.ok;
  le["msg"] = learn.msg;
  le["remaining"] = learn.active ? (int)((LEARN_TIMEOUT_MS - min<uint32_t>(LEARN_TIMEOUT_MS, millis() - learn.startMs)) / 1000) : 0;
  sendJson(d);
}

static int btnFromArg(const String& a) {
  for (int i = 0; i < 3; i++) if (a == BTN_KEYS[i]) return i;
  return -1;
}

static void handleCmd() {
  int dev = server.hasArg("dev") ? server.arg("dev").toInt() : -1;
  int btn = btnFromArg(server.arg("act"));
  if (btn < 0) { server.send(400, "text/plain", "Unbekannte Aktion"); return; }
  if (learn.active) { server.send(409, "text/plain", "Anlernen laeuft gerade"); return; }
  bool ok = sendButton(dev, btn);
  if (!ok) {
    server.send(409, "text/plain", radioOk ? "Fuer diese Taste ist noch kein Code angelernt" : "Funkmodul nicht gefunden");
    return;
  }
  String who = (dev < 0 || dev >= (int)cfg.devs.size()) ? String("Alle") : cfg.devs[dev].name;
  addLog(String(BTN_NAMES[btn]) + " (" + who + ", Hand)");
  server.send(200, "text/plain", "OK");
}

static void handleConfig() {
  JsonDocument d;
  DeserializationError e = deserializeJson(d, server.arg("plain"));
  if (e) { server.send(400, "text/plain", String("JSON-Fehler: ") + e.c_str()); return; }
  applyConfigJson(d);
  markPastAsDone();
  saveConfig();
  server.send(200, "text/plain", "OK");
}

static void handlePause() {
  cfg.paused = server.arg("paused") == "1";
  saveConfig();
  addLog(cfg.paused ? "Automatik pausiert" : "Automatik aktiv");
  server.send(200, "text/plain", "OK");
}

static void handleLearn() {
  if (server.hasArg("cancel")) {
    if (learn.active) { stopRx(); learn.active = false; learn.msg = "Abgebrochen"; }
    server.send(200, "text/plain", "OK");
    return;
  }
  int dev = server.arg("dev").toInt();
  int btn = btnFromArg(server.arg("btn"));
  if (!radioOk) { server.send(409, "text/plain", "Funkmodul nicht gefunden"); return; }
  if (btn < 0 || dev < 0 || dev >= (int)cfg.devs.size()) { server.send(400, "text/plain", "Ungueltig"); return; }
  startLearn(dev, btn);
  server.send(200, "text/plain", "OK");
}

static void setupWeb() {
  server.on("/", HTTP_GET, []() {
    server.sendHeader("Cache-Control", "no-cache");
    server.send_P(200, "text/html", INDEX_HTML);
  });
  server.on("/api/state", HTTP_GET, handleState);
  server.on("/api/cmd", HTTP_POST, handleCmd);
  server.on("/api/config", HTTP_POST, handleConfig);
  server.on("/api/pause", HTTP_POST, handlePause);
  server.on("/api/learn", HTTP_POST, handleLearn);
  server.on("/api/restart", HTTP_POST, []() {
    server.send(200, "text/plain", "OK");
    delay(300);
    ESP.restart();
  });
  server.on("/api/wifireset", HTTP_POST, []() {
    server.send(200, "text/plain", "OK");
    delay(300);
    WiFiManager wm;
    wm.resetSettings();
    ESP.restart();
  });
  server.onNotFound([]() { server.send(404, "text/plain", "Nicht gefunden"); });
  server.begin();
}

// ---------------- Setup / Loop ----------------
static void setupRadio() {
  // Vorab-Check: Ein angeschlossener CC1101 zieht MISO auf LOW, sobald CSN aktiv ist.
  // Ohne Modul wuerde die Bibliothek beim Init endlos warten.
  pinMode(PIN_CSN, OUTPUT);
  digitalWrite(PIN_CSN, LOW);
  pinMode(PIN_MISO, INPUT_PULLUP);
  bool ready = false;
  for (int i = 0; i < 50 && !ready; i++) { delay(1); ready = digitalRead(PIN_MISO) == LOW; }
  digitalWrite(PIN_CSN, HIGH);
  if (!ready) {
    Serial.println("CC1101 nicht gefunden - Verkabelung pruefen!");
    return;
  }
  ELECHOUSE_cc1101.setSpiPin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CSN);
  ELECHOUSE_cc1101.Init();
  byte ver = ELECHOUSE_cc1101.SpiReadStatus(CC1101_VERSION);
  radioOk = ver != 0x00 && ver != 0xFF;
  Serial.printf("CC1101 Version: 0x%02X\n", ver);
  if (!radioOk) {
    Serial.println("CC1101 antwortet nicht korrekt - Verkabelung pruefen!");
    return;
  }
  ELECHOUSE_cc1101.setGDO0(PIN_GDO0);
  ELECHOUSE_cc1101.setCCMode(0);       // asynchroner Rohdatenmodus
  ELECHOUSE_cc1101.setModulation(2);   // ASK/OOK
  ELECHOUSE_cc1101.setMHZ(433.92);
  ELECHOUSE_cc1101.setRxBW(325);
  ELECHOUSE_cc1101.setPA(10);          // max. Sendeleistung (dBm)
  ELECHOUSE_cc1101.setSidle();
  pinMode(PIN_GDO0, OUTPUT);
  digitalWrite(PIN_GDO0, LOW);
  Serial.println("CC1101 bereit");
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\nRollladen-Steuerung " FW_VERSION);

  if (!LittleFS.begin(true)) Serial.println("LittleFS-Fehler");
  loadConfig();
  setupRadio();

  WiFi.setHostname(HOSTNAME);
  WiFiManager wm;
  wm.setConfigPortalTimeout(300);
  wm.setTitle("Rollladen-Steuerung");
  if (!wm.autoConnect(AP_NAME)) {
    Serial.println("Kein WLAN - Neustart");
    delay(1000);
    ESP.restart();
  }
  WiFi.setAutoReconnect(true);
  Serial.printf("Verbunden, IP: %s\n", WiFi.localIP().toString().c_str());

  configTzTime(cfg.tz.c_str(), "de.pool.ntp.org", "pool.ntp.org", "time.google.com");

  MDNS.begin(HOSTNAME);
  MDNS.addService("http", "tcp", 80);

  ArduinoOTA.setHostname(HOSTNAME);
  ArduinoOTA.begin();

  setupWeb();
  addLog("Gestartet");
}

void loop() {
  static bool timeWasValid = false;
  server.handleClient();
  ArduinoOTA.handle();
  processRx();
  if (!timeWasValid && timeValid()) {
    timeWasValid = true;
    // Nach dem Start nur Eintraege nachholen, die hoechstens 2 Minuten her sind
    addLog("Uhrzeit synchronisiert");
  }
  runScheduler();
  delay(2);
}
