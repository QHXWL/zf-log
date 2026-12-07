[English](README.md) | [简体中文](README.zh-CN.md)

# zf-log

A standalone [Fenestra](https://github.com/WonderLantern/Fenestra) runtime module (`zf-log.wlm`) for the **Nikon Zf (C 3.01)** that adds calibrated **Sony S-Log3 / S-Gamut3.Cine** and **RED Log3G10 / REDWideGamutRGB** log recording, matched **View Assist** (Live View + Playback), and native **Tone Mode** menu relabeling & Live View badges — without modifying the stock firmware image.

<p align="center">
  <img src="docs/images/log-plugin-menu.png" alt="Fenestra Log Curves plugin menu" width="46%" />
  <img src="docs/images/log3g10-tone-mode.png" alt="Native Tone Mode menu showing Log3G10" width="46%" />
</p>

## Features

- **Calibrated ISP Log Curves**: Replaces the stock 10-bit `N-Log` slot with mathematically calibrated **S-Log3 / S-Gamut3.Cine** or **RED Log3G10 / REDWideGamutRGB** (`M1` 3×3 matrix, 4-column `RGB_LUT1`, `NLG_GAMMA`, `M2`, and `CPXS` tables).
- **Unified View Assist (Live View & Playback)**: Automatically switches the camera's built-in View Assist 3D/1D monitoring pipeline to a matched Rec.709 transform for S-Log3 or Log3G10 in Live View and per-clip Playback, with an independent **Auto / Off** toggle in the Fenestra menu.
- **Native Metadata & NLE Auto-Detection**:
  - Writes accurate `colr` / `NCTG` metadata (`0x26`, `0x27`, `0x31`, Picture Control name) so DaVinci Resolve, Premiere Pro, and Final Cut Pro identify S-Log3 and Log3G10 clips directly.
  - Preserves 12-bit RAW metadata invariants when shooting 12-bit RAW formats.
  - Updates ProRes 422 `udta`/`meta` atoms for both S-Log3 and Log3G10.
- **Native `>` Tone Mode Submenu & Badges**: Adds selectable **S-Log3** and **Log3G10** rows directly inside the native **Video File Type → `>` Tone Mode** submenu (`SDR` / `HLG` / `N-Log` / `S-Log3` / `Log3G10`), updates the parent Video File Type summary label, stays 2-way synced with the Fenestra menu, and intercepts `0x0A7C`/`0x0A7D` so Live View, EVF, HDMI, `i`-Menu, Info Display, and Playback all display the matching `[N-LOG]`, `[S-Log3]`, or `[Log3G10]` badge.
  - Stock Zf C 3.01 ships only `[N-LOG]` (`0x0A7C`/`0x0A7D`) icons. Clean-room procedural `[S-Log3]` and `[Log3G10]` badges are bundled by default; builders who own a Nikon ZR 2.00 firmware image may optionally pass `--zr-eg /path/to/zr-c200.eg.bin` to `tools/generate_payload.py` to use Nikon's official `[Log3G10]` icons while keeping the custom `[S-Log3]` badge.
- **Persistent Selection**: Saves your Log Mode and View Assist selection to `/FENESTRA/zflg.sel` on the SD card and restores it automatically at boot.
- **Safe Self-Disable & Clean Restore**: Runs a read-only preflight check first and self-disables cleanly if the camera already has a baked Log firmware patch installed. Switching to **Off (N-Log)** or stopping the module restores all hooked firmware instructions and data pointers in reverse order.

## Compatibility

- **Camera & Firmware**: Stock **Nikon Zf** running firmware **C 3.01**
- **Fenestra Runtime**: `WonderLantern/Fenestra` `v0.1.0-2-g67ca45f` (commit `67ca45f`), target `zf-c301`
- **Coexistence**: Uses an isolated DRAM cave (`0x412BE000..0x412C7FFF`, 6 pages used) and lock-free `B`-chained icon hooks (`0x40338A1C`, `0x40338AEC`), compatible with [zf-topscreen](https://github.com/QHXWL/zf-topscreen), [zf-burst-precapture](https://github.com/QHXWL/zf-burst-precapture), and [zf-crop](https://github.com/QHXWL/zf-crop).

## Installation

1. Copy `zf-log.wlm` from the [Releases](../../releases) page (or build it from source below) into the `/FENESTRA/` folder on your SD card.
   - **macOS users**: Strip AppleDouble resource forks (`._*`) so the camera does not attempt to load metadata stubs:
     ```sh
     COPYFILE_DISABLE=1 cp -X build/zf-log.wlm /Volumes/<CARD>/FENESTRA/
     rm -f /Volumes/<CARD>/FENESTRA/._*
     ```
2. Power on the Nikon Zf and open **Fenestra → Log Curves**.
3. Choose **Log Mode** (`Off (N-Log)`, `S-Log3`, or `Log3G10`) and **View Assist** (`Auto` or `Off`).
4. In the camera's native **Movie Shooting Menu → Tone Mode**, select `S-Log3` or `Log3G10` (the relabeled `N-Log` slot) when shooting 10-bit video.

## Building from Source

Requires an AArch64 freestanding GNU toolchain (`aarch64-linux-gnu-gcc` + GNU Binutils 2.42+), Python 3.10+ with `capstone`, and a local checkout of `WonderLantern/Fenestra` (`v0.1.0-2-g67ca45f`, commit `67ca45f`).

```sh
# 1. (Optional) Verify or regenerate clean-room Live View badge PNGs
python3 tools/generate_icons.py --check

# 2. Generate src/zf_log_payload.h (optional --eg verifies all 34 stock preimages)
python3 tools/generate_payload.py --eg /path/to/zf-c301.eg.bin

# 3. Build build/zf-log.wlm (runs 6 safety gates: 0 relocs, entry_abi=1, 0 FP/SIMD, UI font check)
python3 tools/build_wlm.py \
  --fenestra /path/to/Fenestra \
  --eg /path/to/zf-c301.eg.bin

# 4. Run verification tests (clean-room, or with ZF_EG_PATH for preimage verification)
python3 tests/test_zf_log.py
ZF_EG_PATH=/path/to/zf-c301.eg.bin python3 tests/test_zf_log.py
```

## Technical Documentation

See [docs/log-curves.md](docs/log-curves.md) for the cave memory layout, runtime hook table, M1/M2 dynamic cloning, and restore order.

## License

Licensed under [CC BY-NC-SA 4.0](LICENSE) with the [Commercial Photography Permission](EXCEPTIONS.md). See [NOTICE.md](NOTICE.md) for attribution and clean-room asset disclosures.

## Disclaimer

This is an unofficial, independent project. It is **not affiliated with, authorised, or endorsed
by Nikon Corporation** or by the Fenestra / WonderLantern authors. "Nikon" and "Zf" are trademarks
of their owners and are used only to describe compatibility.

This repository contains no Nikon firmware, no decrypted or modified firmware images, and no
Nikon code; it contains only original source code, procedurally generated clean-room badge icons,
calibrated mathematical LUTs, the minimal instruction words and addresses needed to verify the
bound sites, and documentation. You must supply your own camera and firmware.

The software is provided **as is, without warranty of any kind**. Modifying camera firmware
behaviour can void your warranty, damage data, or make the camera malfunction. You are solely
responsible for any use. Do not use it on a camera you cannot afford to have fail.
