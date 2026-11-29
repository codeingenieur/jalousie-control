"""Dooya-Protokoll (Nobily): 40 Bit, OOK, MSB zuerst.

Kodierung und Dekoder sind 1:1 aus der ESP32-Firmware uebernommen, damit sich beide
Versionen gleich verhalten (gleiche Toleranzen, gleiche Timing-Statistik beim Anlernen).
"""
from dataclasses import dataclass, field
from typing import List, Tuple

BITS = 40


@dataclass
class Timing:
    hh: int = 4800   # Startimpuls high (us)
    hl: int = 1500   # Startimpuls low
    s: int = 350     # kurzer Puls
    l: int = 750     # langer Puls
    gap: int = 1000  # Pause nach jedem Telegramm


def code_to_hex(c: int) -> str:
    return "%010X" % (c & 0xFFFFFFFFFF)


def hex_to_code(s) -> "int | None":
    if not isinstance(s, str) or not (0 < len(s) <= 10):
        return None
    try:
        return int(s, 16)
    except ValueError:
        return None


def frame_pulses(code: int, t: Timing) -> List[Tuple[int, int]]:
    """Ein Telegramm als Liste von (Pegel, Dauer in us)."""
    p = [(1, t.hh), (0, t.hl)]
    for i in range(BITS - 1, -1, -1):
        one = (code >> i) & 1
        p.append((1, t.l if one else t.s))
        p.append((0, t.s if one else t.l))
    if t.gap:
        p.append((0, t.gap))
    return p


class Decoder:
    """Zustandsautomat wie decodePulse() in main.cpp. Gibt fertige Telegramme an on_frame."""
    IDLE, HDR_LOW, BIT_HIGH, BIT_LOW = range(4)

    def __init__(self, on_frame):
        self.on_frame = on_frame  # on_frame(code, stats_dict)
        self.reset()

    def reset(self):
        self.st = self.IDLE
        self.code = 0
        self.bits = 0
        self.f = {}

    def _note(self, d):
        if d < 550:
            self.f["sumS"] += d
            self.f["nS"] += 1
        else:
            self.f["sumL"] += d
            self.f["nL"] += 1

    def pulse(self, d: int, lvl: int):
        """d = Dauer des gerade beendeten Pulses (us), lvl = dessen Pegel."""
        d = min(int(d), 65000)
        for _ in range(2):
            st = self.st
            if st == self.IDLE:
                if lvl == 1 and 3500 <= d <= 7000:
                    self.f = {"hh": d}
                    self.st = self.HDR_LOW
                return
            if st == self.HDR_LOW:
                if lvl == 0 and 900 <= d <= 2500:
                    self.f.update(hl=d, sumS=0, nS=0, sumL=0, nL=0)
                    self.code = 0
                    self.bits = 0
                    self.st = self.BIT_HIGH
                    return
            elif st == self.BIT_HIGH:
                if lvl == 1 and 150 <= d <= 1200:
                    self.code = (self.code << 1) | (1 if d >= 550 else 0)
                    self._note(d)
                    self.bits += 1
                    if self.bits == BITS:
                        self.on_frame(self.code, dict(self.f))
                        self.st = self.IDLE
                    else:
                        self.st = self.BIT_LOW
                    return
            elif st == self.BIT_LOW:
                if lvl == 0 and 150 <= d <= 1200:
                    self._note(d)
                    self.st = self.BIT_HIGH
                    return
            self.st = self.IDLE  # ungueltig: Puls nochmal als moeglichen Start pruefen


@dataclass
class LearnStats:
    """Sammelt Telegramme und Timing waehrend des Anlernens (wie struct Learn)."""
    seen: List[List[int]] = field(default_factory=list)  # [code, count]
    sumHH: int = 0
    sumHL: int = 0
    nH: int = 0
    sumS: int = 0
    nS: int = 0
    sumL: int = 0
    nL: int = 0

    def add(self, code, f):
        for e in self.seen:
            if e[0] == code:
                e[1] += 1
                break
        else:
            if len(self.seen) < 8:
                self.seen.append([code, 1])
        self.sumHH += f["hh"]
        self.sumHL += f["hl"]
        self.nH += 1
        self.sumS += f["sumS"]
        self.nS += f["nS"]
        self.sumL += f["sumL"]
        self.nL += f["nL"]

    def codes(self):
        return [c for c, n in self.seen if n >= 2]

    def timing(self, old: Timing) -> Timing:
        if self.nH >= 2 and self.nS > 20 and self.nL > 20:
            return Timing(self.sumHH // self.nH, self.sumHL // self.nH,
                          self.sumS // self.nS, self.sumL // self.nL, old.gap)
        return old
