#!/bin/bash
# Build Wave 18 FX6 6.02 100% RAM-only helper libraries (OFFLINE-EMULATED ONLY).
# Reuses helper/readcheck.c verbatim except AD_MULTIPAGE under LEVEL 29/30 for avdec32_fx6_v1.
set -euo pipefail
H="$(cd "$(dirname "$0")" && pwd)"
FW="${FX6_FW_DEV:-fx6_602/0700_part_image/dev}"
SEN="$FW/nflasha15_unpacked/lib/libsencore.so"
[ -f "$SEN" ] || SEN="$FW/nflasha15/lib/libsencore.so"
PY="${FX6_PYTHON:-python3}"

cd "$H/../helper"
CC=("$PY" -m ziglang cc -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror -fPIC -shared -nostdlib -ffreestanding
    -fno-stack-protector -fno-builtin -fno-asynchronous-unwind-tables -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -g0 -s -Wl,-z,max-page-size=4096)

# 1. lcd32_fx6_v2 (32-px aligned 96,0,1088,720 jitter fix)
"${CC[@]}" -DLEVEL=16 '-DWORDS_H="expected_words_lcd32_fx6_v2.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_S16v2.so"
"${CC[@]}" -DLEVEL=17 '-DWORDS_H="expected_words_lcd32_fx6_v2.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_S17v2.so"

# 2. avdec32_fx6_v1 (in-camera 3:2 playback, 9 code sites / 7 SHA-256 pages + 1 data site)
"${CC[@]}" -DLEVEL=29 -DAD_MULTIPAGE=1 '-DAD_H="expected_ad_avdec32_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_P29.so"
"${CC[@]}" -DLEVEL=30 -DAD_MULTIPAGE=1 '-DAD_H="expected_ad_avdec32_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_P30.so"

# 3. ogsq_fx6_v2 (0x8c0 23.98p + 0x820 25p/29.97p, fixed geo V-offset) + 29.97p av-cam.bin descriptors
"${CC[@]}" -DLEVEL=5 '-DSITES_H="expected_sites_ogsq_fx6_v2.h"' '-DDESIGN_LABEL="ogsq_fx6_v2"' -DIMAGER=0x14a5aecUL -DCTRL_DRVPARAM=0x664U \
  readcheck.c "$SEN" -o "$H/libJit_fx6_V5.so"
"${CC[@]}" -DLEVEL=6 '-DSITES_H="expected_sites_ogsq_fx6_v2.h"' '-DDESIGN_LABEL="ogsq_fx6_v2"' -DIMAGER=0x14a5aecUL -DCTRL_DRVPARAM=0x664U \
  readcheck.c "$SEN" -o "$H/libJit_fx6_V6.so"
"${CC[@]}" -DLEVEL=19 '-DMP_H="expected_mp_ogfile2560_2997p_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_V19.so"
"${CC[@]}" -DLEVEL=20 '-DMP_H="expected_mp_ogfile2560_2997p_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_V20.so"

# 4. sq60_og_fx6_v1 (S&Q 60->24p / 50->25p 1920x1280) + HD encoder/libmpr
"${CC[@]}" -DLEVEL=5 '-DSITES_H="expected_sites_sq60_og_fx6_v1.h"' '-DDESIGN_LABEL="sq60_og_fx6_v1"' -DIMAGER=0x14a5aecUL -DCTRL_DRVPARAM=0x664U \
  readcheck.c "$SEN" -o "$H/libJit_fx6_Q5.so"
"${CC[@]}" -DLEVEL=6 '-DSITES_H="expected_sites_sq60_og_fx6_v1.h"' '-DDESIGN_LABEL="sq60_og_fx6_v1"' -DIMAGER=0x14a5aecUL -DCTRL_DRVPARAM=0x664U \
  readcheck.c "$SEN" -o "$H/libJit_fx6_Q6.so"
"${CC[@]}" -DLEVEL=19 '-DMP_H="expected_mp_sq60_og_mp_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_Q19.so"
"${CC[@]}" -DLEVEL=20 '-DMP_H="expected_mp_sq60_og_mp_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_Q20.so"

# 5. Native 4.2K XAVC-I MXF (6-slot 4224x2784 & 5-slot 4224x2816)
"${CC[@]}" -DLEVEL=16 '-DWORDS_H="expected_words_dmm6slot_4224x2784_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M6D16.so"
"${CC[@]}" -DLEVEL=17 '-DWORDS_H="expected_words_dmm6slot_4224x2784_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M6D17.so"
"${CC[@]}" -DLEVEL=19 '-DMP_H="expected_mp_ogfile_4224x2784_6slot_xavci_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_M6L19.so"
"${CC[@]}" -DLEVEL=20 '-DMP_H="expected_mp_ogfile_4224x2784_6slot_xavci_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_M6L20.so"
"${CC[@]}" -DLEVEL=16 '-DWORDS_H="expected_words_outsz_4224x2784_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M6L16.so"
"${CC[@]}" -DLEVEL=17 '-DWORDS_H="expected_words_outsz_4224x2784_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M6L17.so"

"${CC[@]}" -DLEVEL=16 '-DWORDS_H="expected_words_dmm5slot_4224x2816_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M5D16.so"
"${CC[@]}" -DLEVEL=17 '-DWORDS_H="expected_words_dmm5slot_4224x2816_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M5D17.so"
"${CC[@]}" -DLEVEL=19 '-DMP_H="expected_mp_ogfile_4224x2816_5slot_xavci_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_M5L19.so"
"${CC[@]}" -DLEVEL=20 '-DMP_H="expected_mp_ogfile_4224x2816_5slot_xavci_fx6_v1.h"' -DAVCAM_PHYS=0x401000000UL readcheck.c -o "$H/libJit_fx6_M5L20.so"
"${CC[@]}" -DLEVEL=16 '-DWORDS_H="expected_words_outsz_4224x2816_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M5L16.so"
"${CC[@]}" -DLEVEL=17 '-DWORDS_H="expected_words_outsz_4224x2816_fx6_v1.h"' readcheck.c "$SEN" -o "$H/libJit_fx6_M5L17.so"

cd "$H"
for N in S16v2 S17v2 P29 P30 V5 V6 V19 V20 Q5 Q6 Q19 Q20 M6D16 M6D17 M6L19 M6L20 M6L16 M6L17 M5D16 M5D17 M5L19 M5L20 M5L16 M5L17; do
  SZ=$(stat -f %z "libJit_fx6_${N}.so")
  SHA=$(shasum -a 256 "libJit_fx6_${N}.so" | cut -d' ' -f1)
  printf "%s %6d %s\n" "$SHA" "$SZ" "$N"
done
