# Screenshots

PNG captures produced by the headless frontend and pinned Minerva 1.98a1 ROM.
They are deterministic: the RTC callback is disabled and input is injected
through `QLMachine.type_line()`.

| File | Contents |
|---|---|
| `01-boot.png` | Minerva boot screen, 100 frames after reset |
| `02-superbasic-prompt.png` | SuperBASIC prompt after the 800-frame boot wait |
| `03-print-hello.png` | `print "hello, world"` typed and executed |
| `04-mdv-dir.png` | `dir mdv1_` on the bundled `resources/mdv/ABA245.mdv` real cartridge dump |
| `05-spaceinv.png` | freeware Space Invaders (`resources/mdv/SPACEINV.MDV`) autobooted from mdv1_boot, scripted SPACE keypresses during the play field (milestone 45) |

The first image is 512x256 (monitor-mode boot display); the rest are 256x256
(QDOS console mode). The MDV capture shows the real medium name and files
listed after `repair_image()` normalises the FS-tool checksums. The
`At line 4;1 out of range` message near the top comes from the cartridge's
own `boot` program, not from the emulator or `DIR`.
