zf-log — Copyright (C) 2026 QHXWL.

This project is licensed under the Creative Commons Attribution-NonCommercial-ShareAlike 4.0
International License (see LICENSE), together with the Fenestra Commercial Photography Permission
(see EXCEPTIONS.md).

Third-party credits and dependencies:
- Fenestra SDK headers and runtime (WonderLantern/Fenestra, CC BY-NC-SA 4.0 with the same
  commercial photography permission) are required to compile zf-log.wlm, and are NOT included
  in this repository.
- Log curve pipeline architecture, View Assist, and per-clip playback concepts are inspired by
  RdWing/z63patch and community Nikon EXPEED 7 Log colour science research
  (XinmiaoZhao/NikonFirmwarePatch).

Non-affiliation:
This project is independent and unofficial. It is not affiliated with, authorised by, or endorsed
by Nikon Corporation, RED Digital Cinema, Sony Group Corporation, Apple Inc., or the Fenestra /
WonderLantern authors. The Fenestra authors have not reviewed or endorsed this module. All
trademarks belong to their respective owners and are used solely to describe compatibility.

Verification artifacts and clean-room assets:
- Minimal 4-byte AArch64 instruction words and 8-byte function pointer preimages in
  tools/generate_payload.py and src/zf_log_payload.h are used exclusively to verify target hook
  sites on stock Nikon Zf C 3.01 firmware before patching. No Nikon code, firmware images,
  keys, or vendor ROM assets are included.
- The four Live View [S-Log3] and [Log3G10] icon PNGs in tools/assets/ are original clean-room
  procedural grayscale masks generated analytically.
- The 1D Log transfer curves, colour-space matrices, and View Assist LUTs in tools/log_curves.py
  are mathematically derived from public RED Log3G10, Sony S-Log3, and BT.709 specifications.

No warranty:
Users supply their own camera and firmware. This software is provided "as is", without warranty
of any kind. Firmware modules run with full privileges and can cause data loss, memory card
corruption, or camera malfunction.
