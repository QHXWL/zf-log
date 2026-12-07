#!/usr/bin/env python3
"""Generate src/zf_log_payload.h for standalone zf-log.wlm (Nikon Zf C 3.01).

DRAM cave: 0x412BE000..0x412C7FFF (40 KiB, zero in stock Zf C 3.01).
Zero Nikon .text bytes are embedded: STOCK_M1 (0x410DE900) and STOCK_M2 (0x410DF37C)
are copied dynamically on the camera via stock firmware memcpy (0x4123D580) from EL0
and patched in-place before I-cache sync (zero FX_BIND_CALL to cave VAs).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

import capstone

from log_curves import ISP_TABLES_5376, VA_DATA_640

TOOLS_DIR = Path(__file__).resolve().parent
REPO_DIR = TOOLS_DIR.parent
SRC_DIR = REPO_DIR / "src"
ASSETS_DIR = TOOLS_DIR / "assets"

VA_BASE = 0x40160000
DATA_OFF = 0x04777000
DATA_VMA = 0x0A02808000

CAVE_VA = 0x412BE000
CAVE_MAX_BYTES = 0xA000  # 40 KiB

STATE_OFF = 0x0000
CODE_OFF = 0x0080
CLONE_M1_OFF = 0x1D00
CLONE_M2_OFF = 0x2600
TABLES_OFF = 0x2F00
VA_TABLES_OFF = 0x4500
META_OFF = 0x4800
TONE_ROWS_OFF = 0x4B00
TONE_TRANS_OFF = 0x4D00
ICONS_OFF = 0x4E00

STOCK_M1_VA = 0x410DE900
STOCK_M1_BYTES = 0x8E4
STOCK_M2_VA = 0x410DF37C
STOCK_M2_BYTES = 0x864
STOCK_MAT3_MUL = 0x410F7AD0

VA_STOCK_M0 = (0x0A02810CE8, 0x0A02810D00)
VA_STOCK_B0 = (0x0A02811E78, 0x0A02811EF8)

# 28 exclusive .text hooks (G8_LV_ICON MUST be LAST so restore-descending removes producer first)
TEXT_HOOK_SPECS: list[tuple[str, int, int, str, bool]] = [
    ("G8_M1_1",       0x410DE2EC, 0x94000185, "zf_g8_m1",          True),
    ("G8_M1_2",       0x410E06DC, 0x97FFF889, "zf_g8_m1",          True),
    ("G8_M2_1",       0x410DE310, 0x9400041B, "zf_g8_m2",          True),
    ("G8_M2_2",       0x410E0738, 0x97FFFB11, "zf_g8_m2",          True),
    ("G8_CPXS_1",     0x410E34C8, 0x97FFEBB4, "zf_g8_cpxs",        True),
    ("G8_CPXS_2",     0x410E77E4, 0x97FFDAED, "zf_g8_cpxs",        True),
    ("G8_NLG_1",      0x410E3570, 0x94056804, "zf_g8_nlg",         True),
    ("G8_NLG_2",      0x410E788C, 0x9405573D, "zf_g8_nlg",         True),
    ("G8_RGB",        0x410E8A40, 0x940552D0, "zf_g8_rgb",         True),
    ("G8_MOV_CLOSE",  0x40D0C0AC, 0x97D92349, "zf_g8_mov_close",   True),
    ("G8_PR422_META", 0x40D1C8F4, 0x97FF4DA3, "zf_g8_prores_meta", True),
    ("G8_LABEL_0",    0x40576D84, 0x97FA16BD, "zf_g8_label",       True),
    ("G8_LABEL_1",    0x40576DF8, 0x97FA16A0, "zf_g8_label",       True),
    ("G8_LABEL_2",    0x40576E74, 0x97FA1681, "zf_g8_label",       True),
    ("G8_LABEL_3",    0x40576F38, 0x97FA1650, "zf_g8_label",       True),
    ("G8_TONE_OK",    0x40577A1C, 0x97F9F667, "zf_g8_tone_ok_lookup", True),
    ("G9_MATRIX",     0x402D9FE4, 0x17FFFFD1, "zf_g9_matrix",      False),
    ("G9_CURVES",     0x402DA23C, 0x17FFFFA5, "zf_g9_curves",      False),
    ("G9_CACHE_A1",   0x402D63F0, 0x9400003B, "zf_g9_cache_a",     True),
    ("G9_CACHE_A2",   0x402E001C, 0x97FFD930, "zf_g9_cache_a",     True),
    ("G9_CACHE_B1",   0x402DB64C, 0x94000C8D, "zf_g9_cache_b",     True),
    ("G9_CACHE_B2",   0x402DC648, 0x9400088E, "zf_g9_cache_b",     True),
    ("G9_PB_COPY",    0x4068DC8C, 0x97F5E272, "zf_g9_pb_copy",     True),
    ("G9_PB_BUILD1",  0x407BE2F8, 0x9400008E, "zf_g9_pb_build",    True),
    ("G9_PB_BUILD2",  0x407BFD44, 0x97FFF9FB, "zf_g9_pb_build",    True),
    ("G9_PARSE",      0x406CF074, 0x17FFFFA1, "zf_g9_parse",       False),
    ("G9_LABEL",      0x4065AB58, 0x942F8C18, "zf_g9_label",       True),
    ("G9_LV_DISP",    0x40E8D368, 0x14017F7D, "zf_g9_lv_disp",     False),
    ("G8_LV_ICON",    0x404264B0, 0x1400003B, "zf_g8_lv_icon",     False),
]

DATA_HOOK_SPECS: list[tuple[str, int, int, str]] = [
    ("G8_NCTG_26_WR",    0x0A02979310, 0x406D1624, "zf_g8_tag26_wr"),
    ("G8_NCTG_26_SER",   0x0A02979318, 0x406D3D88, "zf_g8_tag26_ser"),
    ("G8_NCTG_26_PARSE", 0x0A02979328, 0x406CE688, "zf_g8_tag26_parse"),
    ("G8_NCTG_31_WR",    0x0A02979350, 0x406D1658, "zf_g8_tag31_wr"),
    ("G8_NCTG_PC_NAME",  0x0A02979D10, 0x406D23D0, "zf_g8_pc_name"),
    ("G8_TONE_ENTER",    0x0A028ECAC8, 0x40577304, "zf_g8_tone_enter"),
]

FP_REG_RE = re.compile(r"\b([vqdsb]\d{1,2}|h\d{1,2}|fpcr|fpsr)\b")
FP_MNEM_PREFIXES = (
    "fmov", "fadd", "fsub", "fmul", "fdiv", "fcmp", "fcvt",
    "scvtf", "ucvtf", "dup", "movi", "ins", "umov",
)


def find_tool(name: str) -> str:
    p = shutil.which(name)
    if not p:
        raise FileNotFoundError(f"Required AArch64 tool '{name}' not found in PATH")
    return p


def enc_branch(src_va: int, dst_va: int, link: bool) -> int:
    diff = dst_va - src_va
    assert diff % 4 == 0 and -(1 << 27) <= diff < (1 << 27), f"Branch out of range: 0x{src_va:X}->0x{dst_va:X}"
    op = 0x94000000 if link else 0x14000000
    return op | ((diff >> 2) & 0x03FFFFFF)


def build_isp_tables() -> bytes:
    tbl = ISP_TABLES_5376
    assert len(tbl) == 0x1500
    assert (zlib.crc32(tbl[0x0000:0x0000 + 458]) & 0xFFFFFFFF) == 0x78D9D6D8
    assert (zlib.crc32(tbl[0x0600:0x0600 + 458]) & 0xFFFFFFFF) == 0xC9009D75
    assert (zlib.crc32(tbl[0x0C00:0x0C00 + 458]) & 0xFFFFFFFF) == 0x9938C5AE
    assert (zlib.crc32(tbl[0x0E00:0x0E00 + 458]) & 0xFFFFFFFF) == 0x17DB5F31
    assert struct.unpack_from("<9h", tbl, 0x1040) == (1000, 202, -179, 3, 1159, -138, 29, -110, 1106)
    assert struct.unpack_from("<9h", tbl, 0x1060) == (811, 399, -186, -7, 1168, -137, 48, 165, 811)
    assert (zlib.crc32(tbl[0x1100:0x1100 + 384]) & 0xFFFFFFFF) == 0xA649B8AC
    assert (zlib.crc32(tbl[0x1300:0x1300 + 384]) & 0xFFFFFFFF) == 0xA649B8AC
    return tbl


def build_va_tables(va_tables_va: int) -> bytes:
    data_280 = VA_DATA_640
    assert len(data_280) == 0x280
    assert (zlib.crc32(data_280[0x80:0x100]) & 0xFFFFFFFF) == 0xD7559F67
    assert (zlib.crc32(data_280[0x100:0x180]) & 0xFFFFFFFF) == 0x83D9A68B
    assert (zlib.crc32(data_280[0x180:0x200]) & 0xFFFFFFFF) == 0xDD782D9D
    assert (zlib.crc32(data_280[0x200:0x280]) & 0xFFFFFFFF) == 0xDD782D9D
    ptrs = [
        va_tables_va + 0x00,  va_tables_va + 0x18,  VA_STOCK_M0[0], VA_STOCK_M0[1],
        va_tables_va + 0x30,  va_tables_va + 0x48,  VA_STOCK_M0[0], VA_STOCK_M0[1],
        va_tables_va + 0x80,  va_tables_va + 0x100, VA_STOCK_B0[0], VA_STOCK_B0[1],
        va_tables_va + 0x180, va_tables_va + 0x200, VA_STOCK_B0[0], VA_STOCK_B0[1],
    ]
    out = bytearray(data_280)
    out.extend(struct.pack("<16Q", *ptrs))
    assert len(out) == 0x300
    return bytes(out)


def build_qt_meta_payload(items: list[tuple[str, str]]) -> bytes:
    hdlr = struct.pack(">I4sII4s12sB", 0x21, b"hdlr", 0, 0, b"mdta", b"\x00" * 12, 0)
    key_entries = b"".join(
        struct.pack(">I4s", 8 + len(k), b"mdta") + k.encode("ascii")
        for k, _ in items
    )
    keys_box = struct.pack(">I4sII", 16 + len(key_entries), b"keys", 0, len(items)) + key_entries
    ilst_entries = bytearray()
    for idx, (_, val) in enumerate(items, start=1):
        vb = val.encode("ascii")
        data_box = struct.pack(">I4sII", 16 + len(vb), b"data", 1, 0) + vb
        ilst_entries.extend(struct.pack(">II", 8 + len(data_box), idx) + data_box)
    ilst_box = struct.pack(">I4s", 8 + len(ilst_entries), b"ilst") + bytes(ilst_entries)
    return hdlr + keys_box + ilst_box


def build_cave_c(
    tables_va: int,
    va_tables_va: int,
    meta_desc_va: int,
    icons_va: int,
    clone_m1_va: int,
    clone_m2_va: int,
) -> tuple[bytes, dict[str, int]]:
    c_src = f"""
#include <stdint.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;

typedef struct {{
    u32 magic;               /* +0x00: 0x3847465A */
    u32 live;                /* +0x04: 0=off, 1=active */
    u32 active_type;         /* +0x08: 0=Stock N-Log, 1=S-Log3, 2=Log3G10 */
    u32 va_enabled;          /* +0x0C: 0=VA off (stock), 1=VA auto */
    u32 anchor_type;         /* +0x10: latched curve during recording */
    u32 anchor_init;         /* +0x14 */
    u32 relabel_dirty;       /* +0x18 */
    u32 pb_state;            /* +0x1C: 0x80|clip_type in Log playback, else 0 */
    u64 rw_state_pa;         /* +0x20: linear RW DRAM PA of CAVE_VA */
    u64 chain_icon_idx_next; /* +0x28: B-chain next for 0x40338A1C */
    u64 chain_icon_val_next; /* +0x30: B-chain next for 0x40338AEC */
    u64 chain_menu_txt_next; /* +0x38: B-chain next for 0x40338EE8 */
    u32 sel_dirty;           /* +0x40: set by EL1 on native > menu change */
    u32 reserved_44;         /* +0x44 */
}} ZfLogUnifiedState;

#define ZF_LOG_MAGIC       0x3847465au
#define STATE_RO_VA        0x{CAVE_VA:08x}ull
#define TABLES_VA          0x{tables_va:08x}ull
#define VA_TABLES_VA       0x{va_tables_va:08x}ull
#define META_DESC_VA       0x{meta_desc_va:08x}ull
#define TONE_ROWS_VA       0x{CAVE_VA + TONE_ROWS_OFF:08x}ull
#define TONE_TRANS_VA      0x{CAVE_VA + TONE_TRANS_OFF:08x}ull
#define ICONS_TABLE_VA     0x{icons_va:08x}ull
#define TONE_DESC_ROWS     0x0a028c37d0ull
#define TONE_DESC_CNT      0x0a028c37e0ull

#define NLG_ROW1_ZF        0x0a029c1100ull
#define NLG_BYTES          0x1cau
#define RGB_BASE_ZF        0x0a029bfcc4ull
#define RGB_ROW            0x1cau
#define NCTG_MOVIE_CTX     0x0a04754b20ull
#define G8_TEXT_SLOT       292u

#define CAPTURE_WORK       0x0a0474d52cull
#define MOVIE_WORK         0x0a03308bf0ull
#define MOVIE_OUTSTANDING  0x0a03308ce0ull
#define SWITCHES_WORD      0x0a0334d6b0ull

#define VA_IX              0x0a02f84be2ull
#define VA_CB_WORD         0x0a02f84be4ull
#define VA_VARIANT         0x0a02810500ull
#define PB_INFO            0x0a0341a8c0ull
#define PB_TONE            0x1cd0u
#define PB_NAME            0x05d4u

#define NAME_SLOG3_LO      0x4f4c2d53u
#define NAME_SLOG3_HI      0x00003347u
#define NAME_L3G10_LO      0x33474f4cu
#define NAME_L3G10_HI      0x00303147u
#define NAME_RWGL_LO       0x4c475752u
#define NAME_RWGL_MID      0x4733474fu
#define NAME_RWGL_HI16     0x3031u

#define T_RGB(t)   ((t) == 1u ? 0x0000u : 0x0600u)
#define T_NLG(t)   ((t) == 1u ? 0x0c00u : 0x0e00u)
#define T_M2(t)    ((t) == 1u ? 0x1000u : 0x1020u)
#define T_M1(t)    ((t) == 1u ? 0x1040u : 0x1060u)
#define T_CPXS(t)  ((t) == 1u ? 0x1100u : 0x1300u)

extern u64 stock_m1(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_m2(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 zf_clone_m1(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 zf_clone_m2(u64,u64,u64,u64,u64,u64,u64,u64);
extern void *stock_memcpy(void *out, const void *input, u64 bytes);
extern u64 stock_cpxs(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_tone_tag(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_nctg_ser(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_nctg_parse(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_tag31_wr(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_pc_name(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_mov_close(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_qt_meta_write(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_text_store8(u64,u64,u64,u64,u64,u64,u64,u64);
extern void stock_tone_enter(void *win);
extern void stock_tone_help(void *win);
extern void stock_menu_set_cursor(void *win, u32 row_id);
extern void stock_menu_set_check(void *win, u32 row_id, u32 on);
extern u32 stock_tbl_lookup(u64 tbl, u32 cnt, u32 key, u32 def);

extern u64 stock_cache_a(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_cache_b(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_pb_copy(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_pb_build(u64,u64,u64,u64,u64,u64,u64,u64);
extern u64 stock_label_copy(u64,u64,u64,u64,u64,u64,u64,u64);

static inline u32 ld8(u64 a)  {{ return *(volatile const u8  *)(uintptr_t)a; }}
static inline u32 ld16(u64 a) {{ return *(volatile const u16 *)(uintptr_t)a; }}
static inline u32 ld32(u64 a) {{ return *(volatile const u32 *)(uintptr_t)a; }}
static inline u64 ld64(u64 a) {{ return *(volatile const u64 *)(uintptr_t)a; }}

static inline volatile ZfLogUnifiedState *rw_state(void) {{
    const volatile ZfLogUnifiedState *ro = (const volatile ZfLogUnifiedState *)(uintptr_t)STATE_RO_VA;
    if (ro->magic != ZF_LOG_MAGIC) return (volatile ZfLogUnifiedState *)0;
    u64 pa = ro->rw_state_pa;
    if (pa < 0x0a00000000ull || pa >= 0x0a40000000ull) return (volatile ZfLogUnifiedState *)0;
    return (volatile ZfLogUnifiedState *)(uintptr_t)pa;
}}

static inline u64 table_ptr(u32 off) {{ return TABLES_VA + (u64)off; }}

static inline u32 recording_busy(void) {{
    if (ld32(CAPTURE_WORK) != 0u) return 1u;
    if (ld32(MOVIE_WORK) != 0u) return 1u;
    if (ld32(MOVIE_OUTSTANDING) != 0u) return 1u;
    if ((ld32(SWITCHES_WORD) & 0x2000u) != 0u) return 1u;
    return 0u;
}}

u32 zf_g8_fresh_type(void) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (!s || !s->live) return 0u;
    u32 t = s->active_type;
    return (t == 1u || t == 2u) ? t : 0u;
}}

u32 zf_g8_anchor(void) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (!s) return 0u;
    u32 fresh = s->live ? s->active_type : 0u;
    if (fresh > 2u) fresh = 0u;
    if (recording_busy() && s->anchor_init) {{
        u32 held = s->anchor_type;
        return held <= 2u ? held : 0u;
    }}
    s->anchor_type = fresh;
    s->anchor_init = 1u;
    return fresh;
}}

u32 zf_g8_last(void) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (!s) return 0u;
    if (s->anchor_init) {{
        u32 held = s->anchor_type;
        return held <= 2u ? held : 0u;
    }}
    u32 fresh = s->live ? s->active_type : 0u;
    return fresh <= 2u ? fresh : 0u;
}}

/* ---- G8 ISP Producers ---- */
u64 zf_g8_m1(u64 a,u64 b,u64 c,u64 d,u64 e,u64 f,u64 g,u64 h) {{
    return zf_g8_anchor() ? zf_clone_m1(a,b,c,d,e,f,g,h) : stock_m1(a,b,c,d,e,f,g,h);
}}

u64 zf_g8_m2(u64 a,u64 b,u64 c,u64 d,u64 e,u64 f,u64 g,u64 h) {{
    return zf_g8_anchor() ? zf_clone_m2(a,b,c,d,e,f,g,h) : stock_m2(a,b,c,d,e,f,g,h);
}}

u64 zf_g8_m1_base(u64 base, u32 w12) {{
    if (w12 != 1u) return base;
    u32 t = zf_g8_anchor();
    return t ? (table_ptr(T_M1(t)) - 0x24u) : base;
}}

u64 zf_g8_m2_base(u64 base, u32 w10) {{
    if (w10 != 1u) return base;
    u32 t = zf_g8_anchor();
    return t ? (table_ptr(T_M2(t)) - 0x12u) : base;
}}

void zf_g8_cpxs_after(volatile u8 *ctx) {{
    u32 t = zf_g8_anchor();
    if (!t || !ctx) return;
    u64 tone = *(volatile u64 *)(ctx + 0x98);
    if (tone && ld8(tone + 0x31u) == 1u) {{
        *(volatile u64 *)(ctx + 0xb0) = table_ptr(T_CPXS(t));
    }}
}}

void *zf_g8_nlg(void *out, const void *input, u64 bytes) {{
    if ((u64)(uintptr_t)input == NLG_ROW1_ZF && bytes == NLG_BYTES) {{
        u32 t = zf_g8_anchor();
        if (t) input = (const void *)(uintptr_t)table_ptr(T_NLG(t));
    }}
    return stock_memcpy(out, input, bytes);
}}

u64 zf_g8_rgb_rows(u64 r0, u64 r1, u64 r2, u64 src) {{
    if (r0 != RGB_BASE_ZF || r1 != RGB_BASE_ZF + RGB_ROW ||
        r2 != RGB_BASE_ZF + 2u * RGB_ROW || src != r0) {{
        return 0u;
    }}
    u32 t = zf_g8_anchor();
    return t ? table_ptr(T_RGB(t)) : 0u;
}}

/* ---- Cross-Codec NCTG Metadata ---- */
u64 zf_g8_tag26_wr(u64 a,u64 b,u64 c,u64 d,u64 e,u64 f,u64 g,u64 h) {{
    u64 r = stock_tone_tag(a,b,c,d,e,f,g,h);
    if (!a || !b) return r;
    volatile u32 *tag26 = (volatile u32 *)(uintptr_t)(b + 0xb0u);
    if (*tag26 == 2u) {{
        u32 t = zf_g8_last();
        if (t == 1u || t == 2u) {{
            u32 depth = ld32(b + 0xacu);
            if (depth != 12u) {{
                *tag26 = (t == 2u) ? 4u : 1u;
            }}
        }}
    }}
    return r;
}}

/* NCTG tag 0x26 serializer -> emits chained tag 0x27 for Log3G10 (v26==2 RAW -> 1u, NEV 2/1/3!) */
u64 zf_g8_tag26_ser(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    u64 r = stock_nctg_ser(a0,a1,a2,a3,a4,a5,a6,a7);
    if ((r & 1u) == 0u || !a3) return r;
    if (zf_g8_last() != 2u) return r;
    u64 val_ptr = ld64(a3 + 8u);
    if (!val_ptr) return r;
    u32 v26 = ld16(val_ptr);
    u16 v27 = (v26 == 3u) ? 2u : (v26 == 4u) ? 3u : 1u;
    u64 synth[2];
    synth[0] = (0x0027ull << 16) | (3ull << 32) | (1ull << 48);
    synth[1] = (u64)(uintptr_t)&v27;
    return stock_nctg_ser(a0, a1, a2, (u64)(uintptr_t)synth, a4, a5, a6, a7);
}}

/* NCTG tag 0x26 playback parser (u16* matching stock strh @ 0x406CE7EC) */
u64 zf_g8_tag26_parse(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    u64 r = stock_nctg_parse(a0,a1,a2,a3,a4,a5,a6,a7);
    if ((r & 1u) != 0u && a4 != 0u) {{
        u64 dst = ld64(a4 + 8u);
        if (dst != 0u && (dst & 1u) == 0u) {{
            volatile u16 *p = (volatile u16 *)(uintptr_t)dst;
            if (*p == 4u) *p = 2u;
        }}
    }}
    return r;
}}

/* NCTG tag 0x31 gamut writer (3 = REDWideGamutRGB for Log3G10 across 8/10-bit AND 12-bit RAW!) */
u64 zf_g8_tag31_wr(u64 a,u64 b,u64 c,u64 d,u64 e,u64 f,u64 g,u64 h) {{
    u64 r = stock_tag31_wr(a,b,c,d,e,f,g,h);
    if (!a || !b) return r;
    if (zf_g8_last() == 2u && ld32(a + 0x44u) != 0u && ld8(a + 0xecu) == 0u &&
        ld32(a + 0x30u) == 2u) {{
        *(volatile u32 *)(uintptr_t)(b + 0xb4u) = 3u;
    }}
    return r;
}}

u64 zf_g8_pc_name(u64 a,u64 b,u64 c,u64 d,u64 e,u64 f,u64 g,u64 h) {{
    static const char nm_slog3[12] = "S-LOG3";
    static const char nm_l3g10[12] = "RWGLOG3G10";
    u64 r = stock_pc_name(a,b,c,d,e,f,g,h);
    if (!a || !b) return r;
    if (ld32(a + 0x30u) == 2u) {{
        u32 t = zf_g8_last();
        if (t == 1u || t == 2u) {{
            const char *src = (t == 1u) ? nm_slog3 : nm_l3g10;
            volatile u8 *dst = (volatile u8 *)(uintptr_t)(b + 0x36cu);
            for (u32 i = 0u; i < 20u; ++i) {{
                dst[i] = (i < 12u) ? (u8)src[i] : 0u;
            }}
        }}
    }}
    return r;
}}

/* ---- QuickTime .MOV udta/meta: H.265 10-bit (0x40D0C0AC) & ProRes 422 (0x40D1C8F4) ---- */
u64 zf_g8_mov_close(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    if (a2 == 0u && a1 != 0u && ld64(a1) != 0u) {{
        u32 fclass = ld32(NCTG_MOVIE_CTX + 0x20u);
        u32 ftone  = ld32(NCTG_MOVIE_CTX + 0x30u);
        u32 t = zf_g8_last();
        if (fclass == 3u && ftone == 2u && (t == 1u || t == 2u)) {{
            a2 = META_DESC_VA + (u64)(t - 1u) * 16u;
        }}
    }}
    return stock_mov_close(a0,a1,a2,a3,a4,a5,a6,a7);
}}

/* ProRes 422 udta/meta: handles BOTH S-Log3 (3-key customcolor) AND Log3G10 (2-key, drops N-Log!) */
u64 zf_g8_prores_meta(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    u32 fclass = ld32(NCTG_MOVIE_CTX + 0x20u);
    u32 ftone  = ld32(NCTG_MOVIE_CTX + 0x30u);
    u32 t = zf_g8_last();
    volatile ZfLogUnifiedState *s = rw_state();
    if (s && fclass == 4u && ftone == 2u && (t == 1u || t == 2u)) {{
        u64 desc = META_DESC_VA + (u64)(t - 1u) * 16u;
        u64 ptr = ld64(desc + 0u);
        u64 ln  = ld64(desc + 8u);
        if (ptr >= STATE_RO_VA && ln != 0u) {{
            /* Pass linear DRAM PA alias so [x19,#0x4f0] is DMA-safe on real silicon */
            a1 = s->rw_state_pa + (ptr - STATE_RO_VA);
            a2 = ln;
        }}
    }}
    return stock_qt_meta_write(a0,a1,a2,a3,a4,a5,a6,a7);
}}

/* ---- Video File Type Labels & Native > Tone Mode Submenu (Screen 0x10D) ---- */
u64 zf_g8_label(u64 a,u64 b,u64 c,u64 d,u64 e,u64 f,u64 g,u64 h) {{
    /* b = row index: 0=N-RAW, 1=ProRes RAW, 2=ProRes 422, 3=H.265 10-bit */
    if ((u32)b <= 3u && a != 0u && (a & 3u) == 0u) {{
        volatile u32 *txt = (volatile u32 *)(uintptr_t)a;
        if (txt[0] == 0x6f4c2d4eu && ld16(a + 4u) == 0x0067u) {{
            u32 t = zf_g8_fresh_type();
            if (t == 1u) {{
                txt[0] = 0x6f4c2d53u; /* "S-Lo" */
                txt[1] = 0x00003367u; /* "g3\0\0" */
            }} else if (t == 2u) {{
                txt[0] = 0x33676f4cu; /* "Log3" */
                txt[1] = 0x00303147u; /* "G10\0" */
            }}
        }}
    }}
    return stock_text_store8(a,b,c,d,e,f,g,h);
}}

void zf_g8_tone_enter(void *win) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (s && s->live) {{
        /* Load-order independence: if another module updated tone_rows, sync its 9 base rows */
        u64 cur_rows = ld64(TONE_DESC_ROWS);
        if (cur_rows != TONE_ROWS_VA && cur_rows != 0u) {{
            u64 dst_rw = s->rw_state_pa + 0x{TONE_ROWS_OFF:x}ull;
            stock_memcpy((void *)(uintptr_t)dst_rw, (const void *)(uintptr_t)cur_rows, 396u);
            for (u64 off = 0u; off < 448u; off += 64u) {{
                __asm__ volatile("dc cvau, %0" :: "r"(dst_rw + off) : "memory");
            }}
            __asm__ volatile("dsb ish" ::: "memory");
            *(volatile u64 *)(uintptr_t)TONE_DESC_ROWS = TONE_ROWS_VA;
            u64 cntw = ld64(TONE_DESC_CNT);
            *(volatile u64 *)(uintptr_t)TONE_DESC_CNT = (cntw & ~0xffffull) | 11ull;
        }}
    }}
    stock_tone_enter(win);
    if (!s || !s->live || !win) return;
    /* Always clear yellow selection border on virtual rows first so only ONE row is bordered! */
    stock_menu_set_check(win, 0x3091u, 0u);
    stock_menu_set_check(win, 0x3092u, 0u);
    u32 t = s->active_type;
    if (t != 1u && t != 2u) return;
    /* Inspect stock-focused row ID; if it is an N-Log row, clear its yellow border and move to S-Log3/Log3G10 */
    u64 desc = ld64((u64)(uintptr_t)win + 0x50u);
    if (!desc) return;
    u64 rows = ld64(desc + 0x10u);
    if (!rows) return;
    u32 idx = ld16((u64)(uintptr_t)win + 0x32u) + ld16((u64)(uintptr_t)win + 0x58u);
    if (idx >= 11u) return;
    u32 cur_id = ld32(rows + (u64)idx * 44u + 0x18u);
    if (cur_id == 0x3002u || cur_id == 0x3004u || cur_id == 0x2f77u || cur_id == 0x2f7au) {{
        u32 want_id = (t == 1u) ? 0x3091u : 0x3092u;
        stock_menu_set_check(win, cur_id, 0u);
        stock_menu_set_cursor(win, want_id);
        stock_menu_set_check(win, want_id, 1u);
        stock_tone_help(win);
    }}
}}

u32 zf_g8_tone_ok_lookup(u64 tbl, u32 cnt, u32 row_id, u32 def) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (s && s->live) {{
        if (row_id == 0x3091u || row_id == 0x3092u) {{
            u32 want = (row_id == 0x3091u) ? 1u : 2u;
            s->active_type = want;
            s->anchor_type = want;
            s->anchor_init = 0u;
            s->sel_dirty = 1u;
            *(volatile u8 *)(uintptr_t)(VA_CB_WORD + 1u) = 0xffu;
            return 8u; /* 0x42A1E0A4[8] -> tone_val = 2 (N-Log slot) */
        }}
        if (row_id == 0x3002u || row_id == 0x3004u || row_id == 0x2f77u || row_id == 0x2f7au) {{
            s->active_type = 0u;
            s->anchor_type = 0u;
            s->anchor_init = 0u;
            s->sel_dirty = 1u;
            *(volatile u8 *)(uintptr_t)(VA_CB_WORD + 1u) = 0xffu;
        }}
    }}
    return stock_tbl_lookup(tbl, cnt, row_id, def);
}}

/* ---- G9 Unified View Assist & Per-Clip Playback ---- */
static inline u32 cas32(u64 addr, u32 expected, u32 desired) {{
    u32 cur, status;
    for (u32 tries = 0u; tries < 4u; ++tries) {{
        __asm__ volatile(
            "ldaxr %w0, [%2]\\n"
            "cmp %w0, %w3\\n"
            "b.ne 1f\\n"
            "stlxr %w1, %w4, [%2]\\n"
            "b 2f\\n"
            "1: clrex\\n"
            "mov %w1, #1\\n"
            "2:\\n"
            : "=&r"(cur), "=&r"(status)
            : "r"((uintptr_t)addr), "r"(expected), "r"(desired)
            : "cc", "memory"
        );
        if (cur != expected) return 0u;
        if (status == 0u) return 1u;
    }}
    return 0u;
}}

static inline u32 name_type(u64 a) {{
    u32 w0 = ld32(a), w1 = ld32(a + 4u);
    if (w0 == NAME_SLOG3_LO && w1 == NAME_SLOG3_HI) return 1u;
    if (w0 == NAME_L3G10_LO && w1 == NAME_L3G10_HI) return 2u;
    if (w0 == NAME_RWGL_LO && w1 == NAME_RWGL_MID && ld16(a + 8u) == NAME_RWGL_HI16) return 2u;
    return 0u;
}}

static u32 va_effective(volatile ZfLogUnifiedState *s) {{
    if (!s || !s->live || !s->va_enabled) return 0u;
    if (ld8(VA_IX) > 1u || ld32(VA_VARIANT) > 1u) return 0u;
    u32 pb = s->pb_state;
    if (pb & 0x80u) {{
        pb &= 0x7fu;
        return pb <= 2u ? pb : 0u;
    }}
    u32 t = s->active_type;
    return (t == 1u || t == 2u) ? t : 0u;
}}

u64 zf_g9_table(void) {{
    volatile ZfLogUnifiedState *s = rw_state();
    u32 t = va_effective(s);
    if (!t) return 0u;
    return VA_TABLES_VA + 0x280u + (u64)(t - 1u) * 0x20u;
}}

static u32 cb_move(u32 from, u32 to) {{
    u32 v = ld32(VA_CB_WORD);
    if (((v >> 8) & 0xffu) != from) return 0u;
    return cas32(VA_CB_WORD, v, (v & ~0xff00u) | (to << 8));
}}

static inline __attribute__((always_inline)) u64 cache_wrap(
    u32 is_b, u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7
) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (!s || !s->live || !s->va_enabled || ld8(VA_IX) > 1u) {{
        return is_b ? stock_cache_b(a0,a1,a2,a3,a4,a5,a6,a7)
                    : stock_cache_a(a0,a1,a2,a3,a4,a5,a6,a7);
    }}
    u32 t = va_effective(s), ok = 0u, ix = 0u;
    if (t) {{
        ix = ld8(VA_IX);
        u32 cb = (ld32(VA_CB_WORD) >> 8) & 0xffu;
        if (cb == (0x80u | t)) ok = cb_move(cb, ix);
        else if (cb == ix)     ok = cb_move(ix, 0xffu);
        else                   ok = 1u;
    }}
    u64 r = is_b ? stock_cache_b(a0,a1,a2,a3,a4,a5,a6,a7)
                 : stock_cache_a(a0,a1,a2,a3,a4,a5,a6,a7);
    if (ok && ld8(VA_IX) == ix) cb_move(ix, 0x80u | t);
    return r;
}}

u64 zf_g9_cache_a(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    return cache_wrap(0u,a0,a1,a2,a3,a4,a5,a6,a7);
}}

u64 zf_g9_cache_b(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    return cache_wrap(1u,a0,a1,a2,a3,a4,a5,a6,a7);
}}

static void classify_pb(volatile ZfLogUnifiedState *s) {{
    u32 tone = ld32(PB_INFO + PB_TONE);
    s->pb_state = (tone == 2u) ? (0x80u | name_type(PB_INFO + PB_NAME)) : 0u;
}}

u64 zf_g9_pb_copy(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    u64 r = stock_pb_copy(a0,a1,a2,a3,a4,a5,a6,a7);
    volatile ZfLogUnifiedState *s = rw_state();
    if (s && s->live) classify_pb(s);
    return r;
}}

u64 zf_g9_pb_build(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    u64 r = stock_pb_build(a0,a1,a2,a3,a4,a5,a6,a7);
    volatile ZfLogUnifiedState *s = rw_state();
    if (s && s->live && a2 == PB_INFO) classify_pb(s);
    return r;
}}

u64 zf_g9_label(u64 a0,u64 a1,u64 a2,u64 a3,u64 a4,u64 a5,u64 a6,u64 a7) {{
    u64 r = stock_label_copy(a0,a1,a2,a3,a4,a5,a6,a7);
    volatile ZfLogUnifiedState *s = rw_state();
    if (!s || !s->live || a2 != 6u || (a0 & 7u) != 0u || (a1 & 3u) != 0u) return r;
    if (ld32(a1) != 0x6f4c2d4eu || ld16(a1 + 4u) != 0x0067u) return r;
    if (ld32(PB_INFO + PB_TONE) != 2u) return r;
    u32 t = name_type(PB_INFO + PB_NAME);
    if (t == 1u || t == 2u) {{
        *(volatile u64 *)(uintptr_t)a0 = (t == 1u)
            ? 0x000033676f4c2d53ull
            : 0x0030314733676f4cull;
    }}
    return r;
}}

void zf_g9_parse_c(u64 desc) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (!s || !s->live || !desc) return;
    u64 block = ld64(desc + 8u);
    if (!block || (block & 3u) != 0u || !name_type(block + 8u)) return;
    volatile u32 *tag = (volatile u32 *)(uintptr_t)(block - 0x2b4u);
    if (*tag == 1u || *tag == 4u) *tag = 2u;
}}

void zf_g9_lv_disp_c(void) {{
    volatile ZfLogUnifiedState *s = rw_state();
    if (s && s->pb_state) s->pb_state = 0u;
}}

__asm__(
".macro zf_log_save\\n"
"  sub sp, sp, #0xb0\\n"
"  stp x0, x1, [sp, #0x00]\\n  stp x2, x3, [sp, #0x10]\\n"
"  stp x4, x5, [sp, #0x20]\\n  stp x6, x7, [sp, #0x30]\\n"
"  stp x8, x9, [sp, #0x40]\\n  stp x10, x11, [sp, #0x50]\\n"
"  stp x12, x13, [sp, #0x60]\\n  stp x14, x15, [sp, #0x70]\\n"
"  stp x16, x17, [sp, #0x80]\\n  stp x18, x29, [sp, #0x90]\\n"
"  str x30, [sp, #0xa0]\\n"
".endm\\n"
".macro zf_log_restore\\n"
"  ldp x0, x1, [sp, #0x00]\\n  ldp x2, x3, [sp, #0x10]\\n"
"  ldp x4, x5, [sp, #0x20]\\n  ldp x6, x7, [sp, #0x30]\\n"
"  ldp x8, x9, [sp, #0x40]\\n  ldp x10, x11, [sp, #0x50]\\n"
"  ldp x12, x13, [sp, #0x60]\\n  ldp x14, x15, [sp, #0x70]\\n"
"  ldp x16, x17, [sp, #0x80]\\n  ldp x18, x29, [sp, #0x90]\\n"
"  ldr x30, [sp, #0xa0]\\n"
"  add sp, sp, #0xb0\\n"
".endm\\n"
".text\\n"

".p2align 2\\n.global zf_g3_icon_idx\\n.type zf_g3_icon_idx,%function\\n"
"zf_g3_icon_idx:\\n"
"  ldr w8, [x0]\\n"
"  movz w9, #0x7015\\n"
"  sub w10, w8, w9\\n"
"  cmp w10, #4\\n"
"  b.lo 3f\\n"
"  /* Also intercept stock N-LOG icons 0x0A7C (fill) / 0x0A7D (outline) across LV/EVF/HDMI/i-Menu/PB */\\n"
"  movz w9, #0x0a7c\\n"
"  sub w8, w8, w9\\n"
"  cmp w8, #2\\n"
"  b.hs 1f\\n"
"  movz x9, #{CAVE_VA & 0xFFFF:#x}\\n"
"  movk x9, #{(CAVE_VA >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  ldr w10, [x9, #4]\\n"          /* live */
"  cbz w10, 1f\\n"
"  ldr w11, [x9, #0x1c]\\n"       /* pb_state */
"  tst w11, #0x80\\n"
"  b.eq 4f\\n"
"  and w10, w11, #0x7f\\n"        /* playback clip type: 0=N-Log, 1=S-Log3, 2=Log3G10 */
"  b 5f\\n"
"4: ldr w10, [x9, #8]\\n"        /* active_type */
"5: sub w10, w10, #1\\n"
"  cmp w10, #2\\n"
"  b.hs 1f\\n"
"  add w10, w8, w10, lsl #1\\n"   /* idx = (type-1)*2 + (id - 0x0A7C) */
"3: movz x9, #{icons_va & 0xFFFF:#x}\\n"
"  movk x9, #{(icons_va >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  add x9, x9, x10, lsl #4\\n"
"  ldrh w8, [x9]\\n"
"  strh w8, [x1]\\n"
"  ldr w8, [x9, #4]\\n"
"  str w8, [x1, #4]\\n"
"  ldr x8, [x9, #8]\\n"
"  str x8, [x1, #16]\\n"
"  ret\\n"
"1: movz x9, #{(CAVE_VA + 0x28) & 0xFFFF:#x}\\n"
"  movk x9, #{((CAVE_VA + 0x28) >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  ldr x9, [x9]\\n"
"  cbz x9, 2f\\n"
"  br x9\\n"
"2: movz x9, #0x2678\\n"
"  b stock_icon_idx_cont\\n"

".p2align 2\\n.global zf_g3_icon_val\\n.type zf_g3_icon_val,%function\\n"
"zf_g3_icon_val:\\n"
"  movz w9, #0x7015\\n"
"  sub w10, w0, w9\\n"
"  cmp w10, #4\\n"
"  b.lo 3f\\n"
"  movz w9, #0x0a7c\\n"
"  sub w8, w0, w9\\n"
"  cmp w8, #2\\n"
"  b.hs 1f\\n"
"  movz x9, #{CAVE_VA & 0xFFFF:#x}\\n"
"  movk x9, #{(CAVE_VA >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  ldr w10, [x9, #4]\\n"
"  cbz w10, 1f\\n"
"  ldr w11, [x9, #0x1c]\\n"
"  tst w11, #0x80\\n"
"  b.eq 4f\\n"
"  and w10, w11, #0x7f\\n"
"  b 5f\\n"
"4: ldr w10, [x9, #8]\\n"
"5: sub w10, w10, #1\\n"
"  cmp w10, #2\\n"
"  b.hs 1f\\n"
"  add w10, w8, w10, lsl #1\\n"
"3: movz x9, #{icons_va & 0xFFFF:#x}\\n"
"  movk x9, #{(icons_va >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  add x9, x9, x10, lsl #4\\n"
"  ldr w8, [x9, #4]\\n"
"  str w8, [x1]\\n"
"  ldr x8, [x9, #8]\\n"
"  str x8, [x2]\\n"
"  ret\\n"
"1: movz x8, #{(CAVE_VA + 0x30) & 0xFFFF:#x}\\n"
"  movk x8, #{((CAVE_VA + 0x30) >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  ldr x8, [x8]\\n"
"  cbz x8, 2f\\n"
"  br x8\\n"
"2: movz x8, #0x2678\\n"
"  b stock_icon_val_cont\\n"

".p2align 2\\n.global zf_g3_menu_text\\n.type zf_g3_menu_text,%function\\n"
"zf_g3_menu_text:\\n"
"  movz w9, #0x7331\\n"
"  cmp w1, w9\\n"
"  b.ne 1f\\n"
"  adr x8, zf_utf16_slog3\\n"
"  movz w9, #12\\n"
"  b 3f\\n"
"1: movz w9, #0x7332\\n"
"  cmp w1, w9\\n"
"  b.ne 2f\\n"
"  adr x8, zf_utf16_log3g10\\n"
"  movz w9, #14\\n"
"3: cbz x2, 4f\\n"
"  str x8, [x2]\\n"
"4: cbz x3, 5f\\n"
"  str w9, [x3]\\n"
"5: ret\\n"
"2: movz x9, #{(CAVE_VA + 0x38) & 0xFFFF:#x}\\n"
"  movk x9, #{((CAVE_VA + 0x38) >> 16) & 0xFFFF:#x}, lsl #16\\n"
"  ldr x9, [x9]\\n"
"  cbz x9, 6f\\n"
"  br x9\\n"
"6: movz x9, #0xf6a8\\n"
"  b stock_menu_txt_cont\\n"
".section .rodata\\n"
".p2align 2\\n"
"zf_utf16_slog3:\\n"
"  .hword 0x53, 0x2d, 0x4c, 0x6f, 0x67, 0x33, 0x00\\n"
".p2align 2\\n"
"zf_utf16_log3g10:\\n"
"  .hword 0x4c, 0x6f, 0x67, 0x33, 0x47, 0x31, 0x30, 0x00\\n"
".text\\n"

".p2align 2\\n.global zf_g8_m1_site\\n.type zf_g8_m1_site,%function\\n"
"zf_g8_m1_site:\\n"
"  movk x4, #0, lsl #48\\n"
"  zf_log_save\\n"
"  mov x0, x4\\n"
"  mov w1, w12\\n"
"  bl zf_g8_m1_base\\n"
"  str x0, [sp, #0x20]\\n"
"  zf_log_restore\\n"
"  ret\\n"

".p2align 2\\n.global zf_g8_m2_site\\n.type zf_g8_m2_site,%function\\n"
"zf_g8_m2_site:\\n"
"  movk x9, #0, lsl #48\\n"
"  zf_log_save\\n"
"  mov x0, x9\\n"
"  mov w1, w10\\n"
"  bl zf_g8_m2_base\\n"
"  str x0, [sp, #0x48]\\n"
"  zf_log_restore\\n"
"  b zf_clone_m2_638\\n"

".p2align 2\\n.global zf_g8_cpxs\\n.type zf_g8_cpxs,%function\\n"
"zf_g8_cpxs:\\n"
"  stp x29, x30, [sp, #-0x20]!\\n"
"  mov x29, sp\\n"
"  bl stock_cpxs\\n"
"  str x0, [sp, #0x10]\\n"
"  mov x0, x19\\n"
"  bl zf_g8_cpxs_after\\n"
"  ldr x0, [sp, #0x10]\\n"
"  ldp x29, x30, [sp], #0x20\\n"
"  ret\\n"

".p2align 2\\n.global zf_g8_rgb\\n.type zf_g8_rgb,%function\\n"
"zf_g8_rgb:\\n"
"  stp x29, x30, [sp, #-0x30]!\\n"
"  mov x29, sp\\n"
"  stp x0, x1, [sp, #0x10]\\n"
"  str x2, [sp, #0x20]\\n"
"  mov x3, x1\\n"
"  mov x0, x20\\n"
"  mov x1, x19\\n"
"  mov x2, x22\\n"
"  bl zf_g8_rgb_rows\\n"
"  ldr x2, [sp, #0x20]\\n"
"  cbz x0, 1f\\n"
"  mov x20, x0\\n"
"  add x19, x0, #0x1ca\\n"
"  add x22, x0, #0x394\\n"
"  ldr x0, [sp, #0x10]\\n"
"  mov x1, x20\\n"
"  b 2f\\n"
"1: ldp x0, x1, [sp, #0x10]\\n"
"2: bl stock_memcpy\\n"
"  ldp x29, x30, [sp], #0x30\\n"
"  ret\\n"

".p2align 2\\n.global zf_g8_lv_icon\\n.type zf_g8_lv_icon,%function\\n"
"zf_g8_lv_icon:\\n"
"  zf_log_save\\n"
"  bl zf_g8_fresh_type\\n"
"  cbz w0, 1f\\n"
"  lsl w0, w0, #1\\n"
"  movz w1, #0x7013\\n"
"  add w0, w0, w1\\n"
"  str x0, [sp, #0x18]\\n"
"  add w0, w0, #1\\n"
"  str x0, [sp, #0x20]\\n"
"1: zf_log_restore\\n"
"  b stock_lv_icon_tail\\n"

".p2align 2\\n.global zf_g9_matrix\\n.type zf_g9_matrix,%function\\n"
"zf_g9_matrix:\\n"
"  zf_log_save\\n"
"  bl zf_g9_table\\n"
"  cbz x0, 1f\\n"
"  str x0, [sp, #0x50]\\n"
"1: zf_log_restore\\n"
"  b zf_g9_back_matrix\\n"

".p2align 2\\n.global zf_g9_curves\\n.type zf_g9_curves,%function\\n"
"zf_g9_curves:\\n"
"  zf_log_save\\n"
"  bl zf_g9_table\\n"
"  cbz x0, 1f\\n"
"  ldr x1, [sp, #0x40]\\n"
"  add x1, x0, x1, lsl #4\\n"
"  str x1, [sp, #0x50]\\n"
"  add x0, x0, #0x40\\n"
"  str x0, [sp, #0x60]\\n"
"1: zf_log_restore\\n"
"  b zf_g9_back_curves\\n"

".p2align 2\\n.global zf_g9_parse\\n.type zf_g9_parse,%function\\n"
"zf_g9_parse:\\n"
"  zf_log_save\\n"
"  mov x0, x20\\n"
"  bl zf_g9_parse_c\\n"
"  zf_log_restore\\n"
"  b zf_g9_back_parse\\n"

".p2align 2\\n.global zf_g9_lv_disp\\n.type zf_g9_lv_disp,%function\\n"
"zf_g9_lv_disp:\\n"
"  zf_log_save\\n"
"  bl zf_g9_lv_disp_c\\n"
"  zf_log_restore\\n"
"  b zf_g9_back_lv_disp\\n"
);
"""
    defsyms = [
        f"--defsym=stock_m1=0x{STOCK_M1_VA:x}",
        f"--defsym=stock_m2=0x{STOCK_M2_VA:x}",
        f"--defsym=zf_clone_m1=0x{clone_m1_va:x}",
        f"--defsym=zf_clone_m2=0x{clone_m2_va:x}",
        f"--defsym=zf_clone_m2_638=0x{clone_m2_va + 0x638:x}",
        "--defsym=stock_memcpy=0x4123d580",
        "--defsym=stock_cpxs=0x410de398",
        "--defsym=stock_tone_tag=0x406d1624",
        "--defsym=stock_nctg_ser=0x406d3d88",
        "--defsym=stock_nctg_parse=0x406ce688",
        "--defsym=stock_tag31_wr=0x406d1658",
        "--defsym=stock_pc_name=0x406d23d0",
        "--defsym=stock_mov_close=0x40354dd0",
        "--defsym=stock_qt_meta_write=0x40ceff80",
        "--defsym=stock_text_store8=0x403fc878",
        "--defsym=stock_tone_enter=0x40577304",
        "--defsym=stock_tone_help=0x40577784",
        "--defsym=stock_menu_set_cursor=0x403b8b30",
        "--defsym=stock_menu_set_check=0x403b8ba0",
        "--defsym=stock_tbl_lookup=0x403f53b8",
        "--defsym=stock_icon_idx_cont=0x40338a20",
        "--defsym=stock_icon_val_cont=0x40338af0",
        "--defsym=stock_menu_txt_cont=0x40338eec",
        "--defsym=stock_lv_icon_tail=0x4042659c",
        "--defsym=stock_cache_a=0x402d64dc",
        "--defsym=stock_cache_b=0x402de880",
        "--defsym=stock_pb_copy=0x40406654",
        "--defsym=stock_pb_build=0x407be530",
        "--defsym=stock_label_copy=0x4123dbb8",
        "--defsym=zf_g9_back_matrix=0x402d9f28",
        "--defsym=zf_g9_back_curves=0x402da0d0",
        "--defsym=zf_g9_back_parse=0x406ceef8",
        "--defsym=zf_g9_back_lv_disp=0x40eed15c",
    ]
    linker_script = f"""
SECTIONS {{
  . = 0x{CAVE_VA + CODE_OFF:08x};
  .text : {{ *(.text .text.*) }}
  .rodata : {{ *(.rodata .rodata.*) }}
  /DISCARD/ : {{ *(.comment) *(.note*) *(.eh_frame*) }}
}}
"""
    gcc = find_tool("aarch64-linux-gnu-gcc")
    ld = find_tool("aarch64-linux-gnu-ld")
    objcopy = find_tool("aarch64-linux-gnu-objcopy")
    nm = find_tool("aarch64-linux-gnu-nm")
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        c_f, o_f, ld_f = td_p / "cave.c", td_p / "cave.o", td_p / "cave.ld"
        elf_f, bin_f, txt_f = td_p / "cave.elf", td_p / "cave.bin", td_p / "cave.text.bin"
        c_f.write_text(c_src, encoding="utf-8")
        ld_f.write_text(linker_script, encoding="utf-8")
        subprocess.check_call([
            gcc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-ffreestanding", "-fno-builtin", "-fno-pic", "-fno-pie",
            "-mgeneral-regs-only", "-mstrict-align", "-ffixed-x18",
            "-fno-stack-protector", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
            "-c", str(c_f), "-o", str(o_f),
        ])
        subprocess.check_call([ld, "-T", str(ld_f), *defsyms, "-o", str(elf_f), str(o_f)])
        subprocess.check_call([objcopy, "-O", "binary", str(elf_f), str(bin_f)])
        subprocess.check_call([objcopy, "-O", "binary", "-j", ".text", str(elf_f), str(txt_f)])
        text_code = txt_f.read_bytes()
        cs = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)
        for off in range(0, len(text_code), 4):
            insns = list(cs.disasm(text_code[off:off + 4], CAVE_VA + CODE_OFF + off))
            assert insns, f"Bad EL1 insn @ +0x{off:x}"
            ins = insns[0]
            assert not (FP_REG_RE.search(ins.op_str.lower()) or ins.mnemonic.lower().startswith(FP_MNEM_PREFIXES)), (
                f"Banned FP/SIMD in EL1 cave @ +0x{off:x}: {ins.mnemonic} {ins.op_str}"
            )
        nm_out = subprocess.check_output([nm, "-n", str(elf_f)], text=True)
        syms = {p[2]: int(p[0], 16) for ln in nm_out.splitlines() if len(p := ln.split()) == 3}
        return bin_f.read_bytes(), syms


def _extract_zr_log3g10_pngs(zr_eg_path: Path) -> tuple[bytes, bytes]:
    """Extract official Log3G10 PNGs (64x32 fill + 68x36 outline) from a user-supplied ZR 2.00 EG."""
    data = zr_eg_path.read_bytes()
    # Scan for 64x32 (0x1B69) and 68x36 (0x1B6A) grayscale PNGs matching ZR 2.00 icon table
    sig = b"\x89PNG\r\n\x1a\n"
    found: dict[tuple[int, int, int], bytes] = {}
    pos = 0
    while True:
        idx = data.find(sig, pos)
        if idx < 0:
            break
        pos = idx + 8
        if idx + 33 > len(data):
            break
        w, h, bd, ct = struct.unpack_from(">IIBB", data, idx + 16)
        if bd == 8 and ct == 0 and (w, h) in ((64, 32), (68, 36)):
            iend = data.find(b"IEND", idx + 33, idx + 2048)
            if iend > 0 and iend + 8 <= len(data):
                png = data[idx : iend + 8]
                found[(w, h, len(png))] = png
    fill = found.get((64, 32, 547))
    outline = found.get((68, 36, 774))
    if not fill or not outline:
        raise SystemExit(f"Could not locate ZR 2.00 Log3G10 PNGs (547 B / 774 B) in {zr_eg_path}")
    return fill, outline


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--eg", type=Path, default=None, help="Optional decrypted Zf C 3.01 EG payload for preimage check")
    ap.add_argument("--zr-eg", type=Path, default=None, help="Optional user-supplied ZR 2.00 EG for Log3G10 FW icons")
    ap.add_argument("--out", type=Path, default=SRC_DIR / "zf_log_payload.h", help="Output header path")
    args = ap.parse_args()

    if args.eg is not None:
        eg = args.eg.read_bytes()
        for name, va, exp_old, _, _ in TEXT_HOOK_SPECS:
            got = struct.unpack_from("<I", eg, va - VA_BASE)[0]
            assert got == exp_old, f"EG {name} @ 0x{va:08X}: got 0x{got:08X} != 0x{exp_old:08X}"
        for name, vma, exp_ptr, _ in DATA_HOOK_SPECS:
            got = struct.unpack_from("<Q", eg, DATA_OFF + (vma - DATA_VMA))[0]
            assert got == exp_ptr, f"EG {name} @ 0x{vma:010X}: got 0x{got:016X} != 0x{exp_ptr:016X}"
        assert not any(eg[CAVE_VA - VA_BASE : CAVE_VA - VA_BASE + CAVE_MAX_BYTES]), "Cave non-zero in EG!"

    clone_m1_va = CAVE_VA + CLONE_M1_OFF
    clone_m2_va = CAVE_VA + CLONE_M2_OFF
    tables_va = CAVE_VA + TABLES_OFF
    va_tables_va = CAVE_VA + VA_TABLES_OFF
    meta_desc_va = CAVE_VA + META_OFF
    icons_va = CAVE_VA + ICONS_OFF

    code_bin, syms = build_cave_c(tables_va, va_tables_va, meta_desc_va, icons_va, clone_m1_va, clone_m2_va)
    assert CODE_OFF + len(code_bin) <= CLONE_M1_OFF, f"Code overflow: {len(code_bin)} B"

    isp_tables_bin = build_isp_tables()
    va_tables_bin = build_va_tables(va_tables_va)

    meta_slog3 = build_qt_meta_payload([
        ("com.apple.proapps.manufacturer", "NIKON CORPORATION"),
        ("com.apple.proapps.modelname", "NIKON Z f"),
        ("com.apple.proapps.customcolor", "com.sony.s-log3-cine"),
    ])
    meta_log3g10 = build_qt_meta_payload([
        ("com.apple.proapps.manufacturer", "NIKON CORPORATION"),
        ("com.apple.proapps.modelname", "NIKON Z f"),
    ])
    meta_block = bytearray(32)
    s_off = 32
    meta_block.extend(meta_slog3)
    while len(meta_block) % 8:
        meta_block.append(0)
    r_off = len(meta_block)
    meta_block.extend(meta_log3g10)
    while len(meta_block) % 8:
        meta_block.append(0)
    struct.pack_into("<QQ", meta_block, 0, meta_desc_va + s_off, len(meta_slog3))
    struct.pack_into("<QQ", meta_block, 16, meta_desc_va + r_off, len(meta_log3g10))

    # Extended Screen 0x10D tone_rows (11 x 44 B): rows 0..8 stay 0 in WLM (cloned from *0x0A028C37D0 on camera)
    tone_rows_block = bytearray(11 * 44)
    # Row 9: S-Log3 (tid=0x7331, id=0x3091); Row 10: Log3G10 (tid=0x7332, id=0x3092)
    struct.pack_into(
        "<11I", tone_rows_block, 9 * 44,
        0x7331, 0x0404, 0x0646, 0, 0x00101000, 0x0000FFFF, 0x3091, 0x00020002, 0xFFFFFFFF, 0xFFFFFFFF, 2,
    )
    struct.pack_into(
        "<11I", tone_rows_block, 10 * 44,
        0x7332, 0x0404, 0x0646, 0, 0x00101000, 0x0000FFFF, 0x3092, 0x00020002, 0xFFFFFFFF, 0xFFFFFFFF, 2,
    )
    # Extended Screen 0x10D tone_trans (11 x 8 B): entries 0..8 stay 0 in WLM (cloned from *0x0A028C37D8 on camera)
    tone_trans_block = bytearray(11 * 8)
    struct.pack_into("<2Q", tone_trans_block, 9 * 8, 0x43A16B68, 0x43A16B68)

    slog3_fill = (ASSETS_DIR / "slog3_fill.png").read_bytes()
    slog3_outline = (ASSETS_DIR / "slog3_outline.png").read_bytes()
    if args.zr_eg is not None:
        l3g_fill, l3g_outline = _extract_zr_log3g10_pngs(args.zr_eg)
    else:
        l3g_fill = (ASSETS_DIR / "log3g10_fill.png").read_bytes()
        l3g_outline = (ASSETS_DIR / "log3g10_outline.png").read_bytes()

    icon_raws = [slog3_fill, slog3_outline, l3g_fill, l3g_outline]
    icon_block = bytearray(64)
    for idx, raw in enumerate(icon_raws):
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        png_va = icons_va + len(icon_block)
        struct.pack_into("<HHIQ", icon_block, idx * 16, 0x0100, 0, len(raw), png_va)
        icon_block.extend(raw)
        while len(icon_block) % 8:
            icon_block.append(0)

    total_bytes = (ICONS_OFF + len(icon_block) + 15) & ~15
    assert total_bytes <= CAVE_MAX_BYTES
    cave_pages = (total_bytes + 0xFFF) // 0x1000
    icache_bytes = CLONE_M2_OFF + STOCK_M2_BYTES

    # Zero-initialized payload (CLONE_M1 & CLONE_M2 & tone_rows[0..8] stay 0 here; copied dynamically on camera!)
    payload = bytearray(total_bytes)
    payload[CODE_OFF : CODE_OFF + len(code_bin)] = code_bin
    payload[TABLES_OFF : TABLES_OFF + len(isp_tables_bin)] = isp_tables_bin
    payload[VA_TABLES_OFF : VA_TABLES_OFF + len(va_tables_bin)] = va_tables_bin
    payload[META_OFF : META_OFF + len(meta_block)] = meta_block
    payload[TONE_ROWS_OFF : TONE_ROWS_OFF + len(tone_rows_block)] = tone_rows_block
    payload[TONE_TRANS_OFF : TONE_TRANS_OFF + len(tone_trans_block)] = tone_trans_block
    payload[ICONS_OFF : ICONS_OFF + len(icon_block)] = icon_block

    m1_p4f0 = enc_branch(clone_m1_va + 0x4F0, STOCK_MAT3_MUL, True)
    m1_p8c8 = enc_branch(clone_m1_va + 0x8C8, STOCK_MAT3_MUL, True)
    m1_p3d8 = enc_branch(clone_m1_va + 0x3D8, syms["zf_g8_m1_site"], True)
    m2_p634 = enc_branch(clone_m2_va + 0x634, syms["zf_g8_m2_site"], False)

    lines = [
        "/* Auto-generated by tools/generate_payload.py — DO NOT EDIT. */",
        "#ifndef ZF_LOG_PAYLOAD_H",
        "#define ZF_LOG_PAYLOAD_H",
        "#include <stdint.h>",
        "",
        f"#define ZF_LOG_CAVE_VA            UINT64_C(0x{CAVE_VA:08x})",
        f"#define ZF_LOG_PAYLOAD_BYTES      {total_bytes}u",
        f"#define ZF_LOG_PAYLOAD_PAGES      {cave_pages}u",
        f"#define ZF_LOG_ICACHE_BYTES       {icache_bytes}u",
        "#define ZF_LOG_MAGIC_VAL          UINT32_C(0x3847465a)",
        f"#define ZF_LOG_TEXT_HOOK_COUNT    {len(TEXT_HOOK_SPECS)}u",
        f"#define ZF_LOG_DATA_HOOK_COUNT    {len(DATA_HOOK_SPECS)}u",
        f"#define ZF_LOG_ICON_IDX_FN_VA     UINT64_C(0x{syms['zf_g3_icon_idx']:08x})",
        f"#define ZF_LOG_ICON_VAL_FN_VA     UINT64_C(0x{syms['zf_g3_icon_val']:08x})",
        f"#define ZF_LOG_MENU_TXT_FN_VA     UINT64_C(0x{syms['zf_g3_menu_text']:08x})",
        "#define ZF_LOG_CHAIN_IDX_OFF      0x28u",
        "#define ZF_LOG_CHAIN_VAL_OFF      0x30u",
        "#define ZF_LOG_CHAIN_TXT_OFF      0x38u",
        "#define ZF_LOG_SEL_DIRTY_OFF      0x40u",
        f"#define ZF_LOG_TONE_ROWS_OFF      0x{TONE_ROWS_OFF:x}u",
        f"#define ZF_LOG_TONE_TRANS_OFF     0x{TONE_TRANS_OFF:x}u",
        "",
        f"#define ZF_LOG_STOCK_MEMCPY_VA    UINT64_C(0x4123d580)",
        f"#define ZF_LOG_STOCK_M1_VA        UINT64_C(0x{STOCK_M1_VA:08x})",
        f"#define ZF_LOG_STOCK_M1_BYTES     0x{STOCK_M1_BYTES:x}u",
        f"#define ZF_LOG_CLONE_M1_OFF       0x{CLONE_M1_OFF:x}u",
        f"#define ZF_LOG_STOCK_M2_VA        UINT64_C(0x{STOCK_M2_VA:08x})",
        f"#define ZF_LOG_STOCK_M2_BYTES     0x{STOCK_M2_BYTES:x}u",
        f"#define ZF_LOG_CLONE_M2_OFF       0x{CLONE_M2_OFF:x}u",
        f"#define ZF_LOG_M1_PATCH_4F0       0x{m1_p4f0:08x}u",
        f"#define ZF_LOG_M1_PATCH_8C8       0x{m1_p8c8:08x}u",
        f"#define ZF_LOG_M1_PATCH_3D8       0x{m1_p3d8:08x}u",
        f"#define ZF_LOG_M2_PATCH_634       0x{m2_p634:08x}u",
        "",
        "typedef struct { uint32_t va; uint32_t orig_w; uint32_t new_w; } ZfLogTextHook;",
        "typedef struct { uint64_t vma; uint64_t orig_v; uint64_t new_v; } ZfLogDataHook;",
        "",
        "static const ZfLogTextHook zf_log_text_hooks[ZF_LOG_TEXT_HOOK_COUNT] = {",
    ]
    for name, va, orig_w, sym, is_bl in TEXT_HOOK_SPECS:
        new_w = enc_branch(va, syms[sym], link=is_bl)
        lines.append(f"    {{ 0x{va:08x}u, 0x{orig_w:08x}u, 0x{new_w:08x}u }}, /* {name} -> {sym} */")
    lines.append("};")
    lines.append("")
    lines.append("static const ZfLogDataHook zf_log_data_hooks[ZF_LOG_DATA_HOOK_COUNT] = {")
    for name, vma, orig_v, sym in DATA_HOOK_SPECS:
        lines.append(
            f"    {{ UINT64_C(0x{vma:010x}), UINT64_C(0x{orig_v:08x}), UINT64_C(0x{syms[sym]:08x}) }}, /* {name} -> {sym} */"
        )
    lines.append("};")
    lines.append("")
    lines.append("static const uint8_t zf_log_payload[ZF_LOG_PAYLOAD_BYTES] = {")
    for i in range(0, len(payload), 16):
        chunk = ", ".join(f"0x{b:02x}" for b in payload[i : i + 16])
        lines.append(f"    {chunk},")
    lines.append("};")
    lines.append("")
    lines.append("#endif /* ZF_LOG_PAYLOAD_H */")
    lines.append("")

    out_hdr = args.out
    out_hdr.write_text("\n".join(lines), encoding="utf-8")
    print(
        f"Generated {out_hdr}: {total_bytes} B ({cave_pages} pages @ 0x{CAVE_VA:08X}), "
        f"code={len(code_bin)} B, {len(TEXT_HOOK_SPECS)} text + {len(DATA_HOOK_SPECS)} data hooks, zero Nikon .text bytes"
    )


if __name__ == "__main__":
    main()
