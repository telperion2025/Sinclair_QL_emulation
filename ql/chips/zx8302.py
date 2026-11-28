"""ZX8302 ULA: RTC, status, interrupt control, IPC link, MDV control. [C]

Register facts from MAME zx8302.cpp + Minerva m/inc/pc + int2.asm:
  0x18000/01 RTC read  : 32-bit big-endian seconds counter (base 1979).
                         RTC set handshake [C: Minerva m/inc/pc]: a write to
                         0x18000 resets the counter to zero; writes to 0x18001
                         increment selected bytes (zero bit 4 -> MSB, zero
                         bits 3-1 -> lesser bytes; bits 7-5/0 ignored; a
                         byte whose lower neighbour has its sign bit set
                         cannot be incremented directly, only via carry).
  0x18020 status read  : b0 net, b1 TX full, b2 RX full, b3 MDV GAP,
                         b4 SER1 DTR, b5 SER2 CTS, b6 IPC busy,
                         b7 COMDATA answer bit from the IPC link.
  0x18021 pc_intr      : read = pending bits 4-0 (b0 EXTERNAL, b1 GAP,
                         b2 INTERFACE, b3 TRANSMIT, b4 FRAME) [C MAME];
                         write: bits 7-5 set the transmit/interface/gap
                         MASKs, and a SET bit in bits 4-0 CLEARS that
                         pending interrupt [C: MAME irq_acknowledge_w].
                         FRAME and EXTERNAL have NO mask: they are always
                         enabled [C: int2.asm dispatch + pc.inc]. Minerva
                         keeps the written value in the sv_pcint shadow.
  0x18063 display ctrl (ZX8301): b1 display off, b3 mode8, b7 base 0x28000.

IRQ line to CPU: every ZX8302 interrupt reaches the 68008 at level 2
(autovector 26) [C: MAME single IPL line for the chip].
"""

import time

INT_GAP = 0x01
INT_INTERFACE = 0x02
INT_TRANSMIT = 0x04
INT_FRAME = 0x08
INT_EXTERNAL = 0x10

# Write $18021 bits 7-5 gate transmit/interface/gap. The FRAME and
# EXTERNAL interrupts are always enabled (no mask bit) [C: MAME zx8302 +
# Minerva int2.asm: "lsl.b #4 / bcs exint / bmi frint"].
MASK_GAP = 0x20
MASK_INTERFACE = 0x40
MASK_TRANSMIT = 0x80

RTC_EPOCH_OFFSET = 283996800            # base 1979-01-01 vs 1970 epoch [C]


class ZX8302:
    """Functional ZX8302 model. The IPC (8049) and MDV are attached at glue."""

    def __init__(self):
        self.rtc = 0x00010000              # arbitrary power-on value [S]
        self.rx_byte = 0                   # byte staged by the IPC over the link
        self.irq_pending = 0x00
        self.irq_mask = 0x00                 # transmit/interface/gap masks
        self.status = 0x00
        # transmit control (0x18002) [C]
        self.baud_code = 0                  # 19200 >> code
        self.ser_mode = 0                   # b3-4: SER1/SER2/MDV/NET
        # microdrive control (0x18020 write) [C]
        self.mdv = None                     # attached Microdrive object
        self.ipc = None                     # attached IPC8049 object
        self.rtc_frac = 0.0                 # sub-second accumulator [S]
        self.on_frame_irq = None            # callable(cpu) set by glue
        self.on_irq_change = None           # callable() set by the machine

    # ------------------------------------------------------------- regs
    def _wire_mdv(self):
        """Lazily wire the attached Microdrive's gap callback to this
        chip (attachment sites assign zx8302.mdv directly)."""
        if self.mdv is not None and self.mdv.on_gap is None:
            self.mdv.on_gap = self._mdv_gap_irq

    def _mdv_gap_irq(self):
        """Gap level rising edge: raise the gap interrupt if its mask
        is enabled [C: MAME zx8302 gap_w trigger condition]."""
        if self.irq_mask & MASK_GAP:
            self.raise_irq(INT_GAP)

    def _mdv_status_bits(self):
        """(gap, rxrd) from the drive, or (1, 0) with no drive [C].
        Reads advance the tape to the current cycle first: the ROM's
        read_byt/endgp loops poll this register in tight loops and the
        pair delivery must progress between polls [C: MAME advances
        per bit timer tick; our lazy-sync equivalent]."""
        if self.mdv is None:
            return 1, 0
        self._wire_mdv()
        self.mdv.sync()
        return self.mdv.status_bits()

    def read_reg(self, off):
        if off <= 0x03:                       # RTC 32-bit BE counter read
            return (self.rtc >> (8 * (3 - off))) & 0xFF
        if off == 0x20:                      # status read (pc_ipcrd)
            # b3 pc..gap "set normally, or gap is present on running
            # mdv" [C: Minerva inc/pc]: driven by the drive's gap level
            # (no cartridge / motor off = continuous gap). b2 pc..rxrd
            # "microdrive read buffer ready" [C inc/pc] = the ZX8302 RX
            # latch from the byte-pair stream [C: MAME]. b1/b0 come from
            # the serial/IPC stubs.
            gap, rxrd = self._mdv_status_bits()
            st = (self.status & 0x03) | (rxrd << 2) | (gap << 3)
            # b4 SER1 DTR, b5 SER2 CTS: [TBD] wire to a serial port model
            if self.ipc is not None:
                if self.ipc.comdata:
                    st |= 0x80               # COMDATA answer bit from IPC
                if self.ipc.busy:
                    st |= 0x40               # IPC busy (bit consumed yet)
            return st
        if off == 0x21:                      # interrupt pending (pc_intr)
            return self.irq_pending & 0x1F   # masks are write-only [C MAME]
        if off == 0x22:
            if self.mdv is not None:
                self._wire_mdv()
                return self.mdv.read_track(1)
            return 0
        if off == 0x23:
            if self.mdv is not None:
                self._wire_mdv()
                return self.mdv.read_track(2)
            return 0
        return 0x00                          # open register [S]

    def write_reg(self, off, val):
        if off == 0x00:
            # RTC set step 1: writing ANYTHING to pc_clock resets the
            # running counter to zero [C: Minerva m/inc/pc "writing anything
            # here resets the clock"].
            self.rtc = 0
            self.rtc_frac = 0.0
            return
        if off == 0x01:
            # RTC set step 2: bytes written to pc_clock+1 increment
            # selected bytes of the current time [C: Minerva m/inc/pc]:
            #   a zero in bit 4    -> increment the MSB (read at $18000)
            #   a zero in bits 3-1 -> increment the bytes of lesser
            #                          significance (bit 3 -> byte 2, ...)
            # Bits 7-5 and 0 are not significant. And: "as soon as the sign
            # bit of a byte is set, the next more significant byte can no
            # longer be incremented directly, only by propagation of
            # carry" -> a direct increment of byte n is IGNORED while
            # byte n-1 has its sign bit set [S: gate per pc.inc; the exact
            # carry-chain behaviour past 0xFF stays [TBD] until ROM
            # conformance, plain binary carry is implemented here].
            for bit, idx in ((4, 3), (3, 2), (2, 1), (1, 0)):
                if val & (1 << bit):
                    continue               # set bit = byte not selected
                if idx > 0 and (self.rtc >> (8 * (idx - 1))) & 0x80:
                    continue               # gated by lower byte's sign bit
                carry, i = 1, idx
                while carry and i < 4:
                    b = ((self.rtc >> (8 * i)) & 0xFF) + 1
                    self.rtc = (self.rtc & ~(0xFF << (8 * i))) | ((b & 0xFF) << (8 * i))
                    carry = 1 if b > 0xFF else 0
                    i += 1
            return
        if off == 0x02:                      # transmit control
            self.baud_code = val & 0x07
            self.ser_mode = (val >> 3) & 0x03
            return
        if off == 0x03:                      # IPC link bit (pc_ipcwr)
            if self.ipc is not None:
                self.ipc.link_write(val)
            return
        if off == 0x20:                      # microdrive control
            if self.mdv is not None:
                self._wire_mdv()
                was_running = self.mdv.motor
                self.mdv.control(val)
                # No-medium gap law: a selected drive with no cartridge
                # presents a continuous gap, latching the gap interrupt
                # (pending bit 0, masked by $18021 bit 5) at motor start
                # [C: Minerva inc/pc pc..gap; MAME microdrv "selected,
                # no cartridge, gap set"]. Cartridge-present gaps come
                # from the byte-pair tape model via on_gap [C: MAME].
                if not was_running and self.mdv.motor and self.mdv.cart is None:
                    self._mdv_gap_irq()
            return
        if off == 0x21:                      # interrupt acknowledge
            # bits 7-5 gate transmit/interface/gap; writing a SET bit in
            # bits 4-0 CLEARS that pending interrupt [C: MAME irq_acknowledge_w]
            self.irq_mask = val & 0xE0
            self.irq_pending &= ~(val & 0x1F)
            if self.on_irq_change is not None:
                self.on_irq_change()
            # The gap interrupt REGENERATES as long as the gap level is
            # present and the mask is enabled - Minerva relies on this
            # [C: MAME zx8302 irq_acknowledge_w].
            gap, _rxrd = self._mdv_status_bits()
            if (self.irq_mask & MASK_GAP) and gap:
                self.raise_irq(INT_GAP)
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
        if self.on_irq_change is not None:
            self.on_irq_change()

    def clear_irq(self, bit):
        self.irq_pending &= ~bit & 0x1F
        if self.on_irq_change is not None:
            self.on_irq_change()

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
