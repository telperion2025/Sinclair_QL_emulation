# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Execution tracer for debugging the QL at the instruction level.

Attach with: machine._trace = make_tracer(machine, max_lines=100000)
"""


def make_tracer(machine, max_lines=1_000_000, out=None):
    """Return a cpu -> None callback that logs fetch-time PC/opcode.

    Note: qlbus calls the trace hook once per CPU scheduler chunk (default
    1000 cycles), not once per instruction, to keep tracing affordable.
    Per-instruction tracing would need the hook moved inside CPU.step().
    """
    if out is None:
        import sys
        out = sys.stdout
    lines = [0]

    def trace(cpu):
        if lines[0] >= max_lines:
            return
        op = (cpu.bus.read8(cpu.pc) << 8) | cpu.bus.read8(cpu.pc + 1)
        out.write('%06X %04X D0=%08X A7=%08X SR=%04X\n'
                  % (cpu.pc, op, cpu.d[0], cpu.a[7], cpu.sr))
        lines[0] += 1

    return trace
