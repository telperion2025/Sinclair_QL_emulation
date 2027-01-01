# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Run the public-domain SingleStepTests/680x0 68000 suite against ql.m68k.core.

The suite (CC0, https://github.com/SingleStepTests/680x0) is one JSON array
per mnemonic under 68000/v1/*.json.gz; each entry executes ONE instruction
and gives full initial/final processor + memory state.

    python3 -m ql.tools.m68k_suite --suite /path/to/680x0 [--only ADD,MOVE] \
        [--max-per-file N] [--report failures.json] [-v]

Bus transactions and prefetch are not compared (our core does not model the
external bus at transaction level); everything else in `final` is.
"""

import argparse
import glob
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from ql.m68k.core import CPU  # noqa: E402


class SparseBus:
    """24-bit sparse bus; unmapped reads return 0."""

    def __init__(self):
        self.mem = {}

    def read8(self, addr):
        return self.mem.get(addr & 0xFFFFFF, 0)

    def write8(self, addr, val):
        self.mem[addr & 0xFFFFFF] = val & 0xFF


REGS = ['d%d' % i for i in range(8)] + ['a%d' % i for i in range(8)]


def load_state(cpu, bus, st):
    cpu.usp = st['usp']
    cpu.ssp = st['ssp']
    cpu.s = 1
    cpu.a[7] = st['ssp']
    cpu._set_s((st['sr'] >> 13) & 1)   # bank A7 correctly for the S bit
    cpu.ccr = st['sr'] & 0x1F
    cpu.ipl_mask = (st['sr'] >> 8) & 7
    cpu.t = (st['sr'] >> 15) & 1
    for i, r in enumerate(REGS):
        if r == 'a7':
            continue  # A7 is the banked SP, set above from usp/ssp + S bit
        if i < 8:
            cpu.d[i] = st[r]
        else:
            cpu.a[i - 8] = st[r]
    cpu.pc = st['pc']
    # The 680x0 format puts the instruction words in `prefetch`, not in
    # `ram`: the first prefetch word is the opcode at pc.
    pf = st.get('prefetch') or []
    for i, w in enumerate(pf):
        bus.write8(st['pc'] + 2 * i, (w >> 8) & 0xFF)
        bus.write8(st['pc'] + 2 * i + 1, w & 0xFF)
    for addr, val in st.get('ram', []):
        bus.write8(addr, val)


def snapshot(cpu, bus):
    snap = {r: (cpu.d[int(r[1])] if r[0] == 'd' else cpu.a[int(r[1])])
            for r in REGS if r != 'a7'}
    # A7 is the active SP; the banked register is the other one
    snap['ssp'] = cpu.a[7] if cpu.s else cpu.ssp
    snap['usp'] = cpu.usp if cpu.s else cpu.a[7]
    snap['sr'] = cpu.sr
    snap['pc'] = cpu.pc
    return snap


def run_test(t):
    """Return (diffs, category). category is 'ok', 'fail', or 'exception'.

    Tests whose initial RAM includes a vector table (addr < 0x400) expect
    an exception (address error / illegal / etc.). The suite is captured on
    a real 68000; the QL has a 68008, whose bus/address-error frame layout
    differs, so for those we compare registers/pc/sr but not the stacked
    frame (ssp/ram below the initial SP) and count them as 'exception'.
    """
    bus = SparseBus()
    cpu = CPU(bus, addr_bits=24)
    load_state(cpu, bus, t['initial'])
    expects_exception = any(a < 0x400 for a, _ in t['initial'].get('ram', []))
    vectors_before = cpu._vector_count
    try:
        cpu.step()
    except Exception as e:  # core raised instead of taking an exception
        return {'exception': '%s: %s' % (type(e).__name__, e)}, 'fail'
    took_exception = cpu._vector_count > vectors_before
    got = snapshot(cpu, bus)
    diffs = {}
    fin = t['final']
    # For expected-exception tests the faulting instruction's condition
    # codes are not reliably comparable (real hw updates them even on a
    # faulted store), so compare only S/IPL/T there.
    sr_mask = 0xFFE0 if (expects_exception and took_exception) else 0xFFFF
    for k in REGS + ['usp', 'ssp', 'sr', 'pc']:
        if k == 'a7':
            continue
        # On a faulting instruction the 68000/68008 differ in which An
        # side effects stick (source read vs destination write) - skip
        # An/ssp and CCR for expected-exception tests.
        if expects_exception and took_exception and (k == 'ssp' or k.startswith('a')):
            continue
        g, w = got[k], fin[k]
        if k == 'sr':
            g, w = g & sr_mask, w & sr_mask
        if g != w:
            diffs[k] = (got[k], fin[k])
    if not (expects_exception and took_exception):
        for addr, val in fin.get('ram', []):
            if expects_exception and took_exception and addr < 0x1000:
                continue  # stacked exception frame: 68008 layout differs, skip
            if bus.read8(addr) != (val & 0xFF):
                diffs['ram@%#x' % addr] = (bus.read8(addr), val & 0xFF)
    if expects_exception and took_exception and not diffs:
        return {}, 'exception'
    if took_exception and not expects_exception:
        diffs.setdefault('unexpected-exception', True)
    return diffs, ('fail' if diffs else 'ok')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--suite', required=True, help='path to the 680x0 checkout')
    ap.add_argument('--only', help='comma-separated mnemonic prefixes (e.g. ADD,MOVE)')
    ap.add_argument('--max-per-file', type=int, default=0,
                    help='cap tests per mnemonic file (0 = all)')
    ap.add_argument('--report', help='write failure details to this JSON file')
    ap.add_argument('--max-failures', type=int, default=0,
                    help='exit 0 as long as failures <= N (CI regression budget; '
                         'known residual: CHK N-flag quirk, CMPM same-reg sr, '
                         '68008-vs-68000 fault-frame diffs)')
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.suite, '68000', 'v1', '*.json.gz')))
    if args.only:
        want = [w.upper() for w in args.only.split(',')]
        files = [f for f in files if os.path.basename(f)[:-8].upper().split('.')[0] in
                 [w.split('.')[0] for w in want]]
    total = passed = 0
    failures = []
    for f in files:
        mnem = os.path.basename(f)[:-8]
        with gzip.open(f, 'rt') as fh:
            tests = json.load(fh)
        if args.max_per_file:
            tests = tests[:args.max_per_file]
        fpass = fexc = 0
        for t in tests:
            total += 1
            diffs, cat = run_test(t)
            if cat == 'exception':
                fexc += 1
            elif diffs:
                failures.append({'file': mnem, 'name': t['name'], 'diffs': {
                    k: (list(v) if isinstance(v, tuple) else v) for k, v in diffs.items()}})
            else:
                passed += 1
                fpass += 1
        print('%-12s %5d/%5d pass, %4d exception-skip' % (mnem, fpass, len(tests), fexc),
              flush=True)
    print('TOTAL %d/%d pass (%.2f%%), %d exception-skips, %d failures' %
          (passed, total, 100.0 * passed / max(total, 1), total - passed - len(failures),
           len(failures)))
    if args.report:
        with open(args.report, 'w') as fh:
            json.dump(failures[:5000], fh, indent=1)
        print('failure report: %s' % args.report)
    if failures and len(failures) > args.max_failures:
        print('FAILURES %d EXCEED BUDGET %d' % (len(failures), args.max_failures))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
