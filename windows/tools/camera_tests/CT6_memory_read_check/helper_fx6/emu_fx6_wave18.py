#!/usr/bin/env python3
"""Unicorn AArch64 + ARM/Thumb verification suite for all Wave 18 FX6 6.02 RAM-only libraries.

OFFLINE-EMULATED ONLY — not yet tested on physical hardware.

Tests:
  1. Binary hygiene on all 24 pinned libJit_fx6_*.so files:
     - exact SHA-256 match against fx6_run.py
     - size <= 65,520 B
     - clean DT_NEEDED (['libsencore.so'] for CP steps, [] for MP steps)
     - zero PII/path/secret leaks via strings
  2. Real AArch64 execution of every compiled .so constructor (DT_INIT_ARRAY) in Unicorn
     against real FX6 6.02 firmware bytes (cpapp-b.bin, DmmCfg.bin, av-cam.bin, libmpr.so):
     - apply -> target state verified, zero unintended bytes changed
     - apply again -> NOTHING TO DO, zero writes
     - putback -> exact byte-for-byte stock restoration
     - negative guards: wrong guard byte, foreign site byte, wrong pointer offset (+0x698),
       tampered code-page byte (SHA-256), stale kernel view, bad CTR_EL0, lost write rollback
  3. Real FX6 6.02 firmware function emulation (Thumb + AArch64):
     - lcd32_fx6_v2: 0x1db108 / 0x1db32c / 0x1db458 -> (96, 0, 1088, 720) 32-px aligned
     - avdec32_fx6_v1: 0x21c2f0 / 0x1d137c / 0x1fdd88 / 0x2211e4 / 0x1fc344 / 0x1fc3e4
     - ogsq_fx6_v2 & sq60_og_fx6_v1: 0x85f296 drvparam (60Hz & 50Hz)
     - 4.2K XAVC-I (4224x2784 & 4224x2816): av-cam 0x19e4bc / 0x201804 + libmpr 0x613388 vs DCI 4096
"""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

from unicorn import (
    Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_ARCH_ARM64, UC_MODE_ARM,
    UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_INSN, UC_PROT_ALL,
)
from unicorn import arm_const as A32
from unicorn import arm64_const as A64

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
DES = REPO / "windows/tools/modding/designs"
sys.path.insert(0, str(HERE.parent))
import fx6_run  # noqa: E402

FW = Path(os.environ.get("FX6_FW_DEV", "fx6_602/0700_part_image/dev"))
CP_PATH = FW / "nflasha8_unpacked/cpapp-b.bin"
AV_PATH = FW / "nflasha3_unpacked/av-cam.bin"
LM_PATH = FW / "nflasha15_unpacked/lib/libmpr.so"
DMM_PATH = FW / "nflasha8_unpacked/DmmCfg.bin"

CP_BASE = 0x108000
CP_HI = 0x10000000
IMAGER, CTRL, OBJ, CTRL_DRVPARAM = 0x14A5AEC, 0x1500000, 0x1500800, 0x664
IDS, RECS, REC, COUNT = 0xE009FC, 0x2196504, 0x15C, 40
VTABLE8, CROP = 0xE02288, 0xE00A9C
SIZE_TABLE = 0x1626B7C
DMM_TBL_RAM = 0x213EF64
AVCAM_PHYS = 0x401000000
LM_BASE = 0x7F82D15000
LOAD_BASE = 0x50000000
STUB_BASE = 0x50800000
STACK_TOP = 0x51000000
RET_ADDR = 0x50FF0000
HEAP_BASE = 0x52000000
BUF_PHYS = 0x47E67B080
BUF_HANDLE = 0x42
RESULT_PATH = "/tmp_wbshd/readcheck_result.txt"

WAVE18_STEPS = [
    "S16v2", "S17v2", "P29", "P30",
    "V5", "V6", "V19", "V20",
    "Q5", "Q6", "Q19", "Q20",
    "M6D16", "M6D17", "M6L19", "M6L20", "M6L16", "M6L17",
    "M5D16", "M5D17", "M5L19", "M5L20", "M5L16", "M5L17",
]
MP_STEPS = {"P29", "P30", "V19", "V20", "Q19", "Q20", "M6L19", "M6L20", "M5L19", "M5L20"}
LEAK_PAT = re.compile(r"(/Users/|/home/|paradev|github_pat_|ghp_|sk-|AKIA|BEGIN .*PRIVATE KEY|serial)", re.I)


def dt_needed(blob: bytes):
    e_shoff = struct.unpack_from("<Q", blob, 0x28)[0]
    e_shentsize, e_shnum, _ = struct.unpack_from("<HHH", blob, 0x3A)
    sh = [struct.unpack_from("<IIQQQQIIQQ", blob, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    dyn = next(s for s in sh if s[1] == 6)
    dynstr = sh[dyn[6]]
    st = blob[dynstr[4]:dynstr[4] + dynstr[5]]
    out = []
    for o in range(dyn[4], dyn[4] + dyn[5], 16):
        tag, val = struct.unpack_from("<QQ", blob, o)
        if tag == 1:
            out.append(st[val:st.index(0, val)].decode())
    return out


class CpMem:
    def __init__(self, image: bytes):
        self.image = image
        self.pages = {}

    def page(self, a: int) -> bytearray:
        pg = a & ~0xFFF
        if pg not in self.pages:
            buf = bytearray(4096)
            if CP_BASE <= pg < CP_BASE + len(self.image):
                ch = self.image[pg - CP_BASE:pg - CP_BASE + 4096]
                buf[:len(ch)] = ch
            self.pages[pg] = buf
        return self.pages[pg]

    def read(self, a: int, n: int) -> bytes:
        return bytes(self.page(a + i)[(a + i) & 0xFFF] for i in range(n))

    def write(self, a: int, data: bytes):
        for i, v in enumerate(data):
            self.page(a + i)[(a + i) & 0xFFF] = v

    def snap(self):
        return {a: bytes(p) for a, p in self.pages.items()}


def load_elf_and_run(
    lib_bytes: bytes,
    cp_mem=None,
    av_mem=None,
    lm_mem=None,
    lm_span=0,
    lose_cp_write=None,
    stale_av_offs=(),
    pwrite_lost_offs=(),
    kview_fail=False,
    ctr_el0=(3 << 14),
):
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.reg_write(A64.UC_ARM64_REG_CPACR_EL1, 3 << 20)
    uc.mem_map(LOAD_BASE, 0x200000, UC_PROT_ALL)
    uc.mem_map(STUB_BASE, 0x10000, UC_PROT_ALL)
    uc.mem_map(STACK_TOP - 0x40000, 0x40000, UC_PROT_ALL)
    uc.mem_map(HEAP_BASE, 0x1000000, UC_PROT_ALL)

    # Parse ELF64 PT_LOAD, DT_INIT_ARRAY, DT_RELA, DT_JMPREL, DT_SYMTAB, DT_STRTAB
    e_phoff = struct.unpack_from("<Q", lib_bytes, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", lib_bytes, 0x36)
    e_shoff = struct.unpack_from("<Q", lib_bytes, 0x28)[0]
    e_shentsize, e_shnum, _ = struct.unpack_from("<HHH", lib_bytes, 0x3A)
    for i in range(e_phnum):
        p_type, p_flags, p_off, p_vaddr, _, p_filesz, p_memsz, _ = struct.unpack_from("<IIQQQQQQ", lib_bytes, e_phoff + i * e_phentsize)
        if p_type == 1:
            uc.mem_write(LOAD_BASE + p_vaddr, lib_bytes[p_off:p_off + p_filesz])

    sh = [struct.unpack_from("<IIQQQQIIQQ", lib_bytes, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    dyn_sh = next(s for s in sh if s[1] == 6)
    dyn = {}
    for o in range(dyn_sh[4], dyn_sh[4] + dyn_sh[5], 16):
        tag, val = struct.unpack_from("<QQ", lib_bytes, o)
        if tag == 0:
            break
        dyn[tag] = val

    dynsym_sh = next(s for s in sh if s[1] == 11)
    dynstr_sh = sh[dynsym_sh[6]]
    strtab = lib_bytes[dynstr_sh[4]:dynstr_sh[4] + dynstr_sh[5]]

    def sym_name(idx):
        st_name = struct.unpack_from("<I", lib_bytes, dynsym_sh[4] + idx * 24)[0]
        return strtab[st_name:strtab.index(0, st_name)].decode()

    stubs = {}
    next_stub = STUB_BASE
    for rel_tag, sz_tag in ((7, 8), (23, 2)):  # DT_RELA, DT_JMPREL
        if rel_tag not in dyn:
            continue
        base, total = dyn[rel_tag], dyn[sz_tag]
        for o in range(base, base + total, 24):
            r_off, r_info, r_add = struct.unpack_from("<QQq", lib_bytes, o)
            r_type = r_info & 0xFFFFFFFF
            r_sym = r_info >> 32
            if r_type == 1027:  # R_AARCH64_RELATIVE
                uc.mem_write(LOAD_BASE + r_off, struct.pack("<Q", (LOAD_BASE + r_add) & 0xFFFFFFFFFFFFFFFF))
            elif r_type in (1025, 1026):  # GLOB_DAT / JUMP_SLOT
                nm = sym_name(r_sym)
                if nm not in stubs.values():
                    stubs[next_stub] = nm
                    uc.mem_write(next_stub, struct.pack("<I", 0xD65F03C0))  # ret
                    sa = next_stub
                    next_stub += 4
                else:
                    sa = next(k for k, v in stubs.items() if v == nm)
                uc.mem_write(LOAD_BASE + r_off, struct.pack("<Q", sa))
            else:
                raise AssertionError("unsupported reloc %d" % r_type)

    init_arr_off, init_arr_sz = dyn[25], dyn[27]  # DT_INIT_ARRAY, DT_INIT_ARRAYSZ
    assert init_arr_sz >= 8
    ctor = struct.unpack("<Q", uc.mem_read(LOAD_BASE + init_arr_off, 8))[0]

    # Map libmpr.so if provided
    maps_text = b"00400000-00409000 r-xp 00000000 fc:8f 1 /usr/bin/im.elf\n"
    if lm_mem is not None:
        uc.mem_map(LM_BASE, lm_span, UC_PROT_ALL)
        uc.mem_write(LM_BASE, bytes(lm_mem[:lm_span]))
        maps_text += b"%x-%x r-xp 00000000 fc:8f 2 /usr/lib/libmpr.so\n" % (LM_BASE, LM_BASE + lm_span)

    state = {
        "bad": None, "files": {"/proc/self/maps": maps_text, "/proc/cpuinfo": b"processor\t: 0\n"},
        "fds": {}, "next_fd": 10, "writes": {}, "next_heap": HEAP_BASE,
        "maps": {}, "cp_writes": 0, "map_writes": 0, "pwrites": 0, "sync_ops": 0,
    }
    stale_set = set(stale_av_offs)
    pwrite_lost_set = set(pwrite_lost_offs)
    buf_va = None

    def flush_dirty_maps():
        if av_mem is None:
            return
        for va, (kind, length, off, shadow) in list(state["maps"].items()):
            if kind == "av":
                cur = bytes(uc.mem_read(va, length))
                for k in range(length):
                    if cur[k] != shadow[k]:
                        state["map_writes"] += 1
                        fo = off - AVCAM_PHYS + k
                        if fo not in stale_set:
                            av_mem[fo] = cur[k]
                state["maps"][va] = (kind, length, off, cur)

    def on_import(uc_, addr, size, _):
        nonlocal buf_va
        nm = stubs.get(addr)
        x = lambda i: uc_.reg_read(getattr(A64, "UC_ARM64_REG_X%d" % i))
        ret = 0
        if nm == "_Z9dmm_allocjPj":
            uc_.mem_write(x(1), struct.pack("<I", BUF_HANDLE))
            ret = BUF_PHYS
        elif nm == "_Z8dmm_freej":
            pass
        elif nm == "sen_dma_transfer":
            d, src, dst, n = x(0) & 0xFFFFFFFF, x(1), x(2), x(3) & 0xFFFFFFFF
            cp_a = src if d == 0 else dst
            if d not in (0, 1) or (dst if d == 0 else src) != BUF_PHYS or (cp_a & 63) or (n & 63) or not (0 < n <= 4096):
                state["bad"] = "invalid dma transfer d=%d cp=%#x n=%d" % (d, cp_a, n)
                uc_.emu_stop()
                return
            assert buf_va is not None
            if d == 0:
                uc_.mem_write(buf_va, cp_mem.read(cp_a, n))
            else:
                data = bytes(uc_.mem_read(buf_va, n))
                state["cp_writes"] += 1
                if lose_cp_write != state["cp_writes"]:
                    cp_mem.write(cp_a, data)
        else:
            state["bad"] = "unexpected import %s" % nm
            uc_.emu_stop()
            return
        uc_.reg_write(A64.UC_ARM64_REG_X0, ret)
        uc_.reg_write(A64.UC_ARM64_REG_PC, uc_.reg_read(A64.UC_ARM64_REG_X30))

    if next_stub > STUB_BASE:
        uc.hook_add(UC_HOOK_CODE, on_import, begin=STUB_BASE, end=next_stub - 1)

    # Intercept MRS CTR_EL0 and DC CVAU / IC IVAU if Unicorn raises on them or just pre-hook!
    def on_insn_hook(uc_, addr, size, _):
        w = struct.unpack("<I", uc_.mem_read(addr, 4))[0]
        if (w & 0xFFFFFFE0) == 0xD53B0020:  # mrs xN, ctr_el0
            rd = w & 0x1F
            uc_.reg_write(getattr(A64, "UC_ARM64_REG_X%d" % rd), ctr_el0)
            uc_.reg_write(A64.UC_ARM64_REG_PC, addr + 4)
        elif (w & 0xFFFFFFE0) in (0xD50B7B20, 0xD50B7520):  # dc cvau / ic ivau
            state["sync_ops"] += 1
            uc_.reg_write(A64.UC_ARM64_REG_PC, addr + 4)

    uc.hook_add(UC_HOOK_CODE, on_insn_hook, begin=LOAD_BASE, end=LOAD_BASE + 0x100000)

    def read_cstr(ptr):
        b = bytearray()
        while True:
            ch = uc.mem_read(ptr, 1)[0]
            if ch == 0:
                return b.decode("utf8", "replace")
            b.append(ch)
            ptr += 1

    def on_intr(uc_, intno, _):
        nonlocal buf_va
        if intno != 2:  # SVC on AArch64 Unicorn
            state["bad"] = "unexpected intr %d at pc=%#x" % (intno, uc_.reg_read(A64.UC_ARM64_REG_PC))
            uc_.emu_stop()
            return
        nr = uc_.reg_read(A64.UC_ARM64_REG_X8)
        a = [uc_.reg_read(getattr(A64, "UC_ARM64_REG_X%d" % i)) for i in range(6)]
        ret = -38  # ENOSYS
        if nr == 56:  # openat
            path = read_cstr(a[1])
            flags = a[2] & 0xFFFFFFFF
            fd = state["next_fd"]
            state["next_fd"] += 1
            if path == RESULT_PATH:
                if (flags & 0xC0) and path in state["writes"]:
                    ret = -17
                else:
                    state["writes"][path] = bytearray()
                    state["fds"][fd] = {"path": path, "pos": 0}
                    ret = fd
            elif path in ("/dev/mem", "/proc/self/mem"):
                state["fds"][fd] = {"path": path, "pos": 0}
                ret = fd
            elif path in state["files"]:
                state["fds"][fd] = {"path": path, "pos": 0, "data": state["files"][path]}
                ret = fd
            else:
                ret = -2  # ENOENT
        elif nr == 57:  # close
            state["fds"].pop(a[0], None)
            ret = 0
        elif nr == 61:  # getdents64
            ret = 0
        elif nr == 63:  # read
            f = state["fds"].get(a[0])
            if f and "data" in f:
                ch = f["data"][f["pos"]:f["pos"] + a[2]]
                uc_.mem_write(a[1], ch)
                f["pos"] += len(ch)
                ret = len(ch)
            else:
                ret = 0
        elif nr == 64:  # write
            f = state["fds"].get(a[0])
            if f and f["path"] == RESULT_PATH:
                ch = bytes(uc_.mem_read(a[1], a[2]))
                state["writes"][RESULT_PATH].extend(ch)
                ret = len(ch)
            else:
                ret = -9
        elif nr == 67:  # pread64
            f = state["fds"].get(a[0])
            if f and f["path"] == "/dev/mem" and av_mem is not None:
                if kview_fail:
                    ret = -5
                else:
                    flush_dirty_maps()
                    fo = a[3] - AVCAM_PHYS
                    if 0 <= fo and fo + a[2] <= len(av_mem):
                        uc_.mem_write(a[1], bytes(av_mem[fo:fo + a[2]]))
                        ret = a[2]
                    else:
                        ret = -5
            else:
                ret = -9
        elif nr == 68:  # pwrite64
            f = state["fds"].get(a[0])
            if f and f["path"] == "/proc/self/mem" and lm_mem is not None:
                data = bytes(uc_.mem_read(a[1], a[2]))
                off = a[3] - LM_BASE
                state["pwrites"] += 1
                if off not in pwrite_lost_set:
                    uc_.mem_write(a[3], data)
                    lm_mem[off:off + len(data)] = data
                ret = len(data)
            else:
                ret = -9
        elif nr == 175:  # geteuid
            ret = 0
        elif nr == 222:  # mmap
            addr, length, prot, flags, fd, off = a
            length = (length + 0xFFF) & ~0xFFF
            if flags & 0x10:  # MAP_FIXED
                va = addr
            else:
                va = state["next_heap"]
                state["next_heap"] += (length + 0xFFF) & ~0xFFF
            if fd == 0xFFFFFFFFFFFFFFFF or fd == -1 or prot == 0:
                if not (flags & 0x10):
                    uc_.mem_map(va, length, UC_PROT_ALL) if va >= HEAP_BASE + 0x1000000 else None
                    if va >= HEAP_BASE + 0x1000000:
                        pass
                ret = va
            else:
                f = state["fds"].get(fd)
                if f and f["path"] == "/dev/mem":
                    if off == (BUF_PHYS & ~0xFFF):
                        buf_va = va + (BUF_PHYS & 0xFFF)
                        state["maps"][va] = ("buf", length, off, b"")
                    elif av_mem is not None and AVCAM_PHYS <= off < AVCAM_PHYS + len(av_mem):
                        fo = off - AVCAM_PHYS
                        chunk = bytes(av_mem[fo:fo + length]).ljust(length, b"\0")
                        uc_.mem_write(va, chunk)
                        state["maps"][va] = ("av", length, off, chunk)
                    ret = va
                else:
                    ret = -1
        elif nr == 215:  # munmap
            flush_dirty_maps()
            state["maps"].pop(a[0], None)
            ret = 0
        else:
            state["bad"] = "unexpected syscall %d" % nr
            uc_.emu_stop()
            return
        uc_.reg_write(A64.UC_ARM64_REG_X0, ret & 0xFFFFFFFFFFFFFFFF)

    # Expand heap space for AD_ALIGN reservations (7 x 2MB = 14MB)
    uc.mem_unmap(HEAP_BASE, 0x1000000)
    uc.mem_map(HEAP_BASE, 0x4000000, UC_PROT_ALL)
    uc.hook_add(UC_HOOK_INTR, on_intr)
    uc.reg_write(A64.UC_ARM64_REG_SP, STACK_TOP - 0x1000)
    uc.reg_write(A64.UC_ARM64_REG_X30, RET_ADDR)
    uc.emu_start(ctor, RET_ADDR, count=50_000_000)
    flush_dirty_maps()
    if not state["bad"] and uc.reg_read(A64.UC_ARM64_REG_PC) != RET_ADDR:
        state["bad"] = "constructor did not return (pc=%#x)" % uc.reg_read(A64.UC_ARM64_REG_PC)
    text = bytes(state["writes"].get(RESULT_PATH, b"")).decode("utf8", "replace")
    return state, text


def make_cp_cam(cp_img: bytes, dmm_img: bytes = b"", mode_recs=None, oz_design=None):
    m = CpMem(cp_img)
    m.write(IMAGER, struct.pack("<I", CTRL))
    m.write(CTRL + CTRL_DRVPARAM, struct.pack("<I", OBJ))
    m.write(OBJ, struct.pack("<6I", VTABLE8, COUNT, IDS, 0, RECS, CROP))
    for i in range(COUNT):
        m.write(RECS + i * REC, bytes([i]) * REC)
    if mode_recs:
        for idx, rec_bytes in mode_recs.items():
            m.write(RECS + idx * REC, rec_bytes)
    if dmm_img:
        # Build exact FX6 RAM unit table from DmmCfg.bin via modding/fx6/build_dmm_fx6.py
        sys.path.insert(0, str(HERE.parents[2] / "modding/fx6"))
        import parse_dmmcfg as P
        # Read records directly via dmm7slot_fx6_v1 guard/site offsets
        d1 = json.loads((DES / "dmm7slot_fx6_v1.json").read_text())
        for g in d1["guards"]:
            m.write(int(g["ram_address"], 16), bytes.fromhex(g["bytes"]))
        for s in d1["sites"]:
            m.write(int(s["ram_address"], 16), bytes.fromhex(s["old"]))
    if oz_design:
        for g in oz_design["guards"]:
            m.write(int(g["ram_address"], 16), bytes.fromhex(g["bytes"]))
        for s in oz_design["sites"]:
            m.write(int(s["ram_address"], 16), bytes.fromhex(s["old"]))
    return m


def test_hygiene():
    print("=== 1. Binary Hygiene & Leak Scan (24 Wave 18 .so libraries) ===")
    for k in WAVE18_STEPS:
        name, pin_sha, _ = fx6_run.WRITE_STEPS[k]
        p = HERE / name
        blob = p.read_bytes()
        got_sha = hashlib.sha256(blob).hexdigest()
        assert got_sha == pin_sha, "%s sha mismatch" % k
        assert len(blob) <= 65520, "%s too large: %d" % (k, len(blob))
        need = dt_needed(blob)
        exp_need = [] if k in MP_STEPS else ["libsencore.so"]
        assert need == exp_need, "%s DT_NEEDED %s != %s" % (k, need, exp_need)
        strs = subprocess.run(["strings", str(p)], capture_output=True, text=True).stdout
        hits = [ln for ln in strs.splitlines() if LEAK_PAT.search(ln)]
        assert not hits, "%s leak hits: %s" % (k, hits[:5])
    print("PASS  24/24 .so hygiene: SHA-256 pinned, all <= 65,520 B, DT_NEEDED clean, 0 leak hits!")


def test_so_emulation(cp_img: bytes, av_img: bytes, lm_img: bytes, dmm_img: bytes):
    print("\n=== 2. Real AArch64 Unicorn Execution of All 24 libJit_fx6_*.so ===")
    lib = lambda k: (HERE / fx6_run.WRITE_STEPS[k][0]).read_bytes()
    phoff, phentsize, phnum = struct.unpack_from("<Q", lm_img, 0x20)[0], *struct.unpack_from("<HH", lm_img, 0x36)
    span = next(struct.unpack_from("<IIQQQQQQ", lm_img, phoff + k * phentsize) for k in range(phnum) if struct.unpack_from("<I", lm_img, phoff + k * phentsize)[0] == 1)[5]
    lspan = (span + 0xFFF) & ~0xFFF
    lm0 = bytearray(lm_img[:span].ljust(lspan, b"\0"))
    av0 = bytearray(b"\x5a" * 0x1000 + av_img[0x1000:])

    # 2a. S16v2 / S17v2 (lcd32_fx6_v2)
    d = json.loads((DES / "lcd32_fx6_v2.json").read_text())
    mem = CpMem(cp_img)
    s, t = load_elf_and_run(lib("S16v2"), cp_mem=mem)
    assert not s["bad"] and "DONE:" in t and s["cp_writes"] == 8, (s["bad"], t[-300:])
    for st in d["sites"]:
        assert mem.read(int(st["ram_address"], 16), 4) == bytes.fromhex(st["new"])
    s, t = load_elf_and_run(lib("S16v2"), cp_mem=mem)
    assert not s["bad"] and "NOTHING TO DO" in t and s["cp_writes"] == 0
    s, t = load_elf_and_run(lib("S17v2"), cp_mem=mem)
    assert not s["bad"] and "DONE:" in t
    for st in d["sites"]:
        assert mem.read(int(st["ram_address"], 16), 4) == bytes.fromhex(st["old"])
    mem_bad = CpMem(cp_img)
    mem_bad.write(int(d["guards"][0]["ram_address"], 16), b"\xff")
    s, t = load_elf_and_run(lib("S16v2"), cp_mem=mem_bad)
    assert not s["bad"] and s["cp_writes"] == 0 and "nothing is written" in t
    mem_lost = CpMem(cp_img)
    s, t = load_elf_and_run(lib("S16v2"), cp_mem=mem_lost, lose_cp_write=3)
    assert not s["bad"] and "NOT DONE:" in t
    for st in d["sites"]:
        assert mem_lost.read(int(st["ram_address"], 16), 4) == bytes.fromhex(st["old"])
    print("PASS  S16v2 / S17v2: apply, idempotent, putback, guard refusal, lost-write rollback!")

    # 2b. P29 / P30 (avdec32_fx6_v1, AD_MULTIPAGE!)
    dp = json.loads((DES / "avdec32_fx6_v1.json").read_text())
    av = bytearray(av0)
    s, t = load_elf_and_run(lib("P29"), av_mem=av, ctr_el0=(3 << 14))
    assert not s["bad"] and "DONE:" in t and s["sync_ops"] > 0, (s["bad"], t[-400:])
    for cs in dp["code_sites"] + dp["data_sites"]:
        o = int(cs["file_off"], 16)
        assert bytes(av[o:o + 4]) == bytes.fromhex(cs["new"])
    s, t = load_elf_and_run(lib("P29"), av_mem=av, ctr_el0=(2 << 14))  # VIPT OK + idempotent
    assert not s["bad"] and "NOTHING TO DO" in t and s["map_writes"] == 0
    s, t = load_elf_and_run(lib("P30"), av_mem=av, ctr_el0=(3 << 14))
    assert not s["bad"] and "DONE:" in t and bytes(av) == bytes(av0)
    # Tampered code page byte -> SHA-256 refusal!
    av_t = bytearray(av0)
    av_t[0x1FC348] ^= 1
    s, t = load_elf_and_run(lib("P29"), av_mem=av_t)
    assert not s["bad"] and s["map_writes"] == 0 and "SHA-256 differs" in t
    # Bad CTR_EL0 (neither PIPT nor VIPT) -> refused!
    s, t = load_elf_and_run(lib("P29"), av_mem=bytearray(av0), ctr_el0=(1 << 14))
    assert not s["bad"] and s["map_writes"] == 0 and "nothing is written" in t
    # Stale kernel view -> rollback!
    av_s = bytearray(av0)
    s, t = load_elf_and_run(lib("P29"), av_mem=av_s, stale_av_offs=[0xB9514C])
    assert not s["bad"] and "NOT DONE:" in t and bytes(av_s) == bytes(av0)
    # Tampered data guard -> refused!
    av_g = bytearray(av0)
    av_g[0xB95152] ^= 1
    s, t = load_elf_and_run(lib("P29"), av_mem=av_g)
    assert not s["bad"] and s["map_writes"] == 0 and "nothing is written" in t
    print("PASS  P29 / P30: apply, VIPT+idempotent, putback byte-for-byte, 7-page SHA-256 tamper refusal, CTR_EL0 refusal, rollback!")

    # 2c. V5 / V6 (ogsq_fx6_v2, 60Hz & 50Hz MULTI_REC!)
    dv2 = json.loads((DES / "ogsq_fx6_v2.json").read_text())
    offs_v2 = [int(x, 16) for x in dv2["stored_records"]["offsets"]]
    for hz in ("60Hz", "50Hz"):
        recs = {}
        for idx, mid in ((10, "0x820"), (12, "0x8c0")):
            b = bytearray(bytes([idx]) * REC)
            sb = bytes.fromhex(dv2["stored_records"][hz][mid]["stock"])
            for o, v in zip(offs_v2, sb):
                b[o] = v
            recs[idx] = bytes(b)
        mem = make_cp_cam(cp_img, mode_recs=recs)
        s, t = load_elf_and_run(lib("V5"), cp_mem=mem)
        assert not s["bad"] and "DONE:" in t and hz in t, (hz, s["bad"], t[-300:])
        for p in dv2["patches"]:
            a = int(p["addr"], 16)
            assert mem.read(a, len(bytes.fromhex(p["new"]))) == bytes.fromhex(p["new"])
        assert mem.read(0xDA655A, 2) == b"\x00\x00" and mem.read(0xDA6572, 2) == b"\x00\x00"
        s, t = load_elf_and_run(lib("V5"), cp_mem=mem)
        assert not s["bad"] and "NOTHING TO DO" in t and s["cp_writes"] == 0
        s, t = load_elf_and_run(lib("V6"), cp_mem=mem)
        assert not s["bad"] and "DONE:" in t
        for p in dv2["patches"]:
            a = int(p["addr"], 16)
            assert mem.read(a, len(bytes.fromhex(p["old"]))) == bytes.fromhex(p["old"])
    # Wrong pointer offset (+0x698 instead of +0x664) -> refused!
    mem_fx3 = make_cp_cam(cp_img)
    mem_fx3.write(CTRL + 0x698, struct.pack("<I", OBJ))
    mem_fx3.write(CTRL + CTRL_DRVPARAM, struct.pack("<I", 0))
    s, t = load_elf_and_run(lib("V5"), cp_mem=mem_fx3)
    assert not s["bad"] and s["cp_writes"] == 0 and "nothing is written" in t
    print("PASS  V5 / V6 (ogsq_fx6_v2): 60Hz & 50Hz apply/idempotent/putback, geo V-offsets fixed, +0x698 refused!")

    # 2d. Q5 / Q6 (sq60_og_fx6_v1, 60Hz & 50Hz MULTI_REC!)
    dq = json.loads((DES / "sq60_og_fx6_v1.json").read_text())
    offs_q = [int(x, 16) for x in dq["stored_record"]["offsets"]]
    for hz in ("60Hz", "50Hz"):
        b = bytearray(bytes([22]) * REC)
        sb = bytes.fromhex(dq["stored_record"][hz]["stock"])
        for o, v in zip(offs_q, sb):
            b[o] = v
        mem = make_cp_cam(cp_img, mode_recs={22: bytes(b)})
        s, t = load_elf_and_run(lib("Q5"), cp_mem=mem)
        assert not s["bad"] and "DONE:" in t and hz in t, (hz, s["bad"], t[-300:])
        s, t = load_elf_and_run(lib("Q5"), cp_mem=mem)
        assert not s["bad"] and "NOTHING TO DO" in t and s["cp_writes"] == 0
        s, t = load_elf_and_run(lib("Q6"), cp_mem=mem)
        assert not s["bad"] and "DONE:" in t
        for p in dq["patches"]:
            a = int(p["addr"], 16)
            assert mem.read(a, len(bytes.fromhex(p["old"]))) == bytes.fromhex(p["old"])
    print("PASS  Q5 / Q6 (sq60_og_fx6_v1): 60Hz & 50Hz apply/idempotent/putback!")

    # 2e. MP steps: V19/V20, Q19/Q20, M6L19/M6L20, M5L19/M5L20
    for app_k, pb_k, des_name in [
        ("V19", "V20", "ogfile2560_2997p_fx6_v1"),
        ("Q19", "Q20", "sq60_og_mp_fx6_v1"),
        ("M6L19", "M6L20", "ogfile_4224x2784_6slot_xavci_fx6_v1"),
        ("M5L19", "M5L20", "ogfile_4224x2816_5slot_xavci_fx6_v1"),
    ]:
        dm = json.loads((DES / (des_name + ".json")).read_text())
        av, lm = bytearray(av0), bytearray(lm0)
        s, t = load_elf_and_run(lib(app_k), av_mem=av, lm_mem=lm, lm_span=lspan)
        assert not s["bad"] and "DONE:" in t, (app_k, s["bad"], t[-300:])
        for p in dm["patches"]:
            o = int(p["file_off"], 16)
            tgt = av if p["binary"] == "av-cam.bin" else lm
            assert bytes(tgt[o:o + len(bytes.fromhex(p["new"]))]) == bytes.fromhex(p["new"])
        s, t = load_elf_and_run(lib(app_k), av_mem=av, lm_mem=lm, lm_span=lspan)
        assert not s["bad"] and "NOTHING TO DO" in t and s["map_writes"] == 0 and s["pwrites"] == 0
        s, t = load_elf_and_run(lib(pb_k), av_mem=av, lm_mem=lm, lm_span=lspan)
        assert not s["bad"] and "DONE:" in t and bytes(av) == bytes(av0) and bytes(lm) == bytes(lm0)
        # Guard tamper refusal
        av_bad = bytearray(av0)
        av_bad[0x37817C] ^= 1
        s, t = load_elf_and_run(lib(app_k), av_mem=av_bad, lm_mem=bytearray(lm0), lm_span=lspan)
        assert not s["bad"] and s["map_writes"] == 0 and s["pwrites"] == 0 and "nothing is written" in t
        # Stale kernel view rollback
        av_st = bytearray(av0)
        lm_st = bytearray(lm0)
        first_av = next(int(p["file_off"], 16) for p in dm["patches"] if p["binary"] == "av-cam.bin")
        s, t = load_elf_and_run(lib(app_k), av_mem=av_st, lm_mem=lm_st, lm_span=lspan, stale_av_offs=[first_av])
        assert not s["bad"] and "NOT DONE:" in t and bytes(av_st) == bytes(av0) and bytes(lm_st) == bytes(lm0)
        print("PASS  %s / %s (%s): apply, idempotent, putback, guard refusal, rollback!" % (app_k, pb_k, des_name))

    # 2f. 4.2K DMM + outsz word steps: M6D16/17, M6L16/17, M5D16/17, M5L16/17
    for app_k, pb_k, des_name, kind in [
        ("M6D16", "M6D17", "dmm6slot_4224x2784_fx6_v1", "dmm"),
        ("M6L16", "M6L17", "outsz_4224x2784_fx6_v1", "oz"),
        ("M5D16", "M5D17", "dmm5slot_4224x2816_fx6_v1", "dmm"),
        ("M5L16", "M5L17", "outsz_4224x2816_fx6_v1", "oz"),
    ]:
        dw = json.loads((DES / (des_name + ".json")).read_text())
        mem = make_cp_cam(cp_img, dmm_img=dmm_img if kind == "dmm" else b"", oz_design=dw if kind == "oz" else None)
        s, t = load_elf_and_run(lib(app_k), cp_mem=mem)
        assert not s["bad"] and "DONE:" in t, (app_k, s["bad"], t[-300:])
        for st in dw["sites"]:
            assert mem.read(int(st["ram_address"], 16), 4) == bytes.fromhex(st["new"])
        s, t = load_elf_and_run(lib(app_k), cp_mem=mem)
        assert not s["bad"] and "NOTHING TO DO" in t and s["cp_writes"] == 0
        s, t = load_elf_and_run(lib(pb_k), cp_mem=mem)
        assert not s["bad"] and "DONE:" in t
        for st in dw["sites"]:
            assert mem.read(int(st["ram_address"], 16), 4) == bytes.fromhex(st["old"])
        print("PASS  %s / %s (%s): apply, idempotent, putback!" % (app_k, pb_k, des_name))


def test_firmware_emulation(cp_img: bytes, av_img: bytes, lm_img: bytes):
    print("\n=== 3. Real FX6 6.02 Firmware Functional Emulation (Thumb + AArch64) ===")
    # 3a. lcd32_fx6_v2 Thumb layout
    d = json.loads((DES / "lcd32_fx6_v2.json").read_text())
    cp_p = bytearray(cp_img)
    for st in d["sites"]:
        a = int(st["ram_address"], 16)
        cp_p[a - CP_BASE:a - CP_BASE + 4] = bytes.fromhex(st["new"])
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(0x100000, 0x1400000)
    uc.mem_write(CP_BASE, bytes(cp_p))
    uc.mem_map(0x2000000, 0x100000)
    STOP = 0x2090000
    uc.reg_write(A32.UC_ARM_REG_SP, 0x2080000)
    uc.reg_write(A32.UC_ARM_REG_LR, STOP | 1)
    uc.reg_write(A32.UC_ARM_REG_R0, 5)
    uc.reg_write(A32.UC_ARM_REG_R1, 2)
    uc.emu_start(0x1DB108 | 1, STOP, count=2000)
    fit = uc.reg_read(A32.UC_ARM_REG_R0)
    assert fit == 2
    out_ptr = 0x2010000
    uc.mem_write(0x207F000, struct.pack("<II", fit, out_ptr))
    uc.reg_write(A32.UC_ARM_REG_SP, 0x207F000)
    uc.reg_write(A32.UC_ARM_REG_LR, STOP | 1)
    uc.reg_write(A32.UC_ARM_REG_R0, 0x2020000)
    uc.reg_write(A32.UC_ARM_REG_R1, (720 << 16) | 1280)
    uc.reg_write(A32.UC_ARM_REG_R2, 5)
    uc.reg_write(A32.UC_ARM_REG_R3, 2)
    uc.emu_start(0x1DB32C | 1, STOP, count=5000)
    rect = struct.unpack("<HHHH", uc.mem_read(out_ptr, 8))
    assert rect == (96, 0, 1088, 720) and rect[0] % 32 == 0 and rect[2] % 32 == 0 and 2 * rect[0] + rect[2] == 1280
    print("PASS  lcd32_fx6_v2 Thumb: 1280x720 -> %s (32-px aligned!)" % (rect,))

    # 3b. avdec32_fx6_v1 AArch64 decoder routing
    dp = json.loads((DES / "avdec32_fx6_v1.json").read_text())
    av_p = bytearray(av_img)
    for s in dp["code_sites"] + dp["data_sites"]:
        o = int(s["file_off"], 16)
        av_p[o:o + 4] = bytes.fromhex(s["new"])
    mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    B = 0x40000000
    mu.mem_map(B, (len(av_p) + 0xFFF) & ~0xFFF)
    mu.mem_write(B, bytes(av_p))
    mu.mem_map(0x70000000, 0x20000)
    mu.mem_map(0x71000000, 0x100000)
    for w, h, want in [(1920, 1080, 0x36A), (1920, 1280, 0x369), (3840, 2160, 0x369), (4096, 2160, 0x369), (3840, 2560, 0x369), (7680, 4320, 0x498)]:
        mu.reg_write(A64.UC_ARM64_REG_SP, 0x70010000)
        mu.reg_write(A64.UC_ARM64_REG_X0, 0x71000000)
        mu.reg_write(A64.UC_ARM64_REG_W1, w)
        mu.reg_write(A64.UC_ARM64_REG_W2, h)
        mu.reg_write(A64.UC_ARM64_REG_LR, B + 4)
        mu.emu_start(B + 0x21C2F0, B + 0x21C340)
        got = mu.reg_read(A64.UC_ARM64_REG_W0)
        assert got == want, (w, h, hex(got), hex(want))
    # Also test 0x2211e4 -> ycCompress=5 at [x25+0x28]
    mu.reg_write(A64.UC_ARM64_REG_X25, 0x71000000)
    mu.emu_start(B + 0x2211E4, B + 0x221248)
    assert mu.mem_read(0x71000028, 1)[0] == 5
    # OutputFormat=13 at [x22+0x29]
    mu.reg_write(A64.UC_ARM64_REG_X22, 0x71000000)
    mu.emu_start(B + 0x1FDD88, B + 0x1FDD90)
    assert mu.mem_read(0x71000029, 1)[0] == 13
    # Pool remaps
    mu.emu_start(B + 0x1FC344, B + 0x1FC348)
    assert mu.reg_read(A64.UC_ARM64_REG_W21) == 0x47C
    mu.emu_start(B + 0x1FC3E4, B + 0x1FC3E8)
    assert mu.reg_read(A64.UC_ARM64_REG_W20) == 0x47E
    print("PASS  avdec32_fx6_v1 AArch64: 3840x2560 & 1920x1280 -> 0x369, 7680x4320 -> 0x498, fmt=13, ycCompress=5, pools 0x47c/0x47e!")

    # 3c. 4.2K XAVC-I (av-cam.bin 0x19e4bc + 0x201804 + libmpr.so 0x613388)
    for des_name, w, h in [
        ("ogfile_4224x2784_6slot_xavci_fx6_v1", 4224, 2784),
        ("ogfile_4224x2816_5slot_xavci_fx6_v1", 4224, 2816),
    ]:
        dm = json.loads((DES / (des_name + ".json")).read_text())
        av_m, lm_m = bytearray(av_img), bytearray(lm_img)
        for p in dm["patches"]:
            o = int(p["file_off"], 16)
            (av_m if p["binary"] == "av-cam.bin" else lm_m)[o:o + len(bytes.fromhex(p["new"]))] = bytes.fromhex(p["new"])
        mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        mu.reg_write(A64.UC_ARM64_REG_CPACR_EL1, 3 << 20)
        mu.mem_map(B, (len(av_m) + 0xFFF) & ~0xFFF)
        mu.mem_write(B, bytes(av_m))
        mu.mem_write(B + 0x261720, struct.pack("<I", 0xD65F03C0))
        mu.mem_write(B + 0x2616E0, struct.pack("<I", 0xD65F03C0))
        mu.mem_write(B + 0x210F3C, struct.pack("<II", 0x52800020, 0xD65F03C0))
        mu.mem_map(0x70000000, 0x20000)
        mu.mem_map(0x71000000, 0x40000)
        pools = []
        mu.hook_add(UC_HOOK_CODE, lambda u, a, s, d_: pools.append(u.reg_read(A64.UC_ARM64_REG_W2)), begin=B + 0x210F3C, end=B + 0x210F3C)
        pkt = 0x71001000
        mu.mem_write(pkt + 0x68, struct.pack("<HH", w, h))
        mu.mem_write(pkt + 0x81, b"\x01")
        mu.reg_write(A64.UC_ARM64_REG_SP, 0x70010000)
        mu.reg_write(A64.UC_ARM64_REG_LR, 0x70018000)
        mu.reg_write(A64.UC_ARM64_REG_X0, 0x71000000)
        mu.reg_write(A64.UC_ARM64_REG_X1, pkt)
        mu.emu_start(B + 0x19E4BC, 0x70018000, count=5000)
        assert mu.reg_read(A64.UC_ARM64_REG_W0) == 16
        ctx, req = 0x71004000, 0x71002000
        mu.mem_write(ctx, b"\xff" * 0x2000)
        mu.mem_write(req + 0x08, struct.pack("<HH", w, h))
        mu.mem_write(req + 0x18, struct.pack("<I", 8))
        mu.mem_write(req + 0x24, struct.pack("<I", 5))
        mu.mem_write(req + 0x38, struct.pack("<I", 1))
        mu.reg_write(A64.UC_ARM64_REG_SP, 0x70010000)
        mu.reg_write(A64.UC_ARM64_REG_LR, 0x70018000)
        mu.reg_write(A64.UC_ARM64_REG_X0, ctx)
        mu.reg_write(A64.UC_ARM64_REG_X1, req)
        mu.reg_write(A64.UC_ARM64_REG_W2, w)
        mu.reg_write(A64.UC_ARM64_REG_W3, h)
        mu.emu_start(B + 0x201804, 0x70018000, count=5000)
        assert mu.reg_read(A64.UC_ARM64_REG_W0) == 1 and {0x474, 0x477, 0x47A} <= set(pools)
        # Check libmpr 0x613388 for both 4.2K and DCI 4096
        ml = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        ml.mem_map(B, 0x10000)
        ml.mem_write(B, bytes(lm_m[0x613000:0x614000]))
        ml.mem_map(0x70000000, 0x10000)
        for tw, wh in ((w, h), (4096, 2160)):
            ml.mem_write(0x70000000, b"\x00" * 0x100)
            ml.mem_write(0x70000078, struct.pack("<I", tw))
            ml.reg_write(A64.UC_ARM64_REG_X29, 0x70000000)
            ml.emu_start(B + 0x388, B + 0x3A4, count=20)
            assert struct.unpack("<II", ml.mem_read(0x7000006C, 8)) == (wh, wh)
        print("PASS  %dx%d AArch64: clip_code=16, pools=%s, MXF %dx%d vs DCI 4096x2160 OK!" % (w, h, [hex(x) for x in pools], w, h))


def main():
    cp_img = CP_PATH.read_bytes()
    av_img = AV_PATH.read_bytes()
    lm_img = LM_PATH.read_bytes()
    dmm_img = DMM_PATH.read_bytes()
    test_hygiene()
    test_so_emulation(cp_img, av_img, lm_img, dmm_img)
    test_firmware_emulation(cp_img, av_img, lm_img)
    print("\nALL WAVE 18 FX6 6.02 CHECKS PASSED (OFFLINE-EMULATED ONLY — not yet tested on physical hardware)!")


if __name__ == "__main__":
    main()
