"""ZX8302 ULA: RTC, status, interrupt control, IPC link, MDV control. [C]

Register facts from MAME zx8302.cpp + Sinclair Service Manual:
  0x18000/01 RTC read  : 32-bit big-endian seconds counter (base 1979).
  0x18020 status read  : b0 net, b1 TX full, b2 RX full, b3 MDV GAP,
                         b4 SER1 DTR? (per MAME: b4/b5 SER1/SER2 lines),
                         b6 IPC busy, b7 COMDATA.
  0x18021 interrupt control (MAME zx8302.cpp truth):
                         pending bits 4-0 = b0 GAP, b1 INTERFACE,
                         b2 TRANSMIT, b3 FRAME, b4 EXTERNAL;
                         mask bits 7-5 = b5 GAP, b6 INTERFACE,
                         b7 TRANSMIT. FRAME and EXTERNAL have no mask:
                         any pending bit asserts the shared IPL level 2.
                         READ returns ONLY the pending bits 4-0.
                         WRITE: mask = val & 0xE0, and pending bits
                         whose value is 0 in bits 4-0 of val are
                         CLEARED (write-1-to-... actually write 0 to
                         clear: pending &= ~(val & 0x1F)).
  0x18063 display ctrl (ZX8301): b1 display off, b3 mode8, b7 base 0x28000.

IRQ line to CPU: level 2 autovector 26 whenever any pending bit is set
(the GAP/INTERFACE/TRANSMIT masks gate nothing here - on the real chip
those three only gate their own interrupt sources, and MAME's
trigger_interrupt asserts on any pending bit; matches observed ROM
behaviour). [S]
"""

import time

INT_GAP = 0x01
INT_INTERFACE = 0x02
INT_TRANSMIT = 0x04
INT_FRAME = 0x08
INT_EXTERNAL = 0x10

MASK_GAP = 0x20
MASK_INTERFACE = 0x40
MASK_TRANSMIT = 0x80

RTC_EPOCH_OFFSET = 283996800            # base 1979-01-01 vs 1970 epoch [C]


class ZX8302:
    """Functional ZX8302 model. The IPC (8049) and MDV are attached at glue."""

    def __init__(self):
        self.rtc = 0x00010000              # arbitrary power-on value [S]
        self._rtc_set = None               # staged halves of an RTC-set write
        self.rx_byte = 0                   # byte staged by the IPC over the link
        self.irq_pending = 0x00
        self.irq_mask = 0x00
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
        # transmit shifter state (MAME zx8302.cpp truth): a write to
        # $18022 loads the shifter and sets TX-full; the transmit
        # interrupt fires only when the byte has shifted out at the
        # current baud (tra_complete). In MDV mode the bytes go to the
        # microdrive write buffer and NEVER raise the interrupt.
        self.mdv_tx_count = 0                # bytes in MDV write buffer (<=2)
        self.tx_countdown = 0                # cycles until tra_complete
        self.tdr = 0                         # staged transmit byte

    # ------------------------------------------------------------- regs
    def read_reg(self, off):
        if off <= 0x03:                       # RTC 32-bit BE counter read
            return (self.rtc >> (8 * (3 - off))) & 0xFF
        if off == 0x20:                      # status
            st = self.status & 0x0E          # TX full, RX full, GAP lines
            # b0 net, b4 SER1 DTR, b5 SER2 CTS: [TBD] wire to real models
            if self.ipc is not None and self.ipc.comdata:
                st |= 0x80                   # COMDATA from the IPC
            if self.ipc is not None and self.ipc.busy:
                st |= 0x40                   # IPC busy
            return st
        if off == 0x21:                      # interrupt status
            # READ returns ONLY the pending bits 4-0 (MAME truth; the
            # old mask|pending model broke the ROM's boot-time probing
            # of $18021 - Minerva boot writes zero the mask, and the
            # old model then read back phantom set bits).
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
            # MAME zx8302.cpp: when the write line (b2) drops, the MDV
            # transmit buffer is reset and TX-full clears.
            if not (val & 0x04):
                self.mdv_tx_count = 0
                self.status &= ~0x02
            if self.mdv is not None:
                self.mdv.control(val)
            return
        if off == 0x21:                      # interrupt control
            # MAME truth: bits 7-5 set the GAP/INTERFACE/TRANSMIT
            # masks; bits 4-0 CLEAR the pending bits that are 0 in the
            # written value (pending &= ~(val & 0x1F)).
            self.irq_mask = val & 0xE0
            self.irq_pending &= ~(val & 0x1F) & 0xFF
            self.irq_pending &= 0x1F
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
        """Write to 0x18022 (transmit data), per MAME zx8302.cpp data_w().

        MDV mode (ser_mode==2): the byte fills the 2-byte microdrive
        write buffer; TX-full sets at 2 bytes; NO transmit interrupt.
        Serial/NET modes: the byte loads into the shifter, TX-full sets,
        and tra_complete (TX-full clear + INT_TRANSMIT) fires when the
        byte has shifted out at the current baud. The interrupt is NOT
        raised synchronously - Minerva's serTx scheduler and ip_txqo
        drain depend on the real inter-byte timing. [C per MAME]
        """
        if self.ser_mode == 2:               # MODE_MDV
            if self.mdv_tx_count < 2:
                self.tdr = val
                self.mdv_tx_count += 1
                if self.mdv_tx_count == 2:
                    self.status |= 0x02      # TX buffer full
            return
        self.status |= 0x02                  # TX buffer full
        self.tdr = val
        # 10 bits per async frame (start + 8 data + stop) at
        # 19200 >> baud_code, measured in emulated CPU cycles.
        baud = 19200 >> self.baud_code
        self.tx_countdown = int(7_500_000 * 10 / baud)
        if self.tx_sink is not None:
            self.tx_sink(val)

    tx_sink = None

    # ------------------------------------------------------------- time
    def advance(self, cycles, cpu_hz):
        """Advance RTC + transmit shifter. 1 RTC second per 7.5M clocks. [C]"""
        self.rtc_frac += cycles / 7_500_000.0
        while self.rtc_frac >= 1.0:
            self.rtc_frac -= 1.0
            self.rtc = (self.rtc + 1) & 0xFFFFFFFF
        if self.tx_countdown:
            self.tx_countdown -= cycles
            if self.tx_countdown <= 0:
                self.tx_countdown = 0
                self.status &= ~0x02         # TX buffer drained (tra_complete)
                self.raise_irq(INT_TRANSMIT)

    def set_rtc_from_host(self, t=None):
        """Sync RTC to host time (epoch-1979 base). Used by frontends."""
        if t is None:
            t = time.time()
        self.rtc = int(t) - RTC_EPOCH_OFFSET & 0xFFFFFFFF
