#!/usr/bin/env python3
"""Build and audit standalone zf-log.wlm against a WonderLantern/Fenestra SDK checkout."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import capstone

VA_BASE = 0x40160000
DATA_OFF = 0x04777000
DATA_VMA = 0x0A02808000
CAVE_VA = 0x412BE000
CAVE_BYTES = 0xA000
ZF_BANNED_ASCII = set("$&'<=?@\\^_`jq{|}~")
FP_REG_RE = re.compile(r"\b([vqdsb]\d{1,2}|h\d{1,2}|fpcr|fpsr)\b")
FP_MNEM_PREFIXES = (
    "fmov", "fadd", "fsub", "fmul", "fdiv", "fcmp", "fcvt",
    "scvtf", "ucvtf", "dup", "movi", "ins", "umov",
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fenestra", type=Path, required=True, help="Path to WonderLantern/Fenestra checkout")
    ap.add_argument("--eg", type=Path, default=None, help="Optional decrypted Zf C 3.01 EG payload for preimage audit")
    ap.add_argument("--zr-eg", type=Path, default=None, help="Optional user-supplied ZR 2.00 EG for official Log3G10 FW icons")
    ap.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent.parent / "build")
    args = ap.parse_args()

    repo = Path(__file__).resolve().parent.parent
    src_dir = repo / "src"
    fenestra = args.fenestra.resolve(strict=True)
    build_sdk = fenestra / "host/build_sdk_module.py"
    if not build_sdk.exists():
        raise FileNotFoundError(f"Missing Fenestra builder: {build_sdk}")

    # Hide ld.lld so Fenestra selects gnu-aarch64
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join(
        d for d in env.get("PATH", "").split(os.pathsep) if d and not (Path(d) / "ld.lld").exists()
    )

    stage = fenestra / "build" / f"_zf_log_stage_{os.getpid()}"
    try:
        (stage / "src").mkdir(parents=True, exist_ok=True)
        for f in src_dir.glob("*.[ch]"):
            shutil.copy2(f, stage / "src" / f.name)
        if args.zr_eg is not None:
            gen_cmd = [
                sys.executable, str(repo / "tools/generate_payload.py"),
                "--zr-eg", str(args.zr_eg.resolve(strict=True)),
                "--out", str(stage / "src/zf_log_payload.h"),
            ]
            if args.eg is not None:
                gen_cmd.extend(["--eg", str(args.eg.resolve(strict=True))])
            subprocess.run(gen_cmd, check=True, env=env)
        subprocess.run([
            sys.executable, str(build_sdk), str(stage / "src/module.c"),
            "--id", "zf-log", "--target", "zf-c301", "--optimize", "s",
            "--output-dir", str(stage / "out"),
        ], check=True, env=env)

        report = json.loads((stage / "out/module.json").read_text(encoding="utf-8"))
        assert report["preflight"]["relocations"] == 0, f"Non-zero relocations: {report['preflight']['relocations']}"
        assert report["preflight"]["entry_abi"] == 1
        assert report["simd"] is False

        # Capstone zero-FP/SIMD audit on EL0 module.elf .text
        objcopy = shutil.which("aarch64-linux-gnu-objcopy", path=env["PATH"])
        assert objcopy, "aarch64-linux-gnu-objcopy not in PATH"
        txt_bin = stage / "out/module.text.bin"
        subprocess.run([objcopy, "-O", "binary", "-j", ".text", str(stage / "out/module.elf"), str(txt_bin)],
                       check=True, env=env)
        code = txt_bin.read_bytes()
        cs = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)
        for off in range(0, len(code), 4):
            ins = next(cs.disasm(code[off:off + 4], off))
            assert not (FP_REG_RE.search(ins.op_str.lower()) or ins.mnemonic.lower().startswith(FP_MNEM_PREFIXES)), (
                f"Banned FP/SIMD in EL0 @ +0x{off:x}: {ins.mnemonic} {ins.op_str}"
            )

        # ZF_FONT.md glyph audit on ZF_UI_STR(...)
        mod_txt = (src_dir / "module.c").read_text(encoding="utf-8")
        ui_strs = re.findall(r'ZF_UI_STR\s*\(\s*"((?:\\.|[^"\\])*)"\s*\)', mod_txt)
        for s in ui_strs:
            for ch in s:
                assert 0x20 <= ord(ch) <= 0x7E and ch not in ZF_BANNED_ASCII, f"Banned glyph {ch!r} in {s!r}"

        # Optional EG preimage + cave zero-ness check
        if args.eg is not None:
            eg = args.eg.read_bytes()
            hdr = (src_dir / "zf_log_payload.h").read_text(encoding="utf-8")
            assert not any(eg[CAVE_VA - VA_BASE : CAVE_VA + CAVE_BYTES - VA_BASE]), "Cave non-zero in EG!"
            for va, orig, _ in re.findall(r"\{\s*(0x4[01][0-9a-fA-F]{6})u,\s*(0x[0-9a-fA-F]{8})u,\s*(0x[0-9a-fA-F]{8})u\s*\}", hdr):
                got = struct.unpack_from("<I", eg, int(va, 16) - VA_BASE)[0]
                assert got == int(orig, 16), f".text preimage mismatch @ {va}: {got:#x} != {orig}"
            for vma, orig, _ in re.findall(r"\{\s*UINT64_C\((0x0a02[0-9a-fA-F]{6})\),\s*UINT64_C\((0x[0-9a-fA-F]+)\),\s*UINT64_C\((0x[0-9a-fA-F]+)\)\s*\}", hdr):
                got = struct.unpack_from("<Q", eg, DATA_OFF + (int(vma, 16) - DATA_VMA))[0]
                assert got == int(orig, 16), f".data preimage mismatch @ {vma}: {got:#x} != {orig}"

        out_dir = args.output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stage / "out/zf-log.wlm", out_dir / "zf-log.wlm")
        shutil.copy2(stage / "out/module.elf", out_dir / "module.elf")
        shutil.copy2(stage / "out/module.json", out_dir / "module.json")
        mod = report["modules"][0]
        print(json.dumps({
            "status": "PASS",
            "wlm": str(out_dir / "zf-log.wlm"),
            "bytes": mod["bytes"],
            "sha256": mod["sha256"],
            "relocations": 0,
            "el0_insns_no_fp_simd": len(code) // 4,
            "ui_strings_checked": len(ui_strs),
        }, indent=2))
    finally:
        shutil.rmtree(stage, ignore_errors=True)


if __name__ == "__main__":
    main()
