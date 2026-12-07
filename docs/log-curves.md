[English](log-curves.md) | [简体中文](log-curves.zh-CN.md)

# Architecture & Technical Notes

`zf-log.wlm` is a freestanding AArch64 Fenestra SDK module (`entry_abi=1`, zero relocations, `-mgeneral-regs-only`) targeting stock **Nikon Zf C 3.01**.

## 1. DRAM Cave Layout (`0x412BE000..0x412C7FFF`)

The module uses 6 contiguous 4 KiB pages (22,240 bytes) inside an all-zero DRAM cave region at `0x412BE000`:

| Offset | Size | Purpose |
| --- | --- | --- |
| `+0x0000` | `0x0080` | `ZfLogStateHead` (`+0x00..+0x27`), lock-free `B`-chain pointers (`+0x28/+0x30/+0x38`), `sel_dirty` (`+0x40`) |
| `+0x0080` | `0x1C80` | EL1 hook handlers (ISP, metadata, View Assist, icon/text lookup, Screen `0x10D` enter/OK) |
| `+0x1D00` | `0x0900` | Runtime clone slot for `M1` matrix builder (`0x410DE900`, `0x8E4` B) — zero in `.wlm` |
| `+0x2600` | `0x0900` | Runtime clone slot for `M2` matrix builder (`0x410DF37C`, `0x864` B) — zero in `.wlm` |
| `+0x2F00` | `0x1600` | Calibrated ISP LUTs (`RGB_LUT1`, `NLG_GAMMA`, `M1`, `M2`, `CPXS` for S-Log3 & Log3G10) |
| `+0x4500` | `0x0300` | View Assist 3×3 matrices, Curve-B LUTs, and pointer table |
| `+0x4800` | `0x0300` | ProRes 422 `udta`/`meta` descriptors and Picture Control / label strings |
| `+0x4B00` | `0x0300` | Extended Screen `0x10D` `tone_rows` (11 × 44 B, rows 0..8 cloned on camera, rows 9..10 = `0x3091`/`0x3092`) + `tone_trans` (11 × 8 B) |
| `+0x4E00` | `0x08E0` | Clean-room 8-bit grayscale badge PNGs (`0x7015..0x7018`, also intercepting `0x0A7C`/`0x0A7D`) |

### Dynamic `M1` / `M2` Cloning (Zero Firmware `.text` in Repo)

No firmware instructions are embedded in `src/zf_log_payload.h` or `zf-log.wlm`. At initialization, the EL0 state machine binds stock firmware `memcpy` (`0x4123D580`) via `FX_BIND_FUNCTION`, copies the `M1` (`0x410DE900`, `0x8E4` B) and `M2` (`0x410DF37C`, `0x864` B) functions into the cave clone slots, patches 4 branch targets (`M1 +0x4F0/+0x8C8/+0x3D8`, `M2 +0x634`) via `FX_MACHINE_WRITE`, and flushes D-cache + I-cache before activating any hooks.

## 2. Bound Sites & Safety Rules

- **Baked-Log Guard (Read-Only First)**: Immediately after opening `core.machine`, the module reads `0x43E9E2CC`. On stock C 3.01 this word is `2`; if it differs, the module sets status to `Blocked (baked Log EG)` and publishes its read-only UI without writing any memory.
- **Idle Gate & Settle**: Waits until `MOVIE_WORK` (`0x0A03308BF0`), `CAPTURE_WORK` (`0x0A0474D52C`), and `MOVIE_OUTSTANDING` (`0x0A03308CE0`) are all zero, then defers 10 ticks before chaining icon hooks.
- **Cold-Boot Zeroing & Reload Preservation**: Before uploading the cave payload, the module reads `*(uint32_t *)0x412BE000`. On cold boot (`!= 0x3847465A`), upload starts at offset `0x00` so uninitialized DRAM in `+0x00..+0x7F` (including the `B`-chain slots at `+0x28/+0x30`) is explicitly zeroed; on hot reload (`== 0x3847465A`), upload starts at offset `0x80` to preserve active `B`-chain slots.
- **Hook Inventory**:
  - **28 `.text` hooks** (ISP `M1`/`M2`/`CPXS`/`NLG`/`RGB`, `MOV` close & ProRes 422 `udta`/`meta`, Tone Mode labels, View Assist matrix/curves/cache/playback/parse/label/Live View display, and Live View icon producer `0x404264B0` installed last).
  - **6 `.data` function-pointer hooks** (`NCTG` tag `0x26` write/serialize/parse, tag `0x31` gamut write gated on `depth != 12`, Picture Control name, and Tone Mode menu refresh for rows `0x2F77`/`0x2F7A`).
  - **2 lock-free `B`-chained icon hooks** (`0x40338A1C` and `0x40338AEC`) serving virtual icon IDs `0x7015..0x7018`.
- **Clean Restore Order**: On **Off (N-Log)** or `FX_EVENT_STOP`, `live` is cleared to `0`, the 6 `.data` pointers are restored in descending order, the 28 `.text` hooks are restored in descending order (removing the Live View icon producer first), and `VA_CB_WORD` (`0x0A02F84BE4` byte 1) is invalidated to `0xFF` to refresh View Assist state.

## 3. Coexistence

- Disjoint cave: `0x412BE000..0x412C7FFF` (no overlap with `zf-topscreen`, `zf-burst-precapture`, or `zf-crop`).
- Disjoint virtual icon IDs: `0x7015..0x7018` (chained through `0x40338A1C` / `0x40338AEC`, preserving any previously chained module).
- Persistence file: `/FENESTRA/zflg.sel` (single-file atomic rewrite via `src/zf_sel.h`).
