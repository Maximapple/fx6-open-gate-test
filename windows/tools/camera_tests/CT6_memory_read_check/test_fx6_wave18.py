"""Pytest suite verifying Wave 18 FX6 6.02 RAM-only port integrity & safety boundaries.

OFFLINE-EMULATED ONLY — not yet tested on physical hardware.
"""
import hashlib
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
HELPER = HERE / "helper_fx6"
DES = REPO / "windows/tools/modding/designs"
sys.path.insert(0, str(HERE))
import fx6_run  # noqa: E402

WAVE18_STEPS = [
    "S16v2", "S17v2", "P29", "P30",
    "V5", "V6", "V19", "V20",
    "Q5", "Q6", "Q19", "Q20",
    "M6D16", "M6D17", "M6L19", "M6L20", "M6L16", "M6L17",
    "M5D16", "M5D17", "M5L19", "M5L20", "M5L16", "M5L17",
]
MP_STEPS = {"P29", "P30", "V19", "V20", "Q19", "Q20", "M6L19", "M6L20", "M5L19", "M5L20"}
LEAK_PAT = re.compile(r"(/Users/|/home/|paradev|github_pat_|ghp_|sk-|AKIA|BEGIN .*PRIVATE KEY|serial)", re.I)


def _dt_needed(blob: bytes):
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


def test_wave18_so_pins_sizes_dt_needed_and_zero_leaks():
    for step in WAVE18_STEPS:
        name, sha, desc = fx6_run.WRITE_STEPS[step]
        assert "OFFLINE-EMULATED ONLY" in desc
        p = HELPER / name
        assert p.is_file(), f"missing {p}"
        blob = p.read_bytes()
        assert hashlib.sha256(blob).hexdigest() == sha, step
        assert len(blob) <= 65520, (step, len(blob))
        assert _dt_needed(blob) == ([] if step in MP_STEPS else ["libsencore.so"]), step
        out = subprocess.run(["strings", str(p)], capture_output=True, text=True, check=True).stdout
        hits = [ln for ln in out.splitlines() if LEAK_PAT.search(ln)]
        assert not hits, (step, hits[:5])


def test_wave18_no_unsafe_artifacts_ported():
    assert not list(REPO.rglob("*internal-raw*"))
    assert not list(REPO.rglob("*doom*"))
    assert not list(DES.glob("sq36_*"))
    assert not list(DES.glob("col11_*"))


def test_wave18_design_metadata_and_fixes():
    lcd = json.loads((DES / "lcd32_fx6_v2.json").read_text())
    assert lcd["emulated_rect_1280x720"] == [96, 0, 1088, 720]
    assert lcd["alignment"]["x_mod_32"] == 0 and lcd["alignment"]["w_mod_32"] == 0
    assert len(lcd["sites"]) == 8 and len(lcd["guards"]) == 30

    avd = json.loads((DES / "avdec32_fx6_v1.json").read_text())
    assert len(avd["code_sites"]) == 9 and len(avd["code_pages"]) == 7
    assert len(avd["data_sites"]) == 1 and len(avd["guards"]) == 3

    v2 = json.loads((DES / "ogsq_fx6_v2.json").read_text())
    addrs = {int(p["addr"], 16) for p in v2["patches"]}
    assert 0xDA655A in addrs and 0xDA6572 in addrs, "fixed geo V-offset sites must be present"
