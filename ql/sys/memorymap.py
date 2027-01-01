# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""QL system memory map (68008 1MB address space, MAME-faithful decode). [C]

Layout (from MAME ql.cpp + Sinclair Service Manual):
  0x00000-0x0BFFF  16KB QDOS ROM, mirrored 3x
  0x0C000-0x0FFFF  Cartridge window (open bus when no cart)
  0x10000-0x17BFF  ROM mirror
  0x18000-0x1BFFF  ZX8302 I/O block (registers at 0x18000-0x18063, mirrored)
  0x1C000-0x1FFFF  ROM mirror
  0x20000-0x3FFFF  128KB RAM
  0x40000-0xFFFFF  Open bus (reads 0x00 / no-op writes, per QL bus behaviour)

The ROM is NEVER committed to the repo. It is loaded from a user-supplied
file at runtime (see ql/sys/rom.py and roms/ROM_README.md).
"""

ROM_SIZE = 0x4000                 # standard 16KB QDOS ROM
ROM_REGION = 0xC000               # full ROM space 0x00000-0x0BFFF
CART_BASE = 0x0C000
IO_BASE = 0x18000
IO_SIZE = 0x400
RAM_BASE = 0x20000
RAM_SIZE = 0x20000                # 128KB
SCREEN_BASE = RAM_BASE            # ZX8301 fetches display from RAM
SPACE = 0x100000                  # 68008 address space

# ZX8302 register offsets from IO_BASE [C]
REG_RTC_R = 0x00                   # 0x18000/01: RTC read (32-bit BE counter)
REG_RTC_W = 0x02                  # 0x18002/03: RTC set (stub)
REG_TXCTRL_W = 0x02               # 0x18002: transmit control write
REG_IPC_CMD_W = 0x03              # 0x18003: IPC command write
REG_STATUS_R = 0x20               # 0x18020: status read
REG_MDVCTRL_W = 0x20              # 0x18020: microdrive control write
REG_IRQ_R = 0x21                   # 0x18021: interrupt status read
REG_IRQACK_W = 0x21                # 0x18021: interrupt acknowledge write
REG_MDV1_R = 0x22                  # 0x18022: microdrive track 1 data
REG_MDV2_R = 0x23                  # 0x18023: microdrive track 2 data
REG_DATA_W = 0x22                  # 0x18022: transmit data write
REG_VDCTRL_W = 0x63               # 0x18063: ZX8301 display control


class MemoryMap:
    """Address decode for the QL. Owns ROM/RAM images; I/O delegated to zx8302."""

    def __init__(self, zx8302):
        self.rom = bytearray(ROM_SIZE)
        self.rom_size = ROM_SIZE
        self.cart = None                     # bytearray or None
        self.ram = bytearray(RAM_SIZE)
        self.zx8302 = zx8302
        self.rom_loaded = False
        self.on_ram_access = None            # ZX8301 contention hook [S]
        self.cpu = None                      # set by QLMachine for wait states

    def load_rom(self, data):
        if len(data) not in (ROM_SIZE, ROM_REGION):
            raise ValueError(
                'ROM must be 0x4000 (16KB) or 0xC000 (48KB) bytes, '
                'got 0x%x' % len(data))
        self.rom = bytearray(data)
        self.rom_size = len(data)
        self.rom_loaded = True

    # ------------------------------------------------------------ decode
    def _rom_at(self, addr):
        # 16KB images mirror 3x across the 48KB ROM region (standard
        # QL); 48KB dumps (AH/PM/Minerva preservation images) fill it
        # exactly.
        return self.rom[addr % self.rom_size]

    def read8(self, addr):
        addr &= 0xFFFFF
        if addr < CART_BASE:
            return self._rom_at(addr)
        if addr < 0x10000:
            return self.cart[addr - CART_BASE] if self.cart else 0x00
        if addr < IO_BASE:
            return self._rom_at(addr)             # ROM mirror 0x10000-0x17FFF
        if addr < IO_BASE + IO_SIZE:
            return self.zx8302.read_reg(addr & (IO_SIZE - 1))
        if addr < RAM_BASE:
            return self._rom_at(addr)             # ROM mirror 0x1C000-0x1FFFF
        if addr < RAM_BASE + RAM_SIZE:
            if self.on_ram_access is not None and self.cpu is not None:
                self.on_ram_access(self.cpu)
            return self.ram[addr - RAM_BASE]
        return 0x00                           # open bus

    def write8(self, addr, val):
        addr &= 0xFFFFF
        val &= 0xFF
        if addr < CART_BASE or (IO_BASE + IO_SIZE <= addr < RAM_BASE):
            return                            # ROM: no-op
        if addr < 0x10000:
            if self.cart is not None:
                self.cart[addr - CART_BASE] = val
            return
        if addr < IO_BASE + IO_SIZE:
            self.zx8302.write_reg(addr & (IO_SIZE - 1), val)
            return
        if addr < RAM_BASE + RAM_SIZE:
            if self.on_ram_access is not None and self.cpu is not None:
                self.on_ram_access(self.cpu)
            self.ram[addr - RAM_BASE] = val
