"""Minimaler CC1101-Treiber ueber spidev: 433,92 MHz, OOK, asynchroner Rohdatenmodus.

Daten laufen wie beim ESP32 ueber GDO0 (Senden und Empfangen), das Timing macht der Pi.
Registerwerte entsprechen der ESP-Konfiguration (SmartRC: CCMode 0, Modulation ASK/OOK,
RX-Bandbreite 325 kHz, max. Sendeleistung).
"""
import time

# Strobes
SRES, SCAL, SRX, STX, SIDLE, SFRX, SFTX = 0x30, 0x33, 0x34, 0x35, 0x36, 0x3A, 0x3B
# Status-Register (mit Burst-Bit lesen)
PARTNUM, VERSION, MARCSTATE = 0x30, 0x31, 0x35
PATABLE = 0x3E
IOCFG2, IOCFG0 = 0x00, 0x02

GDO_SERIAL_ASYNC = 0x0D  # serieller Datenausgang (asynchron)
GDO_HW0 = 0x2F           # fest 0 (mit Bit 6 invertiert = fest 1) -> zum Finden des Pins

# Adresse -> Wert, Frequenz 433,92 MHz bei 26-MHz-Quarz
CONFIG = {
    0x00: 0x2E,  # IOCFG2   hochohmig
    0x02: 0x0D,  # IOCFG0   serielle Daten asynchron
    0x03: 0x47,  # FIFOTHR
    0x07: 0x04,  # PKTCTRL1
    0x08: 0x32,  # PKTCTRL0 asynchroner Seriell-Modus, unendliche Laenge
    0x0B: 0x06,  # FSCTRL1
    0x0C: 0x00,  # FSCTRL0
    0x0D: 0x10,  # FREQ2  \
    0x0E: 0xB0,  # FREQ1   } 433,92 MHz
    0x0F: 0x71,  # FREQ0  /
    0x10: 0x57,  # MDMCFG4  RX-Bandbreite 325 kHz
    0x11: 0x43,  # MDMCFG3
    0x12: 0x30,  # MDMCFG2  OOK, ohne Sync
    0x13: 0x02,  # MDMCFG1
    0x14: 0xF8,  # MDMCFG0
    0x15: 0x47,  # DEVIATN
    0x17: 0x30,  # MCSM1
    0x18: 0x18,  # MCSM0    automatisch kalibrieren
    0x19: 0x16,  # FOCCFG
    0x1A: 0x6C,  # BSCFG
    0x1B: 0x03,  # AGCCTRL2 (OOK-Empfehlung von TI)
    0x1C: 0x00,  # AGCCTRL1
    0x1D: 0x91,  # AGCCTRL0
    0x21: 0x56,  # FREND1
    0x22: 0x11,  # FREND0   PA-Tabelle Index 1 fuer "an"
    0x23: 0xE9,  # FSCAL3
    0x24: 0x2A,  # FSCAL2
    0x25: 0x00,  # FSCAL1
    0x26: 0x1F,  # FSCAL0
    0x2C: 0x81,  # TEST2
    0x2D: 0x35,  # TEST1
    0x2E: 0x09,  # TEST0
}
PA_OOK = [0x00, 0xC0]  # aus / ca. +10 dBm


def spidev_path(bus, dev):
    return "/dev/spidev%d.%d" % (bus, dev)


class CC1101:
    def __init__(self, bus=0, dev=0):
        import spidev
        self.spi = spidev.SpiDev()
        self.spi.open(bus, dev)
        self.spi.max_speed_hz = 500000
        self.spi.mode = 0

    def close(self):
        try:
            self.spi.close()
        except Exception:
            pass

    def strobe(self, cmd):
        return self.spi.xfer2([cmd])[0]

    def write(self, addr, val):
        self.spi.xfer2([addr, val])

    def read(self, addr):
        return self.spi.xfer2([addr | 0x80, 0])[1]

    def status(self, addr):
        return self.spi.xfer2([addr | 0xC0, 0])[1]

    def reset(self):
        self.strobe(SRES)
        time.sleep(0.002)

    def version(self):
        """(PARTNUM, VERSION). Ohne Chip liefert MISO 0x00 oder 0xFF."""
        return self.status(PARTNUM), self.status(VERSION)

    def present(self):
        part, ver = self.version()
        return ver not in (0x00, 0xFF) and part != 0xFF

    def setup(self):
        self.reset()
        for a, v in CONFIG.items():
            self.write(a, v)
        self.spi.xfer2([PATABLE | 0x40] + PA_OOK)
        self.idle()

    def _wait_state(self, want, timeout=0.05):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.status(MARCSTATE) & 0x1F == want:
                return True
            time.sleep(0.0005)
        return False

    def idle(self):
        self.strobe(SIDLE)
        self._wait_state(0x01)

    def rx(self):
        self.idle()
        self.strobe(SFRX)
        self.strobe(SRX)
        return self._wait_state(0x0D)

    def tx(self):
        self.idle()
        self.strobe(SFTX)
        self.strobe(STX)
        return self._wait_state(0x13)
