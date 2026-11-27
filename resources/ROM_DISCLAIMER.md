# ROM images in `resources/` — copyright notice and disclaimer

The ROM binaries in this folder (PM.ROM, ah.rom, minerva197.rom,
thor636.rom, mgrom.zip and the copies under `pmrom/`) are copyrighted
firmware, contributed by the repository owner for preservation,
documentation and emulator-conformance purposes.

## Geographic restriction [C]

Per the Sinclair QL ROM distribution page (sinclairql.net/djw/qlrom/):

- **Sinclair QL ROMs (JS, JM, PM, AH and variants) were released for
  use in Europe.** North-American use rights are held by Paul Holmgren
  and Frank Davis. If you are in North America and want to run one of
  the Sinclair ROMs, check with the rights holders first.
- **Minerva is explicitly released for free distribution and use with
  emulators worldwide**, including North America.

## Recommendation

For emulation work — especially outside Europe — use **Minerva**
(`minerva197.rom` here, md5 `fe775ffe55f4601c90f893a0a179913a`). It is
licence-clear worldwide, it is technically the best QL ROM (faster,
fixed bugs, better startup diagnostics), and it is the ROM this
project's conformance tests target first.

The ROM binaries are otherwise never required to build or test the
emulator: the core and all unit tests run ROM-free, and the headless
frontend accepts any user-supplied ROM image.
