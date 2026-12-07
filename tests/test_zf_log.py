#!/usr/bin/env python3
"""Standalone verification suite for zf-log.wlm (Nikon Zf C 3.01 Fenestra module).

Runs cleanly with zero firmware files (clean-room checks) and optionally verifies
preimages and compiled WLM invariants when ZF_EG_PATH and/or build/zf-log.wlm exist.
"""
from __future__ import annotations

import os
import re
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
SRC_DIR = ROOT / "src"
sys.path.insert(0, str(TOOLS_DIR))

import generate_icons
import log_curves

BANNED_FONT_CHARS = set("$&'<=?@\\^_`jq{|}~")


def _parse_payload_bytes(header_text: str) -> bytes:
    m = re.search(
        r"zf_log_payload\[ZF_LOG_PAYLOAD_BYTES\]\s*=\s*\{(.*?)\};",
        header_text,
        re.DOTALL,
    )
    assert m is not None, "zf_log_payload array not found"
    return bytes(int(tok, 16) for tok in re.findall(r"0x[0-9a-fA-F]{2}", m.group(1)))


def _parse_text_hooks(header_text: str) -> list[tuple[int, int, int, str]]:
    m = re.search(
        r"zf_log_text_hooks\[ZF_LOG_TEXT_HOOK_COUNT\]\s*=\s*\{(.*?)\};",
        header_text,
        re.DOTALL,
    )
    assert m is not None, "zf_log_text_hooks array not found"
    out = []
    for line in m.group(1).splitlines():
        hm = re.search(
            r"\{\s*0x([0-9a-fA-F]+)u,\s*0x([0-9a-fA-F]+)u,\s*0x([0-9a-fA-F]+)u\s*\},\s*/\*\s*(.*?)\s*\*/",
            line,
        )
        if hm:
            out.append((int(hm.group(1), 16), int(hm.group(2), 16), int(hm.group(3), 16), hm.group(4)))
    return out


def _parse_data_hooks(header_text: str) -> list[tuple[int, int, int, str]]:
    m = re.search(
        r"zf_log_data_hooks\[ZF_LOG_DATA_HOOK_COUNT\]\s*=\s*\{(.*?)\};",
        header_text,
        re.DOTALL,
    )
    assert m is not None, "zf_log_data_hooks array not found"
    out = []
    for line in m.group(1).splitlines():
        hm = re.search(
            r"\{\s*UINT64_C\(0x([0-9a-fA-F]+)\),\s*UINT64_C\(0x([0-9a-fA-F]+)\),\s*UINT64_C\(0x([0-9a-fA-F]+)\)\s*\},\s*/\*\s*(.*?)\s*\*/",
            line,
        )
        if hm:
            out.append((int(hm.group(1), 16), int(hm.group(2), 16), int(hm.group(3), 16), hm.group(4)))
    return out


class TestCleanRoomAssetsAndMath(unittest.TestCase):
    def test_icons_deterministic_and_gray8(self) -> None:
        assets_dir = TOOLS_DIR / "assets"
        self.assertEqual(generate_icons.generate_all(assets_dir, check_only=True), 4)
        for name, (exp_w, exp_h) in [
            ("slog3_fill.png", (64, 32)),
            ("slog3_outline.png", (68, 36)),
            ("log3g10_fill.png", (64, 32)),
            ("log3g10_outline.png", (68, 36)),
        ]:
            raw = (assets_dir / name).read_bytes()
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
            w, h, bd, ct, comp, flt, inter = struct.unpack(">IIBBBBB", raw[16:29])
            self.assertEqual((w, h, bd, ct, comp, flt, inter), (exp_w, exp_h, 8, 0, 0, 0, 0))

    def test_isp_and_view_assist_tables(self) -> None:
        tbl = log_curves.ISP_TABLES_5376
        va = log_curves.VA_DATA_640
        self.assertEqual(len(tbl), 0x1500)
        self.assertEqual(len(va), 0x280)

        # Calibrated ISP CRCs (S-Log3 & Log3G10 RGB_LUT1, NLG_GAMMA, CPXS)
        self.assertEqual(zlib.crc32(tbl[0x0000:0x0000 + 458]) & 0xFFFFFFFF, 0x78D9D6D8)
        self.assertEqual(zlib.crc32(tbl[0x0600:0x0600 + 458]) & 0xFFFFFFFF, 0xC9009D75)
        self.assertEqual(zlib.crc32(tbl[0x0C00:0x0C00 + 458]) & 0xFFFFFFFF, 0x9938C5AE)
        self.assertEqual(zlib.crc32(tbl[0x0E00:0x0E00 + 458]) & 0xFFFFFFFF, 0x17DB5F31)
        self.assertEqual(zlib.crc32(tbl[0x1100:0x1100 + 384]) & 0xFFFFFFFF, 0xA649B8AC)
        self.assertEqual(zlib.crc32(tbl[0x1300:0x1300 + 384]) & 0xFFFFFFFF, 0xA649B8AC)

        # Calibrated IMX410 M1 matrices (Log3G10 rows sum to exact 1024)
        m1_sl3 = struct.unpack_from("<9h", tbl, 0x1040)
        m1_l3g = struct.unpack_from("<9h", tbl, 0x1060)
        self.assertEqual(m1_sl3, (1000, 202, -179, 3, 1159, -138, 29, -110, 1106))
        self.assertEqual(m1_l3g, (811, 399, -186, -7, 1168, -137, 48, 165, 811))
        for row in range(3):
            self.assertEqual(sum(m1_l3g[row * 3 : row * 3 + 3]), 1024)

        # View Assist curves (S-Log3 & Log3G10 Curve-B 0xDD782D9D)
        self.assertEqual(zlib.crc32(va[0x080:0x100]) & 0xFFFFFFFF, 0xD7559F67)
        self.assertEqual(zlib.crc32(va[0x100:0x180]) & 0xFFFFFFFF, 0x83D9A68B)
        self.assertEqual(zlib.crc32(va[0x180:0x200]) & 0xFFFFFFFF, 0xDD782D9D)
        self.assertEqual(zlib.crc32(va[0x200:0x280]) & 0xFFFFFFFF, 0xDD782D9D)


class TestPayloadAndModuleInvariants(unittest.TestCase):
    def setUp(self) -> None:
        self.header_text = (SRC_DIR / "zf_log_payload.h").read_text(encoding="utf-8")
        self.module_text = (SRC_DIR / "module.c").read_text(encoding="utf-8")
        self.gen_text = (TOOLS_DIR / "generate_payload.py").read_text(encoding="utf-8")

    def test_payload_layout_and_zero_nikon_text(self) -> None:
        self.assertIn("ZF_LOG_CAVE_VA            UINT64_C(0x412be000)", self.header_text)
        self.assertIn("ZF_LOG_TEXT_HOOK_COUNT    29u", self.header_text)
        self.assertIn("ZF_LOG_DATA_HOOK_COUNT    6u", self.header_text)

        text_hooks = _parse_text_hooks(self.header_text)
        data_hooks = _parse_data_hooks(self.header_text)
        self.assertEqual(len(text_hooks), 29)
        self.assertEqual(len(data_hooks), 6)
        self.assertIn("G8_LV_ICON", text_hooks[-1][3])

        payload = _parse_payload_bytes(self.header_text)
        self.assertEqual(len(payload), 22352)
        # First 0x80 bytes (state header + B-chain slots) are zero in template
        self.assertTrue(all(b == 0 for b in payload[:0x80]))
        # M1 (0x1D00..0x25E4), M2 (0x2600..0x2E64), and tone_rows[0..8] (0x4B00..0x4C8C) MUST be 100% zero
        self.assertTrue(all(b == 0 for b in payload[0x1D00 : 0x1D00 + 0x8E4]))
        self.assertTrue(all(b == 0 for b in payload[0x2600 : 0x2600 + 0x864]))
        self.assertTrue(all(b == 0 for b in payload[0x4B00 : 0x4B00 + 396]))
        # Extended tone_rows[9..10] carry S-Log3 (0x3091, tid 0x7331) & Log3G10 (0x3092, tid 0x7332)
        r9 = struct.unpack_from("<11I", payload, 0x4B00 + 9 * 44)
        r10 = struct.unpack_from("<11I", payload, 0x4B00 + 10 * 44)
        self.assertEqual((r9[0], r9[6]), (0x7331, 0x3091))
        self.assertEqual((r10[0], r10[6]), (0x7332, 0x3092))

    def test_el1_fixes_present_in_generator(self) -> None:
        # No cave FX_BIND_CALL init function
        self.assertNotIn("zf_log_el1_init", self.gen_text)
        # ProRes 422 metadata handles both S-Log3 (t==1) and Log3G10 (t==2)
        self.assertIn("(t == 1u || t == 2u)", self.gen_text)
        # NCTG 0x27 maps v26==3 -> 2u, v26==4 -> 3u, v26==2 (RAW) -> 1u (NEV 2/1/3)
        self.assertIn("(v26 == 3u) ? 2u : (v26 == 4u) ? 3u : 1u", self.gen_text)
        # NCTG 0x31 writes 3 (RWG) for ALL Log3G10 codecs incl. 12-bit RAW
        self.assertNotIn("ld32(b + 0xacu) != 12u", self.gen_text)
        # zf_g8_label covers ALL 4 Video File Type rows (0=N-RAW, 1=ProRes RAW, 2=ProRes 422, 3=H.265)
        self.assertIn("(u32)b <= 3u", self.gen_text)
        # zf_g8_tone_enter cleans D-cache after syncing tone_rows
        self.assertIn("dc cvau", self.gen_text)
        # NCTG 0x26 parse uses volatile u16*
        self.assertIn("volatile u16 *p = (volatile u16 *)", self.gen_text)
        # Native > Tone Mode submenu (Screen 0x10D) + single yellow border + universal 0x0A7C/0x0A7D icon intercept + menu_text
        self.assertIn("zf_g8_tone_enter", self.gen_text)
        self.assertIn("stock_menu_set_check(win, cur_id, 0u)", self.gen_text)
        self.assertIn("stock_menu_set_check(win, 0x3091u, 0u)", self.gen_text)
        self.assertIn("stock_menu_set_check(win, 0x3092u, 0u)", self.gen_text)
        self.assertIn("zf_g8_tone_ok_lookup", self.gen_text)
        self.assertIn("zf_g3_menu_text", self.gen_text)
        self.assertIn("0x0a7c", self.gen_text)
        self.assertIn("--zr-eg", self.gen_text)

    def test_module_standalone_invariants(self) -> None:
        # Zero ZfVidHub, zero Burns-Lamport locks, zero cave FX_BIND_CALL
        self.assertNotIn("ZfVidHub", self.module_text)
        self.assertNotIn("zf_suite_abi", self.module_text)
        self.assertNotIn("zf_vidhub", self.module_text)
        self.assertNotIn("zf_log_el1_init", self.module_text)
        self.assertIn("ZF_LOG_STOCK_MEMCPY_VA", self.module_text)
        self.assertIn("ST_READ_CAVE_MAGIC", self.module_text)
        self.assertIn("? 0x80u : 0x00u", self.module_text)

        # ST_CHECK_BAKED_EG runs immediately after ST_OPEN_MACH (before idle gate / .sel)
        open_mach_idx = self.module_text.index("case ST_OPEN_MACH:")
        baked_idx = self.module_text.index("case ST_CHECK_BAKED_EG:")
        idle_idx = self.module_text.index("case ST_IDLE_MOVIE:")
        self.assertLess(open_mach_idx, baked_idx)
        self.assertLess(baked_idx, idle_idx)

        # Check ZF_FONT.md banned glyphs across all ZF_UI_STR(...) and diagnostic strings
        for s in re.findall(r'ZF_UI_STR\("([^"]*)"\)', self.module_text):
            bad = sorted(set(s) & BANNED_FONT_CHARS)
            self.assertEqual(bad, [], f"Banned glyph(s) in UI string {s!r}: {bad}")
        for s in ("Err s", " r"):
            bad = sorted(set(s) & BANNED_FONT_CHARS)
            self.assertEqual(bad, [], f"Banned glyph(s) in diagnostic string {s!r}: {bad}")


class TestOptionalBinaryAndEgPreimages(unittest.TestCase):
    def test_wlm_if_built(self) -> None:
        wlm_path = ROOT / "build" / "zf-log.wlm"
        if not wlm_path.is_file():
            self.skipTest("build/zf-log.wlm not built yet")
        data = wlm_path.read_bytes()
        self.assertGreater(len(data), 4096)
        self.assertEqual(data[:4], b"FENE")
        entry_abi, seg_count, reloc_count = struct.unpack_from("<III", data, 12)
        # Note: verify using standard Fenestra header offsets if needed; also check ELF/build_wlm
        self.assertGreater(len(data), 16384)

    def test_eg_preimages_if_provided(self) -> None:
        eg_env = os.environ.get("ZF_EG_PATH")
        if not eg_env or not Path(eg_env).is_file():
            self.skipTest("ZF_EG_PATH not set")
        eg = Path(eg_env).read_bytes()
        header_text = (SRC_DIR / "zf_log_payload.h").read_text(encoding="utf-8")

        def va_to_off(va: int) -> int:
            if 0x40160000 <= va < 0x448D7000:
                return va - 0x40160000
            if 0x0A02808000 <= va < 0x0A02C0D000:
                return (va - 0x0A02808000) + 0x04777000
            raise ValueError(f"Unmapped VA 0x{va:X}")

        # Cave 100% zero
        cave_off = va_to_off(0x412BE000)
        self.assertTrue(all(b == 0 for b in eg[cave_off : cave_off + 20960]))

        # Baked-EG check value at 0x43E9E2CC == 2u
        self.assertEqual(struct.unpack_from("<I", eg, va_to_off(0x43E9E2CC))[0], 2)

        # All 28 text hooks match orig_w
        for va, orig_w, _new_w, name in _parse_text_hooks(header_text):
            got = struct.unpack_from("<I", eg, va_to_off(va))[0]
            self.assertEqual(got, orig_w, f"{name} @ 0x{va:08X}: got 0x{got:08X}, expected 0x{orig_w:08X}")

        # All 6 data hooks match orig_v
        for vma, orig_v, _new_v, name in _parse_data_hooks(header_text):
            got = struct.unpack_from("<Q", eg, va_to_off(vma))[0]
            self.assertEqual(got, orig_v, f"{name} @ 0x{vma:010X}: got 0x{got:010X}, expected 0x{orig_v:010X}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
