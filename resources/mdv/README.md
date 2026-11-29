# Microdrive cartridge images

Committed under the repo's ROM and disk-image policy (README.md:
images may be committed purely for development; presumed abandonware
unless informed otherwise).

## ABA245.mdv

- 174,930 bytes (255 x 686), md5 `e87917e2b7d5a645335b01de389ed316`.
- Medium name `ABA_2.45`, 215 used sectors: German Psion Abacus v2.45
  microdrive cartridge (files: `boot`, `Abacus`, `ABBA_HOB`, ...).
- Source: `aba245_mdv.zip` on the Sinclair QL Psion software page,
  archive.org item `SinclairQLHomepage`
  (`https://ia801404.us.archive.org/0/items/SinclairQLHomepage/psions/aba245_mdv.zip`,
  mirrored at dilwyn.qlforum.co.uk/psions/).
- FS-tool caveat applies [S: docs/ql/mdv-format.md]: 40/255 sectors
  carry non-ROM checksums; `QLMachine.attach_mdv()` repairs them on
  load by default. Milestone 39 conformance dump.
