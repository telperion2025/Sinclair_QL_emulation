# Sinclair QL — curated source collection

Primary sources for the S0 reference-data pass. Every closed [TBD] in
`docs/ql/design-spec.md` must cite one of these.

## Hardware

- Sinclair QL Service Manual (HTML transcription): https://www.sinclairql.net/srv/qlsm1.html
- Sinclair QL Service Manual (PDF, OCR'd by Andy Dansby): https://oldcrap.org/wp-content/uploads/2024/05/sinclair-ql-service-manual.pdf
- Sinclair QL Service Manual (PDF, sinclairql.org mirror): https://www.sinclairql.org/djw/docs/ebooks/Sinclair%20QL%20Service%20Manual.pdf
- ZX8301 (Wikipedia): https://en.wikipedia.org/wiki/ZX8301
- Motorola 68008 (Wikipedia): https://en.wikipedia.org/wiki/Motorola_68008
- Motorola 68000 PRM/datasheet: to be linked in S0 (pin down a canonical PDF URL)

## Firmware / OS source and documentation

- Minerva ROM source (address decode, IPC driver, ZX8302 register use) — locate current canonical host during S0
- QDOS internals references (e.g., "QL Internals" / "QDOS/SMS reference manual") — pin canonical sources during S0
- IPC (8049) firmware disassembly/documentation — pin during S0

## File formats and media

- .mdv microdrive image format used by QL emulators/archives — pin canonical spec during S0
- Dilwyn Jones' QL pages (freeware/PD software archive): http://www.dilwyn.me.uk

## Emulator prior art (reference only, not to wrap)

- sQLux, uQLx, Q-Emulator, QPC, SMSQ/E — used to cross-check port semantics, never as code basis.

## Licence notes

- QL ROMs remain their owners' copyright; the README permits development-only
  storage and the frontends md5-verify pinned images by default.
- Minerva 1.98a1 is GPL freeware and bundled (`roms/Minerva_1.98a1.bin`);
  SMSQ/E redistribution terms remain [TBD] before any inclusion path.
- Emulator source code is MIT (`LICENSE`).
