/* zf-log.wlm — Standalone Log Curves (S-Log3 & RED Log3G10) + View Assist + Icons
 * for stock Nikon Zf C 3.01 (Fenestra SDK, entry_abi=1, zero relocations).
 *
 * Self-contained: owns only DRAM cave (0x412BE000..0x412C7FFF).
 * Zero external hub dependency, zero spinlocks, zero FX_BIND_CALL to cave VAs
 * (M1/M2 cloning uses stock firmware memcpy via FX_BIND_FUNCTION).
 */
#include <stdint.h>
#include <stddef.h>

#define ZF_SEL_ONE_FILE 1
#include "fenestra_sdk.h"
#include "fenestra_machine.h"
#include "fenestra_translation.h"
#include "fenestra_resources.h"
#include "zf_sel.h"
#include "zf_log_payload.h"

#define ZF_UI_STR(s) (s)

enum {
    UI_PAGE_ID   = 1u,
    UI_MODE_ID   = 2u,
    UI_VA_ID     = 3u,
    UI_STATUS_ID = 4u
};

#define UPLOAD_CHUNK_BYTES       512u
#define STARTUP_SETTLE_TICKS     10u

#define ZF_DRAM_MIN              UINT64_C(0x0a00000000)
#define ZF_DRAM_MAX              UINT64_C(0x0a40000000)
#define ZF_PAR_PA_MASK           UINT64_C(0x0000fffffffff000)
#define ZF_DATA_RO_GUARD_LO      UINT64_C(0x0a02bc6000)
#define ZF_DATA_RO_GUARD_HI      UINT64_C(0x0a02bc9000)

#define ZF_FW_MOVIE_WORK         UINT64_C(0x0a03308bf0)
#define ZF_FW_CAPTURE_WORK       UINT64_C(0x0a0474d52c)
#define ZF_FW_MOVIE_OUTSTANDING  UINT64_C(0x0a03308ce0)
#define ZF_VA_CB_WORD_ADDR       UINT64_C(0x0a02f84be4)
#define ZF_NCTG26_LUT_NLOG       UINT64_C(0x43e9e2cc) /* Stock EG = 2u; baked-Log EG = 4u */

#define ZF_HOOK_ICON_IDX_VA      UINT64_C(0x40338a1c)
#define ZF_HOOK_ICON_IDX_ORIG    0xd284cf09u
#define ZF_HOOK_ICON_VAL_VA      UINT64_C(0x40338aec)
#define ZF_HOOK_ICON_VAL_ORIG    0xd284cf08u
#define ZF_HOOK_MENU_TXT_VA      UINT64_C(0x40338ee8)
#define ZF_HOOK_MENU_TXT_ORIG    0xd29ed509u

#define ZF_TONE_DESC_ROWS_VMA    UINT64_C(0x0a028c37d0)
#define ZF_TONE_DESC_TRANS_VMA   UINT64_C(0x0a028c37d8)
#define ZF_TONE_DESC_CNT_VMA     UINT64_C(0x0a028c37e0)
#define ZF_STOCK_TONE_ROWS_VA    UINT64_C(0x439e2d4c)
#define ZF_STOCK_TONE_TRANS_VA   UINT64_C(0x439e2ed8)
#define ZF_STOCK_TONE_CNT_WORD   UINT64_C(0x02c4003a004c0009)

typedef struct {
    uint32_t magic;
    uint32_t live;
    uint32_t active_type;
    uint32_t va_enabled;
    uint32_t anchor_type;
    uint32_t anchor_init;
    uint32_t relabel_dirty;
    uint32_t pb_state;
    uint64_t rw_state_pa;
} ZfLogStateHead;

typedef struct {
    uint32_t off;
    uint32_t insn;
} ZfClonePatch;

static const ZfClonePatch zf_clone_patches[4] = {
    { ZF_LOG_CLONE_M1_OFF + 0x4f0u, ZF_LOG_M1_PATCH_4F0 },
    { ZF_LOG_CLONE_M1_OFF + 0x8c8u, ZF_LOG_M1_PATCH_8C8 },
    { ZF_LOG_CLONE_M1_OFF + 0x3d8u, ZF_LOG_M1_PATCH_3D8 },
    { ZF_LOG_CLONE_M2_OFF + 0x634u, ZF_LOG_M2_PATCH_634 }
};

enum {
    STATUS_INIT          = 0u,
    STATUS_SLOG3_VA      = 1u,
    STATUS_SLOG3_NOVA    = 2u,
    STATUS_LOG3G10_VA    = 3u,
    STATUS_LOG3G10_NOVA  = 4u,
    STATUS_STOCK_OFF     = 5u,
    STATUS_BAKED_EG      = 6u,
    STATUS_PREFLIGHT_ERR = 7u
};

enum {
    ST_OPEN_TRANS = 0u,
    ST_OPEN_MACH,
    ST_CHECK_BAKED_EG,
    ST_IDLE_MOVIE,
    ST_IDLE_CAPTURE,
    ST_IDLE_OUTSTANDING,
    ST_SETTLE,
    ST_SEL_LOAD,
    ST_PROBE_CAVE_R,
    ST_PROBE_CAVE_W,
    ST_PROBE_TEXT_R,
    ST_PROBE_TEXT_W,
    ST_READ_TEXT_INSNS,
    ST_PROBE_DATA_W,
    ST_READ_DATA_PTRS,
    ST_DECL_CAVE,
    ST_OPEN_CAVE,
    ST_READ_CAVE_MAGIC,
    ST_UPLOAD_PAYLOAD,
    ST_CLEAN_CAVE_DCACHE,
    ST_DECL_MEMCPY,
    ST_OPEN_MEMCPY,
    ST_CLONE_M1,
    ST_CLONE_M2,
    ST_READ_TONE_ROWS_PTR,
    ST_READ_TONE_TRANS_PTR,
    ST_READ_TONE_CNT_WORD,
    ST_CLONE_TONE_ROWS,
    ST_CLONE_TONE_TRANS,
    ST_CLEAN_TONE_TABLES,
    ST_PATCH_CLONES,
    ST_CLEAN_CLONES_DCACHE,
    ST_SYNC_CAVE_ICACHE,
    ST_WRITE_STATE,
    ST_CLEAN_STATE,
    ST_CHAIN_XL_R,
    ST_CHAIN_XL_W,
    ST_CHAIN_RD,
    ST_CHAIN_SLOT_WR,
    ST_CHAIN_SLOT_CLN,
    ST_CHAIN_SITE_WR,
    ST_CHAIN_SITE_CLN,
    ST_CHAIN_SITE_ISYNC,
    ST_INST_WRITE_TEXT,
    ST_INST_CLEAN_TEXT,
    ST_INST_SYNC_TEXT,
    ST_INST_WRITE_DATA,
    ST_INST_CLEAN_DATA,
    ST_INST_TONE_ROWS,
    ST_INST_TONE_TRANS,
    ST_INST_TONE_CNT,
    ST_REST_TONE_CNT,
    ST_REST_TONE_TRANS,
    ST_REST_TONE_ROWS,
    ST_REST_WRITE_DATA,
    ST_REST_CLEAN_DATA,
    ST_REST_WRITE_TEXT,
    ST_REST_CLEAN_TEXT,
    ST_REST_SYNC_TEXT,
    ST_VACB_READ,
    ST_VACB_WRITE,
    ST_SEL_SAVE,
    ST_UI_QUERY,
    ST_UI_PAGE,
    ST_UI_MODE,
    ST_UI_VA,
    ST_UI_STATUS,
    ST_IDLE_POLL,
    ST_POLL_MOVIE_WORK,
    ST_POLL_SEL_DIRTY,
    ST_POLL_ACTIVE_TYPE,
    ST_CLEAR_SEL_DIRTY,
    ST_SYNC_UI_MODE,
    ST_SYNC_UI_VA,
    ST_SYNC_UI_STATUS,
    ST_DISABLED
};

static FxSdkClient client;
static uint32_t stage;
static uint32_t stopping;
static uint32_t ui_caps;

static uint64_t trans_handle;
static uint64_t mach_handle;
static uint64_t cave_handle;
static uint64_t memcpy_handle;

static ZfSel sel;

static uint64_t pa_cave;
static uint64_t text_pas[ZF_LOG_TEXT_HOOK_COUNT];

static uint32_t sub_idx;
static uint32_t upload_off;
static uint32_t upload_start_off;
static uint32_t settle_ticks;
static uint32_t active_type  = 2u; /* Default if no .sel: 2 = Log3G10 */
static uint32_t va_enabled   = 1u; /* Default if no .sel: 1 = View Assist Auto */
static uint32_t patch_action;      /* 0 = state-only, 1 = install, 2 = restore */
static uint32_t hooks_live;
static uint32_t icons_chained;
static uint32_t initial_ui_done;
static uint32_t need_sel_save;
static uint32_t status_code;
static uint32_t err_stage;
static uint32_t err_res;
static uint32_t vacb_word_val;
static uint32_t poll_sync_ticks;

static uint64_t orig_tone_rows_ptr  = ZF_STOCK_TONE_ROWS_VA;
static uint64_t orig_tone_trans_ptr = ZF_STOCK_TONE_TRANS_VA;
static uint64_t orig_tone_cnt_word  = ZF_STOCK_TONE_CNT_WORD;

/* Lock-free B-chain state (0 = icon_idx, 1 = icon_val, 2 = menu_text) */
static uint32_t chain_which;
static uint64_t chain_site_va;
static uint64_t chain_site_pa;
static uint64_t chain_handler_va;
static uint64_t chain_slot_pa;
static uint64_t chain_target_va;
static uint32_t chain_orig_w;
static uint32_t chain_our_b_w;

static char err_text_buf[32];

static void copy_str(char *dst, uint32_t cap, const char *src) {
    if (!dst || !cap) return;
    uint32_t i = 0u;
    while (src && src[i] && i + 1u < cap) { dst[i] = src[i]; ++i; }
    dst[i] = '\0';
}

static uint32_t append_u32(char *dst, uint32_t pos, uint32_t cap, uint32_t v) {
    char tmp[12];
    uint32_t n = 0u;
    if (v == 0u) {
        tmp[n++] = '0';
    } else {
        while (v != 0u && n < 10u) {
            tmp[n++] = (char)('0' + (v % 10u));
            v /= 10u;
        }
    }
    while (n > 0u && pos + 1u < cap) dst[pos++] = tmp[--n];
    return pos;
}

static const char *format_err_status(void) {
    /* Zero banned ZF_FONT.md glyphs (no '='!). Format: "Err sNN rN" */
    uint32_t p = 0u;
    const char *p1 = "Err s";
    while (*p1 && p + 1u < (uint32_t)sizeof(err_text_buf)) err_text_buf[p++] = *p1++;
    p = append_u32(err_text_buf, p, (uint32_t)sizeof(err_text_buf), err_stage);
    const char *p2 = " r";
    while (*p2 && p + 1u < (uint32_t)sizeof(err_text_buf)) err_text_buf[p++] = *p2++;
    p = append_u32(err_text_buf, p, (uint32_t)sizeof(err_text_buf), err_res);
    err_text_buf[p] = '\0';
    return err_text_buf;
}

static int valid_dram_pa(uint64_t par, uint64_t va, uint64_t *pa_out) {
    if (par == UINT64_MAX || (par & 1u) != 0u) return 0;
    const uint64_t pa = (par & ZF_PAR_PA_MASK) | (va & UINT64_C(0xfff));
    if (pa < ZF_DRAM_MIN || pa >= ZF_DRAM_MAX - 0x1000u) return 0;
    if (pa >= ZF_DATA_RO_GUARD_LO && pa < ZF_DATA_RO_GUARD_HI) return 0;
    if (pa_out) *pa_out = pa;
    return 1;
}

static int pa_from_reply(const FxServiceReply *rp, uint64_t va, uint64_t *pa_out) {
    if (!rp || rp->result != FX_OK) return 0;
    return valid_dram_pa(rp->value[0], va, pa_out);
}

static int is_b_insn(uint32_t insn) {
    return (insn & 0xfc000000u) == 0x14000000u;
}

static uint64_t dec_b_target(uint64_t pc, uint32_t insn) {
    const int32_t imm26 = (int32_t)(insn << 6) >> 6;
    return (uint64_t)((int64_t)pc + (int64_t)imm26 * 4);
}

static uint32_t enc_b(uint64_t src_va, uint64_t dst_va) {
    const int64_t delta = (int64_t)dst_va - (int64_t)src_va;
    if ((delta & 3) != 0 || delta < -(INT64_C(1) << 27) || delta >= (INT64_C(1) << 27)) return 0u;
    return 0x14000000u | ((uint32_t)(delta >> 2) & 0x03ffffffu);
}

static FxResult submit_xl_read(const FxServiceModule *api, uint64_t va) {
    const uint64_t a[8] = { va, FX_TRANSLATE_EL1_READ, 0u, 0u, 0u, 0u, 0u, 0u };
    return fx_sdk_platform(&client, api, FX_BIND_CALL, trans_handle, 0u, 0u, a, (uint32_t)sizeof(a));
}

static FxResult submit_xl_write(const FxServiceModule *api, uint64_t addr) {
    const uint64_t a[8] = { addr, FX_TRANSLATE_EL1_WRITE, 0u, 0u, 0u, 0u, 0u, 0u };
    return fx_sdk_platform(&client, api, FX_BIND_CALL, trans_handle, 0u, 0u, a, (uint32_t)sizeof(a));
}

static FxResult submit_mach_read(const FxServiceModule *api, uint64_t addr, uint32_t bytes) {
    const FxMachineRequest r = { .address = addr, .value = 0u, .bytes = bytes, .reserved = 0u };
    return fx_sdk_platform(&client, api, FX_BIND_CALL, mach_handle, FX_MACHINE_READ, 0u, &r, (uint32_t)sizeof(r));
}

static FxResult submit_mach_write(const FxServiceModule *api, uint64_t addr, uint64_t val, uint32_t bytes) {
    if (addr >= ZF_DATA_RO_GUARD_LO && addr < ZF_DATA_RO_GUARD_HI) return FX_BOUNDS;
    const FxMachineRequest r = { .address = addr, .value = val, .bytes = bytes, .reserved = 0u };
    return fx_sdk_platform(&client, api, FX_BIND_CALL, mach_handle, FX_MACHINE_WRITE, 0u, &r, (uint32_t)sizeof(r));
}

static FxResult submit_mach_clean(const FxServiceModule *api, uint64_t pa, uint32_t bytes) {
    const FxMachineRequest r = { .address = pa, .value = 0u, .bytes = bytes, .reserved = 0u };
    return fx_sdk_platform(&client, api, FX_BIND_CALL, mach_handle, FX_MACHINE_CLEAN, 0u, &r, (uint32_t)sizeof(r));
}

static FxResult submit_mach_isync(const FxServiceModule *api, uint64_t va, uint32_t bytes) {
    const FxMachineRequest r = { .address = va, .value = 0u, .bytes = bytes, .reserved = 0u };
    return fx_sdk_platform(&client, api, FX_BIND_CALL, mach_handle, FX_MACHINE_INSTRUCTIONS, 0u, &r, (uint32_t)sizeof(r));
}

static void fail_preflight(uint32_t st, uint32_t res) {
    status_code = STATUS_PREFLIGHT_ERR;
    err_stage = st;
    err_res = res;
    stage = initial_ui_done ? ST_SYNC_UI_STATUS : ST_UI_QUERY;
}

static void begin_icon_chain(uint32_t which) {
    chain_which = which;
    if (which == 0u) {
        chain_site_va    = ZF_HOOK_ICON_IDX_VA;
        chain_orig_w     = ZF_HOOK_ICON_IDX_ORIG;
        chain_handler_va = ZF_LOG_ICON_IDX_FN_VA;
        chain_slot_pa    = pa_cave + ZF_LOG_CHAIN_IDX_OFF;
    } else if (which == 1u) {
        chain_site_va    = ZF_HOOK_ICON_VAL_VA;
        chain_orig_w     = ZF_HOOK_ICON_VAL_ORIG;
        chain_handler_va = ZF_LOG_ICON_VAL_FN_VA;
        chain_slot_pa    = pa_cave + ZF_LOG_CHAIN_VAL_OFF;
    } else {
        chain_site_va    = ZF_HOOK_MENU_TXT_VA;
        chain_orig_w     = ZF_HOOK_MENU_TXT_ORIG;
        chain_handler_va = ZF_LOG_MENU_TXT_FN_VA;
        chain_slot_pa    = pa_cave + ZF_LOG_CHAIN_TXT_OFF;
    }
    chain_site_pa = 0u;
    chain_target_va = 0u;
    chain_our_b_w = enc_b(chain_site_va, chain_handler_va);
    stage = ST_CHAIN_XL_R;
}

static void parse_sel_bytes(const uint8_t *buf, uint32_t n) {
    for (uint32_t i = 0u; i + 2u < n; ++i) {
        if (buf[i] == (uint8_t)'m' && buf[i + 1u] == (uint8_t)'=') {
            const uint8_t d = buf[i + 2u];
            if (d >= (uint8_t)'0' && d <= (uint8_t)'2') active_type = (uint32_t)(d - (uint8_t)'0');
        } else if (buf[i] == (uint8_t)'v' && buf[i + 1u] == (uint8_t)'=') {
            const uint8_t d = buf[i + 2u];
            if (d == (uint8_t)'0' || d == (uint8_t)'1') va_enabled = (uint32_t)(d - (uint8_t)'0');
        }
    }
}

static void update_status(void) {
    if (status_code == STATUS_BAKED_EG || status_code == STATUS_PREFLIGHT_ERR) return;
    if (!hooks_live || active_type == 0u) {
        status_code = STATUS_STOCK_OFF;
    } else if (active_type == 1u) {
        status_code = va_enabled ? STATUS_SLOG3_VA : STATUS_SLOG3_NOVA;
    } else {
        status_code = va_enabled ? STATUS_LOG3G10_VA : STATUS_LOG3G10_NOVA;
    }
}

static const char *status_label(void) {
    if (status_code == STATUS_SLOG3_VA)      return ZF_UI_STR("Active: S-Log3 + VA");
    if (status_code == STATUS_SLOG3_NOVA)    return ZF_UI_STR("Active: S-Log3 (VA Off)");
    if (status_code == STATUS_LOG3G10_VA)    return ZF_UI_STR("Active: Log3G10 + VA");
    if (status_code == STATUS_LOG3G10_NOVA)  return ZF_UI_STR("Active: Log3G10 (VA Off)");
    if (status_code == STATUS_STOCK_OFF)     return ZF_UI_STR("Off (Stock N-Log)");
    if (status_code == STATUS_BAKED_EG)      return ZF_UI_STR("Blocked (baked Log EG)");
    if (status_code == STATUS_PREFLIGHT_ERR) return format_err_status();
    return ZF_UI_STR("Initializing...");
}

static FxResult submit_ui(const FxServiceModule *api, uint32_t st) {
    FxUiControl c = {
        .abi = FX_PLATFORM_ABI,
        .bytes = (uint32_t)sizeof(c),
        .flags = FX_UI_VISIBLE | FX_UI_ENABLED
    };
    const int blocked = (status_code == STATUS_BAKED_EG || status_code == STATUS_PREFLIGHT_ERR);
    if (st == ST_UI_PAGE) {
        c.id = UI_PAGE_ID;
        c.kind = FX_UI_PAGE;
        if (ui_caps & FX_UI_CAP_ROOT) c.flags |= FX_UI_ROOT;
        copy_str(c.label, (uint32_t)sizeof(c.label), ZF_UI_STR("Log Curves"));
        copy_str(c.text, (uint32_t)sizeof(c.text), ZF_UI_STR("S-Log3 and Log3G10 + View Assist"));
    } else if (st == ST_UI_MODE || st == ST_SYNC_UI_MODE) {
        c.id = UI_MODE_ID;
        c.parent = UI_PAGE_ID;
        c.kind = FX_UI_CHOICE;
        c.option_count = 3u;
        c.value = (active_type <= 2u) ? active_type : 0u;
        if (blocked) c.flags &= ~(uint32_t)FX_UI_ENABLED;
        copy_str(c.label, (uint32_t)sizeof(c.label), ZF_UI_STR("Log Mode"));
        copy_str(c.text, (uint32_t)sizeof(c.text), ZF_UI_STR("Replaces N-Log curve and metadata"));
        copy_str(c.options[0], (uint32_t)sizeof(c.options[0]), ZF_UI_STR("Off (N-Log)"));
        copy_str(c.options[1], (uint32_t)sizeof(c.options[1]), ZF_UI_STR("S-Log3"));
        copy_str(c.options[2], (uint32_t)sizeof(c.options[2]), ZF_UI_STR("Log3G10"));
    } else if (st == ST_UI_VA || st == ST_SYNC_UI_VA) {
        c.id = UI_VA_ID;
        c.parent = UI_PAGE_ID;
        c.kind = FX_UI_CHOICE;
        c.option_count = 2u;
        c.value = va_enabled ? 0u : 1u; /* 0 = Auto, 1 = Off */
        if (blocked) c.flags &= ~(uint32_t)FX_UI_ENABLED;
        copy_str(c.label, (uint32_t)sizeof(c.label), ZF_UI_STR("View Assist"));
        copy_str(c.text, (uint32_t)sizeof(c.text), ZF_UI_STR("Live View and Playback LUT"));
        copy_str(c.options[0], (uint32_t)sizeof(c.options[0]), ZF_UI_STR("Auto"));
        copy_str(c.options[1], (uint32_t)sizeof(c.options[1]), ZF_UI_STR("Off"));
    } else {
        c.id = UI_STATUS_ID;
        c.parent = UI_PAGE_ID;
        c.kind = FX_UI_ACTION;
        copy_str(c.label, (uint32_t)sizeof(c.label), ZF_UI_STR("Status"));
        copy_str(c.text, (uint32_t)sizeof(c.text), status_label());
    }
    return fx_sdk_ui(&client, api, &c);
}

static void start_sel_save(void) {
    char buf[24];
    const uint32_t vals[2] = { active_type, va_enabled };
    const uint32_t n = zf_sel_put_kv(buf, (uint32_t)sizeof(buf), "zf-log", "mv", vals, 2u);
    zf_sel_begin_save(&sel, buf, n);
    need_sel_save = 0u;
}

static void begin_stop_restore(void) {
    if (hooks_live && mach_handle && cave_handle) {
        patch_action = 2u;
        stage = ST_WRITE_STATE;
    } else {
        stage = ST_DISABLED;
    }
}

static void finish_vacb_step(void) {
    if (stopping) {
        stage = ST_DISABLED;
    } else if (need_sel_save) {
        start_sel_save();
        stage = ST_SEL_SAVE;
    } else {
        stage = initial_ui_done ? ST_SYNC_UI_MODE : ST_UI_QUERY;
    }
}

int fenestra_module_entry(const FxModuleServices *base) {
    if (!base || base->bytes != sizeof(FxServiceModule)) return 1;
    const FxServiceModule *api = (const FxServiceModule *)base;
    if (api->service_abi != FX_SERVICE_ABI) return 2;
    const uint32_t req = FX_SDK_MENU | FX_SDK_BINDING | FX_SDK_NATIVE;
    if ((api->capabilities & req) != req) return 0;

    if (api->event == FX_EVENT_STOP && !stopping) {
        stopping = 1u;
        if (!client.pending) {
            begin_stop_restore();
            if (stage == ST_DISABLED) return 0;
        }
    }

    if (client.pending) {
        FxServiceReply reply;
        const FxResult taken = fx_sdk_take(&client, api, &reply);
        if (taken == FX_BUSY) return 0;
        if (taken != FX_OK) { stage = ST_DISABLED; return 0; }

        if (reply.result != FX_BUSY) {
            switch (stage) {
            case ST_OPEN_TRANS:
                if (reply.result == FX_OK && reply.value[0]) {
                    trans_handle = reply.value[0];
                    stage = ST_OPEN_MACH;
                } else {
                    fail_preflight(stage, (uint32_t)reply.result);
                }
                break;

            case ST_OPEN_MACH:
                if (reply.result == FX_OK && reply.value[0]) {
                    mach_handle = reply.value[0];
                    stage = ST_CHECK_BAKED_EG;
                } else {
                    fail_preflight(stage, (uint32_t)reply.result);
                }
                break;

            case ST_CHECK_BAKED_EG:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else if ((uint32_t)reply.value[0] != 2u) {
                    /* Baked Log3G10 EG has 4u at 0x43E9E2CC; 100% read-only self-disable! */
                    status_code = STATUS_BAKED_EG;
                    stage = ST_UI_QUERY;
                } else {
                    stage = ST_IDLE_MOVIE;
                }
                break;

            case ST_IDLE_MOVIE:
                if (reply.result == FX_OK && (uint32_t)reply.value[0] == 0u) {
                    stage = ST_IDLE_CAPTURE;
                }
                break;

            case ST_IDLE_CAPTURE:
                if (reply.result == FX_OK && (uint32_t)reply.value[0] == 0u) {
                    stage = ST_IDLE_OUTSTANDING;
                } else {
                    stage = ST_IDLE_MOVIE;
                }
                break;

            case ST_IDLE_OUTSTANDING:
                if (reply.result == FX_OK && (uint32_t)reply.value[0] == 0u) {
                    settle_ticks = 0u;
                    stage = ST_SETTLE;
                } else {
                    stage = ST_IDLE_MOVIE;
                }
                break;

            case ST_SEL_LOAD:
                if (!zf_sel_reply(&sel, &reply)) {
                    if (sel.seq && sel.rd_n) parse_sel_bytes(sel.rd, sel.rd_n);
                    sub_idx = 0u;
                    stage = ST_PROBE_CAVE_R;
                }
                break;

            case ST_PROBE_CAVE_R: {
                uint64_t pa = 0u;
                const uint64_t va = ZF_LOG_CAVE_VA + (uint64_t)sub_idx * UINT64_C(0x1000);
                if (!pa_from_reply(&reply, va, &pa) ||
                    (sub_idx > 0u && pa != pa_cave + (uint64_t)sub_idx * UINT64_C(0x1000))) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    if (sub_idx == 0u) pa_cave = pa;
                    if (++sub_idx >= ZF_LOG_PAYLOAD_PAGES) {
                        sub_idx = 0u;
                        stage = ST_PROBE_CAVE_W;
                    }
                }
                break;
            }

            case ST_PROBE_CAVE_W: {
                const uint64_t rw = pa_cave + (uint64_t)sub_idx * UINT64_C(0x1000);
                uint64_t pa = 0u;
                if (!pa_from_reply(&reply, rw, &pa) || pa != rw) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else if (++sub_idx >= ZF_LOG_PAYLOAD_PAGES) {
                    sub_idx = 0u;
                    stage = ST_PROBE_TEXT_R;
                }
                break;
            }

            case ST_PROBE_TEXT_R: {
                uint64_t pa = 0u;
                if (!pa_from_reply(&reply, (uint64_t)zf_log_text_hooks[sub_idx].va, &pa)) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    text_pas[sub_idx] = pa;
                    if (++sub_idx >= ZF_LOG_TEXT_HOOK_COUNT) {
                        sub_idx = 0u;
                        stage = ST_PROBE_TEXT_W;
                    }
                }
                break;
            }

            case ST_PROBE_TEXT_W: {
                uint64_t pa = 0u;
                if (!pa_from_reply(&reply, text_pas[sub_idx], &pa) || pa != text_pas[sub_idx]) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else if (++sub_idx >= ZF_LOG_TEXT_HOOK_COUNT) {
                    sub_idx = 0u;
                    stage = ST_READ_TEXT_INSNS;
                }
                break;
            }

            case ST_READ_TEXT_INSNS: {
                const uint32_t cur = (uint32_t)reply.value[0];
                if (reply.result != FX_OK ||
                    (cur != zf_log_text_hooks[sub_idx].orig_w && cur != zf_log_text_hooks[sub_idx].new_w)) {
                    fail_preflight(stage, reply.result != FX_OK ? (uint32_t)reply.result : sub_idx);
                } else if (++sub_idx >= ZF_LOG_TEXT_HOOK_COUNT) {
                    sub_idx = 0u;
                    stage = ST_PROBE_DATA_W;
                }
                break;
            }

            case ST_PROBE_DATA_W: {
                const uint64_t vma = zf_log_data_hooks[sub_idx].vma;
                uint64_t pa = 0u;
                if (!pa_from_reply(&reply, vma, &pa) || pa != vma) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else if (++sub_idx >= ZF_LOG_DATA_HOOK_COUNT) {
                    sub_idx = 0u;
                    stage = ST_READ_DATA_PTRS;
                }
                break;
            }

            case ST_READ_DATA_PTRS: {
                const uint64_t cur = reply.value[0];
                if (reply.result != FX_OK ||
                    (cur != zf_log_data_hooks[sub_idx].orig_v && cur != zf_log_data_hooks[sub_idx].new_v)) {
                    fail_preflight(stage, reply.result != FX_OK ? (uint32_t)reply.result : sub_idx);
                } else if (++sub_idx >= ZF_LOG_DATA_HOOK_COUNT) {
                    stage = ST_DECL_CAVE;
                }
                break;
            }

            case ST_DECL_CAVE:
                if (reply.result == FX_OK || reply.result == FX_STATE) stage = ST_OPEN_CAVE;
                else fail_preflight(stage, (uint32_t)reply.result);
                break;

            case ST_OPEN_CAVE:
                if (reply.result == FX_OK && reply.value[0]) {
                    cave_handle = reply.value[0];
                    stage = ST_READ_CAVE_MAGIC;
                } else {
                    fail_preflight(stage, (uint32_t)reply.result);
                }
                break;

            case ST_READ_CAVE_MAGIC:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    /* Hot reload (magic == ZF_LOG_MAGIC_VAL): start at 0x80u to preserve
                     * B-chain slots at +0x28/+0x30. Cold boot (uninitialized LPDDR4):
                     * start at 0x00u so +0x00..+0x7F is explicitly zeroed! */
                    upload_start_off = ((uint32_t)reply.value[0] == ZF_LOG_MAGIC_VAL) ? 0x80u : 0x00u;
                    upload_off = upload_start_off;
                    stage = ST_UPLOAD_PAYLOAD;
                }
                break;

            case ST_UPLOAD_PAYLOAD:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    const uint32_t rem = ZF_LOG_PAYLOAD_BYTES - upload_off;
                    const uint32_t step = rem < UPLOAD_CHUNK_BYTES ? rem : UPLOAD_CHUNK_BYTES;
                    upload_off += step;
                    if (upload_off >= ZF_LOG_PAYLOAD_BYTES) stage = ST_CLEAN_CAVE_DCACHE;
                }
                break;

            case ST_CLEAN_CAVE_DCACHE:
                stage = ST_DECL_MEMCPY;
                break;

            case ST_DECL_MEMCPY:
                if (reply.result == FX_OK || reply.result == FX_STATE) stage = ST_OPEN_MEMCPY;
                else fail_preflight(stage, (uint32_t)reply.result);
                break;

            case ST_OPEN_MEMCPY:
                if (reply.result == FX_OK && reply.value[0]) {
                    memcpy_handle = reply.value[0];
                    stage = ST_CLONE_M1;
                } else {
                    fail_preflight(stage, (uint32_t)reply.result);
                }
                break;

            case ST_CLONE_M1:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_CLONE_M2;
                break;

            case ST_CLONE_M2:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    stage = ST_READ_TONE_ROWS_PTR;
                }
                break;

            case ST_READ_TONE_ROWS_PTR:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    const uint64_t cur = reply.value[0];
                    if (cur != 0u && cur != ZF_LOG_CAVE_VA + ZF_LOG_TONE_ROWS_OFF) {
                        orig_tone_rows_ptr = cur;
                    }
                    stage = ST_READ_TONE_TRANS_PTR;
                }
                break;

            case ST_READ_TONE_TRANS_PTR:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    const uint64_t cur = reply.value[0];
                    if (cur != 0u && cur != ZF_LOG_CAVE_VA + ZF_LOG_TONE_TRANS_OFF) {
                        orig_tone_trans_ptr = cur;
                    }
                    stage = ST_READ_TONE_CNT_WORD;
                }
                break;

            case ST_READ_TONE_CNT_WORD:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    const uint64_t cur = reply.value[0];
                    if ((cur & 0xffffu) == 9u) orig_tone_cnt_word = cur;
                    stage = ST_CLONE_TONE_ROWS;
                }
                break;

            case ST_CLONE_TONE_ROWS:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_CLONE_TONE_TRANS;
                break;

            case ST_CLONE_TONE_TRANS:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_CLEAN_TONE_TABLES;
                break;

            case ST_CLEAN_TONE_TABLES:
                sub_idx = 0u;
                stage = ST_PATCH_CLONES;
                break;

            case ST_PATCH_CLONES:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else if (++sub_idx >= 4u) {
                    stage = ST_CLEAN_CLONES_DCACHE;
                }
                break;

            case ST_CLEAN_CLONES_DCACHE:
                stage = ST_SYNC_CAVE_ICACHE;
                break;

            case ST_SYNC_CAVE_ICACHE:
                if (stopping) { stage = ST_DISABLED; return 0; }
                /* Always install hooks so S-Log3 & Log3G10 appear in native > Tone Mode submenu */
                patch_action = 1u;
                stage = ST_WRITE_STATE;
                break;

            case ST_WRITE_STATE:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    stage = ST_CLEAN_STATE;
                }
                break;

            case ST_CLEAN_STATE:
                if (patch_action == 1u) {
                    if (!icons_chained) {
                        begin_icon_chain(0u);
                    } else {
                        sub_idx = 0u;
                        stage = ST_INST_WRITE_TEXT;
                    }
                } else if (patch_action == 2u) {
                    stage = ST_REST_TONE_CNT;
                } else {
                    update_status();
                    stage = ST_VACB_READ;
                }
                break;

            case ST_CHAIN_XL_R:
                if (!pa_from_reply(&reply, chain_site_va, &chain_site_pa) || !chain_our_b_w) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    stage = ST_CHAIN_XL_W;
                }
                break;

            case ST_CHAIN_XL_W: {
                uint64_t pa = 0u;
                if (!pa_from_reply(&reply, chain_site_pa, &pa) || pa != chain_site_pa) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    stage = ST_CHAIN_RD;
                }
                break;
            }

            case ST_CHAIN_RD: {
                const uint32_t cur = (uint32_t)reply.value[0];
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else if (cur == chain_our_b_w) {
                    /* Already chained from a prior session — advance without overwriting slot! */
                    if (chain_which < 2u) {
                        begin_icon_chain(chain_which + 1u);
                    } else {
                        icons_chained = 1u;
                        sub_idx = 0u;
                        stage = ST_INST_WRITE_TEXT;
                    }
                } else if (is_b_insn(cur)) {
                    chain_target_va = dec_b_target(chain_site_va, cur);
                    stage = ST_CHAIN_SLOT_WR;
                } else if (cur == chain_orig_w) {
                    chain_target_va = 0u;
                    stage = ST_CHAIN_SLOT_WR;
                } else {
                    fail_preflight(stage, chain_which);
                }
                break;
            }

            case ST_CHAIN_SLOT_WR:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_CHAIN_SLOT_CLN;
                break;

            case ST_CHAIN_SLOT_CLN:
                stage = ST_CHAIN_SITE_WR;
                break;

            case ST_CHAIN_SITE_WR:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_CHAIN_SITE_CLN;
                break;

            case ST_CHAIN_SITE_CLN:
                stage = ST_CHAIN_SITE_ISYNC;
                break;

            case ST_CHAIN_SITE_ISYNC:
                if (chain_which < 2u) {
                    begin_icon_chain(chain_which + 1u);
                } else {
                    icons_chained = 1u;
                    sub_idx = 0u;
                    stage = ST_INST_WRITE_TEXT;
                }
                break;

            case ST_INST_WRITE_TEXT:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_INST_CLEAN_TEXT;
                break;
            case ST_INST_CLEAN_TEXT: stage = ST_INST_SYNC_TEXT; break;
            case ST_INST_SYNC_TEXT:
                if (++sub_idx < ZF_LOG_TEXT_HOOK_COUNT) {
                    stage = ST_INST_WRITE_TEXT;
                } else {
                    sub_idx = 0u;
                    stage = ST_INST_WRITE_DATA;
                }
                break;

            case ST_INST_WRITE_DATA:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_INST_CLEAN_DATA;
                break;
            case ST_INST_CLEAN_DATA:
                if (++sub_idx < ZF_LOG_DATA_HOOK_COUNT) {
                    stage = ST_INST_WRITE_DATA;
                } else {
                    stage = ST_INST_TONE_ROWS;
                }
                break;

            case ST_INST_TONE_ROWS:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_INST_TONE_TRANS;
                break;
            case ST_INST_TONE_TRANS:
                if (reply.result != FX_OK) fail_preflight(stage, (uint32_t)reply.result);
                else stage = ST_INST_TONE_CNT;
                break;
            case ST_INST_TONE_CNT:
                if (reply.result != FX_OK) {
                    fail_preflight(stage, (uint32_t)reply.result);
                } else {
                    hooks_live = 1u;
                    update_status();
                    stage = ST_VACB_READ;
                }
                break;

            /* Restore: tone descriptor, data descending, then text descending (G8_LV_ICON first!) */
            case ST_REST_TONE_CNT:   stage = ST_REST_TONE_TRANS; break;
            case ST_REST_TONE_TRANS: stage = ST_REST_TONE_ROWS; break;
            case ST_REST_TONE_ROWS:
                sub_idx = ZF_LOG_DATA_HOOK_COUNT - 1u;
                stage = ST_REST_WRITE_DATA;
                break;
            case ST_REST_WRITE_DATA: stage = ST_REST_CLEAN_DATA; break;
            case ST_REST_CLEAN_DATA:
                if (sub_idx > 0u) {
                    --sub_idx;
                    stage = ST_REST_WRITE_DATA;
                } else {
                    sub_idx = ZF_LOG_TEXT_HOOK_COUNT - 1u;
                    stage = ST_REST_WRITE_TEXT;
                }
                break;

            case ST_REST_WRITE_TEXT: stage = ST_REST_CLEAN_TEXT; break;
            case ST_REST_CLEAN_TEXT: stage = ST_REST_SYNC_TEXT; break;
            case ST_REST_SYNC_TEXT:
                if (sub_idx > 0u) {
                    --sub_idx;
                    stage = ST_REST_WRITE_TEXT;
                } else {
                    hooks_live = 0u;
                    update_status();
                    stage = ST_VACB_READ;
                }
                break;

            case ST_VACB_READ:
                if (reply.result == FX_OK) {
                    vacb_word_val = (uint32_t)reply.value[0];
                    stage = ST_VACB_WRITE;
                } else {
                    finish_vacb_step();
                }
                break;

            case ST_VACB_WRITE:
                finish_vacb_step();
                break;

            case ST_SEL_SAVE:
                if (!zf_sel_reply(&sel, &reply)) {
                    stage = initial_ui_done ? ST_SYNC_UI_MODE : ST_UI_QUERY;
                }
                break;

            case ST_UI_QUERY:
                if (reply.result == FX_OK && reply.bytes >= sizeof(FxUiInfo)) {
                    FxUiInfo info;
                    for (uint32_t i = 0u; i < (uint32_t)sizeof(info); ++i) {
                        ((uint8_t *)&info)[i] = reply.data[i];
                    }
                    if (info.abi == 1u && info.bytes == sizeof(info)) ui_caps = info.capabilities;
                }
                stage = ST_UI_PAGE;
                break;

            case ST_UI_PAGE:   stage = ST_UI_MODE; break;
            case ST_UI_MODE:   stage = ST_UI_VA; break;
            case ST_UI_VA:     stage = ST_UI_STATUS; break;
            case ST_UI_STATUS:
                initial_ui_done = 1u;
                stage = ST_IDLE_POLL;
                break;

            case ST_SYNC_UI_MODE:   stage = ST_SYNC_UI_VA; break;
            case ST_SYNC_UI_VA:     stage = ST_SYNC_UI_STATUS; break;
            case ST_SYNC_UI_STATUS: stage = ST_IDLE_POLL; break;

            case ST_IDLE_POLL:
                if (stopping) {
                    begin_stop_restore();
                    if (stage == ST_DISABLED) return 0;
                    break;
                }
                if (reply.result == FX_OK && reply.bytes == sizeof(FxUiEvent)) {
                    FxUiEvent ev;
                    for (uint32_t i = 0u; i < (uint32_t)sizeof(ev); ++i) {
                        ((uint8_t *)&ev)[i] = reply.data[i];
                    }
                    const int blocked = (status_code == STATUS_BAKED_EG || status_code == STATUS_PREFLIGHT_ERR);
                    if (ev.event == FX_INPUT_CHANGE && !blocked && cave_handle && mach_handle) {
                        if (ev.control == UI_MODE_ID && ev.value <= 2u) {
                            const uint32_t want = ev.value;
                            if (want != active_type) {
                                active_type = want;
                                need_sel_save = 1u;
                                /* Keep hooks live so native > Tone Mode submenu stays populated */
                                patch_action = hooks_live ? 0u : 1u;
                                stage = ST_WRITE_STATE;
                            } else {
                                stage = ST_SYNC_UI_MODE;
                            }
                        } else if (ev.control == UI_VA_ID && ev.value <= 1u) {
                            const uint32_t want_va = (ev.value == 0u) ? 1u : 0u;
                            if (want_va != va_enabled) {
                                va_enabled = want_va;
                                need_sel_save = 1u;
                                patch_action = 0u;
                                stage = ST_WRITE_STATE;
                            } else {
                                stage = ST_SYNC_UI_VA;
                            }
                        }
                    } else if (ev.event == FX_INPUT_ACTIVATE && ev.control == UI_STATUS_ID) {
                        stage = ST_SYNC_UI_MODE;
                    }
                } else if (hooks_live && !stopping && ++poll_sync_ticks >= 20u) {
                    poll_sync_ticks = 0u;
                    stage = ST_POLL_MOVIE_WORK;
                }
                break;

            case ST_POLL_MOVIE_WORK:
                if (reply.result == FX_OK && (uint32_t)reply.value[0] == 0u) {
                    stage = ST_POLL_SEL_DIRTY;
                } else {
                    stage = ST_IDLE_POLL;
                }
                break;

            case ST_POLL_SEL_DIRTY:
                if (reply.result == FX_OK && (uint32_t)reply.value[0] != 0u) {
                    stage = ST_POLL_ACTIVE_TYPE;
                } else {
                    stage = ST_IDLE_POLL;
                }
                break;

            case ST_POLL_ACTIVE_TYPE:
                if (reply.result == FX_OK && (uint32_t)reply.value[0] <= 2u) {
                    active_type = (uint32_t)reply.value[0];
                    update_status();
                    need_sel_save = 1u;
                }
                stage = ST_CLEAR_SEL_DIRTY;
                break;

            case ST_CLEAR_SEL_DIRTY:
                if (need_sel_save) {
                    start_sel_save();
                    stage = ST_SEL_SAVE;
                } else {
                    stage = ST_SYNC_UI_MODE;
                }
                break;

            default:
                stage = ST_IDLE_POLL;
                break;
            }
        }
    }

    if (stage == ST_DISABLED || client.pending) return 0;

    if (stage == ST_SETTLE) {
        if (++settle_ticks < STARTUP_SETTLE_TICKS) return 0;
        zf_sel_begin_load(&sel, "zflg");
        stage = ST_SEL_LOAD;
    }

    switch (stage) {
    case ST_OPEN_TRANS:       (void)fx_sdk_open(&client, api, "core.translation", 1u); break;
    case ST_OPEN_MACH:        (void)fx_sdk_open(&client, api, "core.machine", 1u); break;
    case ST_CHECK_BAKED_EG:   (void)submit_mach_read(api, ZF_NCTG26_LUT_NLOG, 4u); break;
    case ST_IDLE_MOVIE:       (void)submit_mach_read(api, ZF_FW_MOVIE_WORK, 4u); break;
    case ST_IDLE_CAPTURE:     (void)submit_mach_read(api, ZF_FW_CAPTURE_WORK, 4u); break;
    case ST_IDLE_OUTSTANDING: (void)submit_mach_read(api, ZF_FW_MOVIE_OUTSTANDING, 4u); break;
    case ST_SEL_LOAD:         (void)zf_sel_submit(&sel, &client, api); break;
    case ST_PROBE_CAVE_R:
        (void)submit_xl_read(api, ZF_LOG_CAVE_VA + (uint64_t)sub_idx * UINT64_C(0x1000));
        break;
    case ST_PROBE_CAVE_W:
        (void)submit_xl_write(api, pa_cave + (uint64_t)sub_idx * UINT64_C(0x1000));
        break;
    case ST_PROBE_TEXT_R:
        (void)submit_xl_read(api, (uint64_t)zf_log_text_hooks[sub_idx].va);
        break;
    case ST_PROBE_TEXT_W:
        (void)submit_xl_write(api, text_pas[sub_idx]);
        break;
    case ST_READ_TEXT_INSNS:
        (void)submit_mach_read(api, (uint64_t)zf_log_text_hooks[sub_idx].va, 4u);
        break;
    case ST_PROBE_DATA_W:
        (void)submit_xl_write(api, zf_log_data_hooks[sub_idx].vma);
        break;
    case ST_READ_DATA_PTRS:
        (void)submit_mach_read(api, zf_log_data_hooks[sub_idx].vma, 8u);
        break;
    case ST_DECL_CAVE: {
        FxBindingInfo b = {
            .kind = FX_BIND_TABLE, .abi = FX_CALL_BYTES, .version = 1u,
            .flags = FX_BIND_READ | FX_BIND_WRITE, .capabilities = FX_SDK_NATIVE,
            .bytes = ZF_LOG_PAYLOAD_BYTES, .address = pa_cave
        };
        copy_str(b.name, (uint32_t)sizeof(b.name), "zf.c301.log.cave");
        (void)fx_sdk_declare(&client, api, &b);
        break;
    }
    case ST_OPEN_CAVE:
        (void)fx_sdk_open(&client, api, "zf.c301.log.cave", 1u);
        break;
    case ST_READ_CAVE_MAGIC:
        (void)submit_mach_read(api, ZF_LOG_CAVE_VA, 4u);
        break;
    case ST_UPLOAD_PAYLOAD: {
        const uint32_t rem = ZF_LOG_PAYLOAD_BYTES - upload_off;
        const uint32_t step = rem < UPLOAD_CHUNK_BYTES ? rem : UPLOAD_CHUNK_BYTES;
        (void)fx_sdk_platform(&client, api, FX_BIND_STORE, cave_handle, upload_off, step,
                              zf_log_payload + upload_off, step);
        break;
    }
    case ST_CLEAN_CAVE_DCACHE:
        (void)submit_mach_clean(api, pa_cave + upload_start_off, ZF_LOG_PAYLOAD_BYTES - upload_start_off);
        break;
    case ST_DECL_MEMCPY: {
        FxBindingInfo b = {
            .kind = FX_BIND_FUNCTION, .abi = FX_CALL_U64_8, .version = 1u,
            .capabilities = FX_SDK_NATIVE, .address = ZF_LOG_STOCK_MEMCPY_VA
        };
        copy_str(b.name, (uint32_t)sizeof(b.name), "zf.log.memcpy");
        (void)fx_sdk_declare(&client, api, &b);
        break;
    }
    case ST_OPEN_MEMCPY:
        (void)fx_sdk_open(&client, api, "zf.log.memcpy", 1u);
        break;
    case ST_CLONE_M1: {
        const uint64_t a[8] = {
            pa_cave + ZF_LOG_CLONE_M1_OFF, ZF_LOG_STOCK_M1_VA, ZF_LOG_STOCK_M1_BYTES,
            0u, 0u, 0u, 0u, 0u
        };
        (void)fx_sdk_platform(&client, api, FX_BIND_CALL, memcpy_handle, 0u, 0u, a, (uint32_t)sizeof(a));
        break;
    }
    case ST_CLONE_M2: {
        const uint64_t a[8] = {
            pa_cave + ZF_LOG_CLONE_M2_OFF, ZF_LOG_STOCK_M2_VA, ZF_LOG_STOCK_M2_BYTES,
            0u, 0u, 0u, 0u, 0u
        };
        (void)fx_sdk_platform(&client, api, FX_BIND_CALL, memcpy_handle, 0u, 0u, a, (uint32_t)sizeof(a));
        break;
    }
    case ST_READ_TONE_ROWS_PTR:
        (void)submit_mach_read(api, ZF_TONE_DESC_ROWS_VMA, 8u);
        break;
    case ST_READ_TONE_TRANS_PTR:
        (void)submit_mach_read(api, ZF_TONE_DESC_TRANS_VMA, 8u);
        break;
    case ST_READ_TONE_CNT_WORD:
        (void)submit_mach_read(api, ZF_TONE_DESC_CNT_VMA, 8u);
        break;
    case ST_CLONE_TONE_ROWS: {
        const uint64_t a[8] = {
            pa_cave + ZF_LOG_TONE_ROWS_OFF, orig_tone_rows_ptr, 396u,
            0u, 0u, 0u, 0u, 0u
        };
        (void)fx_sdk_platform(&client, api, FX_BIND_CALL, memcpy_handle, 0u, 0u, a, (uint32_t)sizeof(a));
        break;
    }
    case ST_CLONE_TONE_TRANS: {
        const uint64_t a[8] = {
            pa_cave + ZF_LOG_TONE_TRANS_OFF, orig_tone_trans_ptr, 72u,
            0u, 0u, 0u, 0u, 0u
        };
        (void)fx_sdk_platform(&client, api, FX_BIND_CALL, memcpy_handle, 0u, 0u, a, (uint32_t)sizeof(a));
        break;
    }
    case ST_CLEAN_TONE_TABLES:
        (void)submit_mach_clean(api, pa_cave + ZF_LOG_TONE_ROWS_OFF, 0x300u);
        break;
    case ST_PATCH_CLONES:
        (void)submit_mach_write(api, pa_cave + zf_clone_patches[sub_idx].off,
                                zf_clone_patches[sub_idx].insn, 4u);
        break;
    case ST_CLEAN_CLONES_DCACHE:
        (void)submit_mach_clean(api, pa_cave + ZF_LOG_CLONE_M1_OFF,
                                (ZF_LOG_CLONE_M2_OFF - ZF_LOG_CLONE_M1_OFF) + ZF_LOG_STOCK_M2_BYTES);
        break;
    case ST_SYNC_CAVE_ICACHE:
        (void)submit_mach_isync(api, ZF_LOG_CAVE_VA, ZF_LOG_ICACHE_BYTES);
        break;
    case ST_WRITE_STATE: {
        const uint32_t want_live = (!stopping && patch_action != 2u) ? 1u : 0u;
        const uint32_t want_type = want_live ? active_type : 0u;
        const ZfLogStateHead st_img = {
            .magic         = ZF_LOG_MAGIC_VAL,
            .live          = want_live,
            .active_type   = want_type,
            .va_enabled    = va_enabled ? 1u : 0u,
            .anchor_type   = want_type,
            .anchor_init   = 0u,
            .relabel_dirty = (want_live && want_type != 0u) ? 1u : 0u,
            .pb_state      = 0u,
            .rw_state_pa   = pa_cave
        };
        /* Write only +0x00..+0x27 so B-chain slots at +0x28/+0x30 are preserved! */
        (void)fx_sdk_platform(&client, api, FX_BIND_STORE, cave_handle, 0u,
                              (uint32_t)sizeof(st_img), &st_img, (uint32_t)sizeof(st_img));
        break;
    }
    case ST_CLEAN_STATE:
        (void)submit_mach_clean(api, pa_cave, 64u);
        break;
    case ST_CHAIN_XL_R:       (void)submit_xl_read(api, chain_site_va); break;
    case ST_CHAIN_XL_W:       (void)submit_xl_write(api, chain_site_pa); break;
    case ST_CHAIN_RD:         (void)submit_mach_read(api, chain_site_va, 4u); break;
    case ST_CHAIN_SLOT_WR:    (void)submit_mach_write(api, chain_slot_pa, chain_target_va, 8u); break;
    case ST_CHAIN_SLOT_CLN:   (void)submit_mach_clean(api, chain_slot_pa, 8u); break;
    case ST_CHAIN_SITE_WR:    (void)submit_mach_write(api, chain_site_pa, chain_our_b_w, 4u); break;
    case ST_CHAIN_SITE_CLN:   (void)submit_mach_clean(api, chain_site_pa, 4u); break;
    case ST_CHAIN_SITE_ISYNC: (void)submit_mach_isync(api, chain_site_va, 4u); break;
    case ST_INST_WRITE_TEXT:
        (void)submit_mach_write(api, text_pas[sub_idx], zf_log_text_hooks[sub_idx].new_w, 4u);
        break;
    case ST_INST_CLEAN_TEXT:
        (void)submit_mach_clean(api, text_pas[sub_idx], 4u);
        break;
    case ST_INST_SYNC_TEXT:
        (void)submit_mach_isync(api, (uint64_t)zf_log_text_hooks[sub_idx].va, 4u);
        break;
    case ST_INST_WRITE_DATA:
        (void)submit_mach_write(api, zf_log_data_hooks[sub_idx].vma, zf_log_data_hooks[sub_idx].new_v, 8u);
        break;
    case ST_INST_CLEAN_DATA:
        (void)submit_mach_clean(api, zf_log_data_hooks[sub_idx].vma, 8u);
        break;
    case ST_INST_TONE_ROWS:
        (void)submit_mach_write(api, ZF_TONE_DESC_ROWS_VMA, ZF_LOG_CAVE_VA + ZF_LOG_TONE_ROWS_OFF, 8u);
        break;
    case ST_INST_TONE_TRANS:
        (void)submit_mach_write(api, ZF_TONE_DESC_TRANS_VMA, ZF_LOG_CAVE_VA + ZF_LOG_TONE_TRANS_OFF, 8u);
        break;
    case ST_INST_TONE_CNT:
        (void)submit_mach_write(api, ZF_TONE_DESC_CNT_VMA, (orig_tone_cnt_word & ~UINT64_C(0xffff)) | 11u, 8u);
        break;
    case ST_REST_TONE_CNT:
        (void)submit_mach_write(api, ZF_TONE_DESC_CNT_VMA, orig_tone_cnt_word, 8u);
        break;
    case ST_REST_TONE_TRANS:
        (void)submit_mach_write(api, ZF_TONE_DESC_TRANS_VMA, orig_tone_trans_ptr, 8u);
        break;
    case ST_REST_TONE_ROWS:
        (void)submit_mach_write(api, ZF_TONE_DESC_ROWS_VMA, orig_tone_rows_ptr, 8u);
        break;
    case ST_REST_WRITE_DATA:
        (void)submit_mach_write(api, zf_log_data_hooks[sub_idx].vma, zf_log_data_hooks[sub_idx].orig_v, 8u);
        break;
    case ST_REST_CLEAN_DATA:
        (void)submit_mach_clean(api, zf_log_data_hooks[sub_idx].vma, 8u);
        break;
    case ST_REST_WRITE_TEXT:
        (void)submit_mach_write(api, text_pas[sub_idx], zf_log_text_hooks[sub_idx].orig_w, 4u);
        break;
    case ST_REST_CLEAN_TEXT:
        (void)submit_mach_clean(api, text_pas[sub_idx], 4u);
        break;
    case ST_REST_SYNC_TEXT:
        (void)submit_mach_isync(api, (uint64_t)zf_log_text_hooks[sub_idx].va, 4u);
        break;
    case ST_VACB_READ:
        (void)submit_mach_read(api, ZF_VA_CB_WORD_ADDR, 4u);
        break;
    case ST_VACB_WRITE:
        (void)submit_mach_write(api, ZF_VA_CB_WORD_ADDR,
                                (vacb_word_val & ~UINT32_C(0xff00)) | UINT32_C(0xff00), 4u);
        break;
    case ST_SEL_SAVE:
        (void)zf_sel_submit(&sel, &client, api);
        break;
    case ST_UI_QUERY:
        (void)fx_sdk_ui_query(&client, api, 0u);
        break;
    case ST_UI_PAGE:
    case ST_UI_MODE:
    case ST_UI_VA:
    case ST_UI_STATUS:
    case ST_SYNC_UI_MODE:
    case ST_SYNC_UI_VA:
    case ST_SYNC_UI_STATUS:
        (void)submit_ui(api, stage);
        break;
    case ST_IDLE_POLL:
        (void)fx_sdk_events(&client, api);
        break;
    case ST_POLL_MOVIE_WORK:
        (void)submit_mach_read(api, ZF_FW_MOVIE_WORK, 4u);
        break;
    case ST_POLL_SEL_DIRTY:
        (void)submit_mach_read(api, pa_cave + ZF_LOG_SEL_DIRTY_OFF, 4u);
        break;
    case ST_POLL_ACTIVE_TYPE:
        (void)submit_mach_read(api, pa_cave + 8u, 4u);
        break;
    case ST_CLEAR_SEL_DIRTY:
        (void)submit_mach_write(api, pa_cave + ZF_LOG_SEL_DIRTY_OFF, 0u, 4u);
        break;
    default:
        break;
    }
    return 0;
}
