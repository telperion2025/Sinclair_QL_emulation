"""ZX8302 ULA: RTC, status, interrupt control, IPC link, MDV control. [C]

Register facts from MAME zx8302.cpp + Sinclair Service Manual:
  0x18000/01 RTC read  : 32-bit big-endian seconds counter (base 1979).
  0x18020 status read  : b0 net, b1 TX full, b2 RX full, b3 MDV GAP,
                         b4 SER1 DTR? (per MAME: b4/b5 SER1/SER2 lines),
                         b6 IPC busy, b7 COMDATA.
  0x18021 IRQ status   : bits 7-5 = interrupt MASKs (EXT/FRAME/TRANSMIT),
                         bits 4-0 = pending INTs (b1 GAP, b2 INTERFACE,
                         b3 TRANSMIT, b4 FRAME, b0 EXTERNAL); a write
                         CLEARS the pending bits that are 0 in bits 4-0.
                         (MAME: write value ~v & 0x1f clears those bits.)
  0x18063 display ctrl (ZX8301): b1 display off, b3 mode8, b7 base 0x28000.

IRQ line to CPU: level 2 (frame), autovector 26; GAP is level 1? Per MAME
both share one 68008 IPL line at level 2. [S] exact IPL levels, config.
"""

import time

INT_GAP = 0x01
INT_INTERFACE = 0x02
INT_TRANSMIT = 0x04
INT_FRAME = 0x08
INT_EXTERNAL = 0x10

MASK_TRANSMIT = 0x20
MASK_FRAME = 0x40
MASK_EXTERNAL = 0x80

RTC_EPOCH_OFFSET = 283996800            # base 1979-01-01 vs 1970 epoch [C]


class ZX8302:
    """Functional ZX8302 model. The IPC (8049) and MDV are attached at glue."""

    def __init__(self):
        self.rtc = 0x00010000              # arbitrary power-on value [S]
        self._rtc_set = None               # staged halves of an RTC-set write
        self.rx_byte = 0                   # byte staged by the IPC over the link
        self.irq_pending = 0x00
        self.irq_mask = MASK_FRAME | MASK_TRANSMIT | MASK_EXTERNAL
        self.status = 0x00
        # transmit control (0x18002) [C]
        self.baud_code = 0                  # 19200 >> code
        self.ser_mode = 0                   # b3-4: SER1/SER2/MDV/NET
        # microdrive control (0x18020 write) [C]
        self.mdv_gap = 0                     # GAP level seen on status b3
        self.mdv = None                     # attached Microdrive object
        self.ipc = None                     # attached IPC8049 object
        self.rtc_frac = 0.0                 # sub-second accumulator [S]
        self.on_frame_irq = None            # callable(cpu) set by glue

    # ------------------------------------------------------------- regs
    def read_reg(self, off):
        if off <= 0x03:                       # RTC 32-bit BE counter read
            return (self.rtc >> (8 * (3 - off))) & 0xFF
        if off == 0x20:                      # status
            st = self.status & 0x0F          # net/TX/RX/GAP lines we track
            # b4 SER1 DTR, b5 SER2 CTS: [TBD] wire to a serial port model
            if self.ipc is not None and self.ipc.comdata:
                st |= 0x80                   # COMDATA from the IPC
            if self.ipc is not None and self.ipc.busy:
                st |= 0x40                   # IPC busy
            if self.mdv_gap:
                st |= 0x08
            return st
        if off == 0x21:                      # interrupt status
            # Real chip (MAME zx8302_device::irq_status_r): the read returns
            # ONLY the pending interrupt bits 4-0. The mask bits 7-5 are
            # write-only. Minerva's interrupt dispatch (m/ss/int2.asm) reads
            # the word at $18020 and shifts the $18021 byte up 4 bits to
            # test the pending bits, so mask bits here would misdispatch.
            # [C: MAME zx8302.cpp irq_status_r + Minerva int2.asm]
            return self.irq_pending & 0x1F
        if off == 0x22 and self.mdv is not None:
            return self.mdv.read_track(1)
        if off == 0x23:
            if self.mdv is not None:
                v = self.mdv.read_track(2)
            else:
                v = 0
            self.status &= ~0x04            # reading track 2 clears RX-full
            return v
        return 0x00                          # open register [S]

    def write_reg(self, off, val):
        if off in (0x00, 0x01):
            # RTC set. [TBD] MAME semantics: a 16-bit write to 0x18000 sets
            # the counter's low half and a write to 0x18001 latches it into
            # the running counter. Until the conformance ROM run confirms
            # the exact handshake, keep the raw halves and document it.
            if off == 0x00:
                self._rtc_set = ((self._rtc_set or 0) & 0xFF00) | val
            else:
                self._rtc_set = ((self._rtc_set or 0) & 0x00FF) | (val << 8)
            return
        if off == 0x02:                      # transmit control
            self.baud_code = val & 0x07
            self.ser_mode = (val >> 3) & 0x03
            return
        if off == 0x03:                      # IPC command
            if self.ipc is not None:
                self.ipc.command(val)
            return
        if off == 0x20:                      # microdrive control
            if self.mdv is not None:
                self.mdv.control(val)
            return
        if off == 0x21:                      # interrupt acknowledge
            # Real chip (MAME zx8302_device::irq_acknowledge_w):
            #   m_irq_mask = data & 0xe0
            #   m_irq &= ~(data & 0x1f)
            # i.e. bits 7-5 latch the mask register, and writing a ONE in
            # bits 4-0 CLEARS that pending interrupt. Minerva's frame
            # interrupt handler acks by writing sv_pcint | (1<<pc.intrf):
            # the frame bit set = clear it. (Our old inverted law left the
            # frame interrupt pending forever and the mask at 0, which
            # froze all frame interrupts after boot: the keyboard poll
            # never ran and IO.FBYTE hung.)
            # [C: MAME zx8302.cpp irq_acknowledge_w + Minerva int2.asm frint]
            self.irq_mask = val & 0xE0
            self.irq_pending &= ~(val & 0x1F) & 0x1F
            # The GAP interrupt regenerates while the gap level is present
            # and its mask is enabled (Minerva relies on this). [C: MAME]
            if self.irq_mask & 0x20 and self.mdv_gap:
                self.irq_pending |= 0x01
            return
        if off == 0x22:                      # transmit data
            self.tx_byte(val)
            return
        if off == 0x63:                      # ZX8301 display control
            if self.on_vdctrl is not None:
                self.on_vdctrl(val)
            return
        return                               # no-op [S]

    on_vdctrl = None

    # ------------------------------------------------------------- IRQs
    def raise_irq(self, bit):
        self.irq_pending |= bit

    def clear_irq(self, bit):
        self.irq_pending &= ~bit & 0x1F

    def frame_fire(self):
        """Called by the scheduler once per video frame."""
        self.raise_irq(INT_FRAME)

    def tx_byte(self, val):
        """Write to 0x18022 (transmit data): functionally complete stub.

        Real chip: the byte loads into the shifter, status b1 (TX full)
        sets until the serial stream drains, and the transmit interrupt
        fires per the mask. This stub consumes instantly and still raises
        the interrupt so QDOS's driver paths are exercised. The physical
        serial bitrate comes from baud_code (19200 >> code). [S]
        """
        self.status |= 0x02
        self.raise_irq(INT_TRANSMIT)
        if self.tx_sink is not None:
            self.tx_sink(val)
        self.status &= ~0x02                 # consumed instantly (stub)

    tx_sink = None

    # ------------------------------------------------------------- time
    def advance(self, cycles, cpu_hz):
        """Advance RTC: 1 second per 7.5M emulated clocks. [C]"""
        self.rtc_frac += cycles / 7_500_000.0
        while self.rtc_frac >= 1.0:
            self.rtc_frac -= 1.0
            self.rtc = (self.rtc + 1) & 0xFFFFFFFF

    def set_rtc_from_host(self, t=None):
        """Sync RTC to host time (epoch-1979 base). Used by frontends."""
        if t is None:
            t = time.time()
        self.rtc = int(t) - RTC_EPOCH_OFFSET & 0xFFFFFFFF
