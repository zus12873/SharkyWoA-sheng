#!/usr/bin/env python3
"""
gen_dual_gpt.py - Generate Qualcomm ABL-compatible Adaptive Dual-Boot gpt_both0.bin
for Xiaomi Pad 6S Pro 12.4 (sheng, SM8550, UFS 4.0 4096-byte logical sectors).

Features:
  - Adaptive proportional storage sizing across 256 GB / 512 GB / 1 TB+ UFS SKUs:
      --ratio 50:50 (or 40:60, 30:70, custom H:W)
      --ratio-basis total  (default: Android system+userdata vs ESP+stage+win11)
                    usable (splits only allocatable user space after fixed partitions)
      --win-gb <N>         (legacy explicit Windows size in GiB)
  - Re-partition recovery via --extra-sizes (sums existing winesp+winstage+win11
    with userdata when re-running on an already dual-booted tablet).
  - Cross-ROM anti-brick protection:
      --verify-sizes super=...,rescue=...,metadata=...,devinfo=...,misc=...
      --base-gpt <live_or_rom_gpt_both0.bin> (preserves Disk GUID and partitions 1..28
                                              verbatim from customer's exact ROM!)
  - Stage partition layout:
      --stage-layout tail    (default: part29 userdata, part30 winesp, part31 win11,
                              part32 winstage -> enables zero-copy post-install reclaim!)
      --stage-layout classic (legacy:  part29 userdata, part30 winesp, part31 winstage,
                              part32 win11)
"""
from __future__ import annotations

import argparse
import json
import struct
import uuid
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path

LBS = 4096
ALIGN_SECTORS = 256  # 1 MiB = 256 x 4 KiB sectors
GIB = 1024 ** 3
MIB = 1024 ** 2

MIN_ANDROID_GIB_RATIO = 32
MIN_WIN_GIB_RATIO = 64
MIN_ANDROID_GIB_LEGACY = 16
MIN_WIN_GIB_LEGACY = 32
MIN_ESP_MIB = 300
DEFAULT_ESP_MIB = 512
DEFAULT_STAGE_GIB = 9

# Official sheng LUN 0 (sda) Disk GUID & partitions 1..28 from OS3.0.303.0 gpt_both0.bin
# Tuple: (name, type_guid_le_hex, unique_guid_le_hex, first_lba, last_lba, attrs)
OFFICIAL_DISK_GUID = "203a5f99a46dd84974f081102ac5646e"

OFFICIAL_PARTS_1_28 = [
    ("switch",          "f7fe4a6a3f0d3a458a486373f67ffff0", "ad679f6c46e9f9a4e88905045768c1c7",      6,       7, 0x0000000000000000),
    ("ssd",             "42e7862c5e74dd4fbfd8b6a7ac638772", "829adb03a099f5cd0012bda0a1b20e74",      8,      15, 0x0000000000000000),
    ("dbg",             "3bb6007b10db444ab54414d344f55dac", "eb5240a995528e0f7f086f86ee787b26",     16,      23, 0x0000000000000000),
    ("bk01",            "9010cc60f11f29439fba7aa104f27f2b", "40cec445cff9385ea1891b4f2c7a2a1c",     24,      31, 0x0000000000000000),
    ("bk02",            "3096c6a2b18b8c4a9d9f38ab1d15c06c", "4aa2e3393d7506914f8bce0aba0505d4",     32,      63, 0x0000000000000000),
    ("bk03",            "deb8e553a6c66747875f6b72ecbed0b0", "cc0ffce7aec70fb24414951aa5544208",     64,     127, 0x0000000000000000),
    ("bk04",            "41bfae30dbc0614fb467c454efbe20c4", "0f45c772e027ae7eb8d0e9a4e5d1751f",    128,     255, 0x0000000000000000),
    ("keystore",        "29407dde5b0fc841ae7ef6c023a02b33", "85b47a47fea4836938ca34d1081a816d",    256,     383, 0x0000000000000000),
    ("frp",             "4d2db791e071bf4c9b8e236381cff17a", "581c952f9f3e5a62de250432253e6c06",    384,     511, 0x0000000000000000),
    ("countrycode",     "4ea974aed5a7734a87c72a624e5c2733", "63a12d2ad160afc1130fd14e05ca441b",    512,    1023, 0x0000000000000000),
    ("misc",            "1fc9ac827c35684a9c8f689e1b1a23a1", "ec9a04cd7167bca82be0062e03fb2e04",   1024,    2047, 0x0000000000000000),
    ("bk05",            "7d568a142fd9054eb2d0d425171c07db", "4d0776a39a1ce41ef1a37a0709268a4b",   2048,    4095, 0x0000000000000000),
    ("logfs",           "eb3003bc10345149a61703898dbe3372", "8e3138c7bf95ac78305e1d32c4875e96",   4096,    6143, 0x0000000000000000),
    ("ffu",             "252b7e7c2cd52948ba6e76408df1b3cf", "b1d251cc877789ec987f471307068b53",   6144,    8191, 0x0000000000000000),
    ("devinfo",         "f4dcad655c0c9a4dac2dd90b5cbfcd03", "444c4b9275278024331d20b0e378f380",   8192,   12287, 0x1000000000000000),
    ("metadata",        "c9988a9810292341aaec1cf6b1bc28f9", "08b3c1dce2dade03bab8ed0ba6907b4d",  12288,   28671, 0x0000000000000000),
    ("mtdblk",          "5e015d7655f0214fa74174914a7a924d", "c4752068ffb6e75bd590d453fb127e17",  28672,   36863, 0x0000000000000000),
    ("blackbox",        "37948e04113cd54ea9c12c3f42e1383a", "a8a1524d83cb2f9dff7156a1fa675af9",  36864,   76287, 0x0000000000000000),
    ("oops",            "1f7549c5510a3443a85e7d3f4fdb3127", "e06264aa1dc86dd2638b65877df15d29",  76288,   80383, 0x0000000000000000),
    ("rawdump",         "23b3c966fcf7b648bf966f32e335a428", "b06b202fc295b2efdd03d0761b6bfd6b",  80384,  157183, 0x0000000000000000),
    ("bk010",           "2fcae51842a68b4882d396e444258252", "2ffb403789b93f4e68c85cc2b8e71759", 157184,  163839, 0x1000000000000000),
    ("vbmeta_system_a", "9d8544136a3a144ca3169e696b3a5400", "3e8087d15d1012583d589672478fd0ec", 163840,  163871, 0x1000000000000000),
    ("vbmeta_system_b", "53b83afe665b4a4dbf858d90af1c2c4a", "a01638b02e00c1f2acb3d8877a8272b8", 163872,  163903, 0x1000000000000000),
    ("mem",             "ed8418427bc8424e8a93dba45eff4f5c", "e61330e1b675ab46334f6f405e6fea92", 163904,  164927, 0x1000000000000000),
    ("opconfig",        "ceb49066e9701748b9f125d64d888357", "0c3563c25c0bc777404d2ee25040b1cd", 164928,  170047, 0x0000000000000000),
    ("mbnconfig",       "fca86ad9973be6d9144795a39ca79ec3", "f3d0ab1d72cf90d06746ad1c8e2cd6f7", 170048,  178239, 0x0000000000000000),
    ("rescue",          "94c6945571c85f4b90b1690a6f68e0f7", "e022a33589fc234053e4e6052bc304ef", 178240,  211007, 0x0000000000000000),
    ("super",           "e12da189415eb34c8b4cb1441eb5da38", "be5a5a11876ac7110aec4cd11ecd4209", 211008, 3094591, 0x0000000000000000),
]

USERDATA_FIRST_LBA  = 3094592
USERDATA_TYPE_HEX   = "e6e7811b0df59b41a7392aeef8da3335"  # Official OS3.0.303.0 userdata Type GUID (LE)
USERDATA_UNIQUE_HEX = "b0bce2c953570955c8b0f265db7e5fff"  # Official OS3.0.303.0 userdata Unique GUID (LE)
ESP_TYPE_HEX        = "28732ac11ff8d211ba4b00a0c93ec93b"  # C12A7328-F81F-11D2-BA4B-00A0C93EC93B
BASIC_TYPE_HEX      = "a2a0d0ebe5b9334487c068b6b72699c7"  # EBD0A0A2-B9E5-4433-87C0-68B6B72699C7


@dataclass
class BaseGptTemplate:
    disk_guid_hex: str
    first_usable_lba: int
    parts_1_28: list[tuple[str, str, str, int, int, int]]
    userdata_first_lba: int
    userdata_type_hex: str
    userdata_unique_hex: str
    userdata_attrs: int
    source: str


@dataclass
class PartitionPlan:
    nominal_sku: str
    disk_usable_bytes: int
    android_fixed_bytes: int
    total_tail_bytes: int
    ratio_hyper_pct: float
    ratio_win_pct: float
    ratio_basis: str
    stage_layout: str
    esp_part: int
    win_part: int
    stage_part: int
    userdata_first: int
    userdata_last: int
    userdata_bytes: int
    esp_first: int
    esp_last: int
    esp_bytes: int
    win_first: int
    win_last: int
    win_bytes: int
    stage_first: int
    stage_last: int
    stage_bytes: int
    win_after_reclaim_bytes: int
    hyper_total_share_pct: float
    win_total_share_pct: float
    last_usable_lba: int
    total_lba: int
    base_gpt_source: str


def default_base_template() -> BaseGptTemplate:
    return BaseGptTemplate(
        disk_guid_hex=OFFICIAL_DISK_GUID,
        first_usable_lba=6,
        parts_1_28=list(OFFICIAL_PARTS_1_28),
        userdata_first_lba=USERDATA_FIRST_LBA,
        userdata_type_hex=USERDATA_TYPE_HEX,
        userdata_unique_hex=USERDATA_UNIQUE_HEX,
        userdata_attrs=0,
        source="builtin-OS3.0.303.0",
    )


def load_base_gpt(path: Path) -> BaseGptTemplate:
    """Parse a 4K-sector gpt_both0.bin (or raw LUN0 dump >= 6 sectors) verbatim."""
    raw = path.read_bytes()
    if len(raw) < 6 * LBS:
        raise ValueError(f"Base GPT too short ({len(raw)} bytes < {6 * LBS}): {path}")
    pri_hdr = raw[LBS:2 * LBS]
    if pri_hdr[:8] != b"EFI PART":
        raise ValueError(f"Base GPT missing 'EFI PART' signature at LBA 1: {path}")
    hsz = struct.unpack_from("<I", pri_hdr, 12)[0]
    hcrc = struct.unpack_from("<I", pri_hdr, 16)[0]
    check_hdr = bytearray(pri_hdr[:hsz])
    struct.pack_into("<I", check_hdr, 16, 0)
    if (zlib.crc32(check_hdr) & 0xFFFFFFFF) != hcrc:
        raise ValueError(f"Base GPT Primary Header CRC32 mismatch: {path}")
    first_usable, _last_usable = struct.unpack_from("<QQ", pri_hdr, 40)
    disk_guid_hex = pri_hdr[56:72].hex()
    ent_lba, num_ent, ent_sz, ent_crc = struct.unpack_from("<QIII", pri_hdr, 72)
    if ent_lba != 2 or ent_sz != 128 or num_ent < 29 or num_ent > 128:
        raise ValueError(f"Unsupported base GPT geometry (ent_lba={ent_lba}, npe={num_ent}, esz={ent_sz})")
    ent_bytes = raw[2 * LBS:2 * LBS + num_ent * ent_sz]
    if (zlib.crc32(ent_bytes) & 0xFFFFFFFF) != ent_crc:
        raise ValueError(f"Base GPT Partition Entry Array CRC32 mismatch: {path}")

    parsed: list[tuple[str, str, str, int, int, int]] = []
    for idx in range(num_ent):
        o = idx * ent_sz
        t_hex = ent_bytes[o:o + 16].hex()
        if t_hex == "00" * 16:
            continue
        u_hex = ent_bytes[o + 16:o + 32].hex()
        flba, llba, attrs = struct.unpack_from("<QQQ", ent_bytes, o + 32)
        name = ent_bytes[o + 56:o + 128].decode("utf-16le", errors="ignore").rstrip("\x00")
        parsed.append((name, t_hex, u_hex, flba, llba, attrs))

    if len(parsed) < 29 or parsed[28][0] != "userdata":
        got = parsed[28][0] if len(parsed) >= 29 else "<missing>"
        raise ValueError(f"Base GPT partition 29 must be 'userdata' (got '{got}')")
    udata = parsed[28]
    return BaseGptTemplate(
        disk_guid_hex=disk_guid_hex,
        first_usable_lba=first_usable,
        parts_1_28=parsed[:28],
        userdata_first_lba=udata[3],
        userdata_type_hex=udata[1],
        userdata_unique_hex=udata[2],
        userdata_attrs=udata[5],
        source=f"file:{path.name}",
    )


def verify_protected_sizes(template: BaseGptTemplate, verify_spec: str) -> None:
    """Abort if any live device protected partition (1..28) disagrees with the GPT template."""
    if not verify_spec.strip():
        return
    by_name = {p[0]: (p[4] - p[3] + 1) * LBS for p in template.parts_1_28}
    mismatches: list[str] = []
    for pair in verify_spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "=" not in pair:
            raise ValueError(f"Invalid --verify-sizes entry '{pair}' (expected name=bytes)")
        name, raw_val = pair.split("=", 1)
        name = name.strip()
        live_bytes = int(raw_val.strip(), 0)
        if name not in by_name:
            raise ValueError(f"Partition '{name}' not found in base GPT parts 1..28")
        exp_bytes = by_name[name]
        if live_bytes != exp_bytes:
            mismatches.append(
                f"  - {name}: live=0x{live_bytes:x} ({live_bytes // MIB} MiB) != "
                f"template=0x{exp_bytes:x} ({exp_bytes // MIB} MiB)"
            )
    if mismatches:
        raise ValueError(
            "ABORT: Live device protected partition size(s) do NOT match GPT template!\n"
            + "\n".join(mismatches)
            + "\nProvide the exact device/ROM gpt_both0.bin via --base-gpt before flashing."
        )


def parse_ratio(ratio_str: str) -> tuple[float, float]:
    """Parse '50:50', '40:60', '35/65', or '60%' (Windows share) into (hyper_pct, win_pct)."""
    s = ratio_str.strip()
    if ":" in s or "/" in s:
        sep = ":" if ":" in s else "/"
        a_s, b_s = s.split(sep, 1)
        h, w = float(a_s.strip()), float(b_s.strip())
        if h <= 0 or w <= 0:
            raise ValueError(f"Ratio parts must be positive: '{ratio_str}'")
        tot = h + w
        return (h * 100.0 / tot, w * 100.0 / tot)
    if s.endswith("%"):
        w = float(s[:-1].strip())
        if not (5.0 <= w <= 95.0):
            raise ValueError(f"Windows percentage must be 5%..95%: '{ratio_str}'")
        return (100.0 - w, w)
    raise ValueError(f"Invalid --ratio '{ratio_str}' (expected e.g. '50:50', '40:60', or '60%')")


def nominal_sku_label(disk_usable_bytes: int) -> str:
    gib = disk_usable_bytes / GIB
    if gib >= 1500:
        return "2 TB"
    if gib >= 750:
        return "1 TB"
    if gib >= 360:
        return "512 GB"
    if gib >= 180:
        return "256 GB"
    return f"{int(round(gib))} GiB"


def compute_partition_plan(
    template: BaseGptTemplate,
    total_tail_bytes: int,
    *,
    ratio: str | None = None,
    ratio_basis: str = "total",
    win_gb: int | None = None,
    esp_mib: int = DEFAULT_ESP_MIB,
    stage_gib: int = DEFAULT_STAGE_GIB,
    stage_layout: str = "tail",
) -> PartitionPlan:
    if total_tail_bytes % LBS != 0 or total_tail_bytes <= 0:
        raise ValueError(f"total_tail_bytes must be a positive multiple of {LBS} (got {total_tail_bytes})")
    if esp_mib < MIN_ESP_MIB:
        raise ValueError(f"--esp-mib must be >= {MIN_ESP_MIB} for 4K-sector Windows FAT32 (got {esp_mib})")
    if stage_gib < 2:
        raise ValueError(f"--stage-gib must be >= 2 (got {stage_gib})")
    if ratio_basis not in ("total", "usable"):
        raise ValueError(f"Invalid --ratio-basis '{ratio_basis}'")
    if stage_layout not in ("tail", "classic"):
        raise ValueError(f"Invalid --stage-layout '{stage_layout}'")

    u_total_sec = total_tail_bytes // LBS
    last_usable = template.userdata_first_lba + u_total_sec - 1
    total_lba = last_usable + 6
    disk_usable_sec = last_usable - template.first_usable_lba + 1
    android_fixed_sec = template.userdata_first_lba - template.first_usable_lba

    esp_sec = ((esp_mib * MIB) // LBS + ALIGN_SECTORS - 1) // ALIGN_SECTORS * ALIGN_SECTORS
    stage_sec = ((stage_gib * GIB) // LBS + ALIGN_SECTORS - 1) // ALIGN_SECTORS * ALIGN_SECTORS

    if win_gb is not None:
        if ratio is not None:
            raise ValueError("Specify either --ratio or --win-gb, not both")
        min_and_sec = (MIN_ANDROID_GIB_LEGACY * GIB) // LBS
        min_win_sec = (MIN_WIN_GIB_LEGACY * GIB) // LBS
        target_win_sec = (win_gb * GIB) // LBS
        if target_win_sec < min_win_sec:
            raise ValueError(f"--win-gb must be >= {MIN_WIN_GIB_LEGACY} GiB (got {win_gb})")
        ratio_h_pct, ratio_w_pct = 0.0, 0.0
    else:
        eff_ratio = ratio or "50:50"
        ratio_h_pct, ratio_w_pct = parse_ratio(eff_ratio)
        frac_win = ratio_w_pct / 100.0
        min_and_sec = (MIN_ANDROID_GIB_RATIO * GIB) // LBS
        min_win_sec = (MIN_WIN_GIB_RATIO * GIB) // LBS
        if ratio_basis == "total":
            target_win_total = int(round(disk_usable_sec * frac_win))
            target_win_sec = target_win_total - esp_sec - stage_sec
        else:
            avail_sec = u_total_sec - esp_sec - stage_sec
            target_win_sec = int(round(avail_sec * frac_win))

    need_sec = esp_sec + stage_sec + target_win_sec
    if target_win_sec < min_win_sec:
        raise ValueError(
            f"Computed Windows partition ({target_win_sec * LBS / GIB:.1f} GiB) is below "
            f"safe minimum {min_win_sec * LBS // GIB} GiB for this disk ({disk_usable_sec * LBS / GIB:.1f} GiB)."
        )
    if u_total_sec < need_sec + min_and_sec:
        max_win_gib = (u_total_sec - esp_sec - stage_sec - min_and_sec) * LBS // GIB
        raise ValueError(
            f"Disk tail ({u_total_sec * LBS / GIB:.1f} GiB) cannot fit {target_win_sec * LBS / GIB:.1f} GiB Windows "
            f"+ {stage_gib} GiB stage + {esp_mib} MiB ESP while preserving >= {min_and_sec * LBS // GIB} GiB HyperOS "
            f"(max Windows size: ~{max_win_gib} GiB)."
        )

    # Align partition 29 end so partition 30 (winesp) begins on a 1 MiB (256-sector) boundary
    new_u_last = ((last_usable - need_sec) // ALIGN_SECTORS) * ALIGN_SECTORS - 1
    actual_u_sec = new_u_last - template.userdata_first_lba + 1
    if actual_u_sec < min_and_sec:
        new_u_last += ALIGN_SECTORS
        actual_u_sec = new_u_last - template.userdata_first_lba + 1

    esp_first = new_u_last + 1
    esp_last = esp_first + esp_sec - 1

    if stage_layout == "tail":
        # part 30: winesp | part 31: win11 | part 32: winstage (tail, zero-copy reclaimable!)
        esp_part, win_part, stage_part = 30, 31, 32
        stage_last = last_usable
        stage_first = ((last_usable - stage_sec + 1) // ALIGN_SECTORS) * ALIGN_SECTORS
        win_first = esp_last + 1
        win_last = stage_first - 1
    else:
        # part 30: winesp | part 31: winstage | part 32: win11 (legacy classic order)
        esp_part, stage_part, win_part = 30, 31, 32
        stage_first = esp_last + 1
        stage_last = stage_first + stage_sec - 1
        win_first = stage_last + 1
        win_last = last_usable

    win_sec_actual = win_last - win_first + 1
    stage_sec_actual = stage_last - stage_first + 1
    if win_sec_actual < min_win_sec:
        raise ValueError(
            f"Aligned Windows partition ({win_sec_actual * LBS / GIB:.1f} GiB) fell below minimum "
            f"{min_win_sec * LBS // GIB} GiB."
        )

    hyper_total_sec = android_fixed_sec + actual_u_sec
    win_total_sec = esp_sec + win_sec_actual + stage_sec_actual
    assert hyper_total_sec + win_total_sec == disk_usable_sec

    if win_gb is not None:
        ratio_h_pct = hyper_total_sec * 100.0 / disk_usable_sec
        ratio_w_pct = win_total_sec * 100.0 / disk_usable_sec

    return PartitionPlan(
        nominal_sku=nominal_sku_label(disk_usable_sec * LBS),
        disk_usable_bytes=disk_usable_sec * LBS,
        android_fixed_bytes=android_fixed_sec * LBS,
        total_tail_bytes=total_tail_bytes,
        ratio_hyper_pct=round(ratio_h_pct, 2),
        ratio_win_pct=round(ratio_w_pct, 2),
        ratio_basis=ratio_basis,
        stage_layout=stage_layout,
        esp_part=esp_part,
        win_part=win_part,
        stage_part=stage_part,
        userdata_first=template.userdata_first_lba,
        userdata_last=new_u_last,
        userdata_bytes=actual_u_sec * LBS,
        esp_first=esp_first,
        esp_last=esp_last,
        esp_bytes=esp_sec * LBS,
        win_first=win_first,
        win_last=win_last,
        win_bytes=win_sec_actual * LBS,
        stage_first=stage_first,
        stage_last=stage_last,
        stage_bytes=stage_sec_actual * LBS,
        win_after_reclaim_bytes=(win_sec_actual + stage_sec_actual) * LBS if stage_layout == "tail" else win_sec_actual * LBS,
        hyper_total_share_pct=round(hyper_total_sec * 100.0 / disk_usable_sec, 2),
        win_total_share_pct=round(win_total_sec * 100.0 / disk_usable_sec, 2),
        last_usable_lba=last_usable,
        total_lba=total_lba,
        base_gpt_source=template.source,
    )


def write_gpt_both0(template: BaseGptTemplate, plan: PartitionPlan, out_path: Path) -> bytes:
    winesp_entry = ("winesp", ESP_TYPE_HEX, uuid.uuid5(uuid.NAMESPACE_DNS, "sheng.lun0.winesp").bytes_le.hex(), plan.esp_first, plan.esp_last, 0)
    winstage_entry = ("winstage", BASIC_TYPE_HEX, uuid.uuid5(uuid.NAMESPACE_DNS, "sheng.lun0.winstage").bytes_le.hex(), plan.stage_first, plan.stage_last, 0)
    win11_entry = ("win11", BASIC_TYPE_HEX, uuid.uuid5(uuid.NAMESPACE_DNS, "sheng.lun0.win11").bytes_le.hex(), plan.win_first, plan.win_last, 0)
    userdata_entry = ("userdata", template.userdata_type_hex, template.userdata_unique_hex, plan.userdata_first, plan.userdata_last, template.userdata_attrs)

    if plan.stage_layout == "tail":
        tail_parts = [userdata_entry, winesp_entry, win11_entry, winstage_entry]
    else:
        tail_parts = [userdata_entry, winesp_entry, winstage_entry, win11_entry]

    all_parts = list(template.parts_1_28) + tail_parts
    assert len(all_parts) == 32

    # Protective MBR (LBA 0)
    mbr = bytearray(LBS)
    mbr[446:462] = struct.pack(
        "<B3sB3sII", 0x00, b"\x00\x02\x00", 0xEE, b"\xFF\xFF\xFF", 1, min(plan.total_lba - 1, 0xFFFFFFFF)
    )
    mbr[510:512] = b"\x55\xAA"

    # Match official sheng gpt_both0.bin: npe=32 (4096 bytes = 1 sector of entries,
    # padded with 3 zero sectors to 4 sectors = 16384 bytes -> total 11 sectors = 45056 bytes).
    num_ent = 32
    ent_sz = 128
    entries = bytearray(num_ent * ent_sz)
    for idx, (name, t_hex, u_hex, flba, llba, attrs) in enumerate(all_parts):
        o = idx * ent_sz
        entries[o:o + 16] = bytes.fromhex(t_hex)
        entries[o + 16:o + 32] = bytes.fromhex(u_hex)
        struct.pack_into("<QQQ", entries, o + 32, flba, llba, attrs)
        nb = name.encode("utf-16le")
        entries[o + 56:o + 56 + len(nb)] = nb

    ent_crc = zlib.crc32(entries) & 0xFFFFFFFF
    entries_4sec = bytes(entries) + b"\x00" * (3 * LBS)
    disk_guid = bytes.fromhex(template.disk_guid_hex)

    def make_hdr(my_lba: int, alt_lba: int, ent_lba: int) -> bytes:
        h = bytearray(LBS)
        struct.pack_into(
            "<8sIIIIQQQQ16sQIII",
            h, 0,
            b"EFI PART", 0x00010000, 92, 0, 0,
            my_lba, alt_lba, template.first_usable_lba, plan.last_usable_lba,
            disk_guid, ent_lba, num_ent, ent_sz, ent_crc,
        )
        struct.pack_into("<I", h, 16, zlib.crc32(h[0:92]) & 0xFFFFFFFF)
        return bytes(h)

    pri_hdr = make_hdr(1, plan.total_lba - 1, 2)
    bak_hdr = make_hdr(plan.total_lba - 1, 1, plan.total_lba - 5)

    blob = bytes(mbr) + pri_hdr + entries_4sec + entries_4sec + bak_hdr
    assert len(blob) == 11 * LBS == 45056
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)
    return blob


def build_gpt_both0(
    userdata_bytes: int,
    win_gb: int | None = None,
    out_path: Path | None = None,
    *,
    ratio: str | None = None,
    ratio_basis: str = "total",
    esp_mib: int = DEFAULT_ESP_MIB,
    stage_gib: int = DEFAULT_STAGE_GIB,
    stage_layout: str = "tail",
    base_gpt: Path | None = None,
    verify_sizes: str = "",
) -> PartitionPlan:
    template = load_base_gpt(base_gpt) if base_gpt else default_base_template()
    verify_protected_sizes(template, verify_sizes)
    plan = compute_partition_plan(
        template,
        userdata_bytes,
        ratio=ratio,
        ratio_basis=ratio_basis,
        win_gb=win_gb,
        esp_mib=esp_mib,
        stage_gib=stage_gib,
        stage_layout=stage_layout,
    )
    if out_path is not None:
        write_gpt_both0(template, plan, out_path)
    return plan


def print_plan(plan: PartitionPlan, out_path: Path | None = None) -> None:
    hdr = f"[OK] Generated {out_path} (45,056 bytes, 4K LBA, base={plan.base_gpt_source})" if out_path else "[PLAN] Adaptive Dual-Boot Partition Layout"
    print(hdr)
    print(f"  Detected LUN0   : {plan.disk_usable_bytes / GIB:.2f} GiB (SKU: {plan.nominal_sku})")
    print(f"  Split Mode      : {plan.ratio_basis} | HyperOS {plan.hyper_total_share_pct:.1f}% : Windows {plan.win_total_share_pct:.1f}% | stage={plan.stage_layout}")
    print(f"  part29 userdata : {plan.userdata_first}..{plan.userdata_last} ({plan.userdata_bytes / GIB:.2f} GiB) [HyperOS total w/ sys: {(plan.android_fixed_bytes + plan.userdata_bytes) / GIB:.2f} GiB]")
    print(f"  part{plan.esp_part} winesp   : {plan.esp_first}..{plan.esp_last} ({plan.esp_bytes // MIB} MiB)")
    if plan.stage_layout == "tail":
        print(f"  part{plan.win_part} win11    : {plan.win_first}..{plan.win_last} ({plan.win_bytes / GIB:.2f} GiB; after stage reclaim: {plan.win_after_reclaim_bytes / GIB:.2f} GiB)")
        print(f"  part{plan.stage_part} winstage : {plan.stage_first}..{plan.stage_last} ({plan.stage_bytes / GIB:.2f} GiB, tail reclaimable)")
    else:
        print(f"  part{plan.stage_part} winstage : {plan.stage_first}..{plan.stage_last} ({plan.stage_bytes / GIB:.2f} GiB)")
        print(f"  part{plan.win_part} win11    : {plan.win_first}..{plan.win_last} ({plan.win_bytes / GIB:.2f} GiB)")


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate Adaptive Dual-Boot gpt_both0.bin for fastboot flash partition:0")
    ap.add_argument("--userdata-size", required=True, help="Hex or int bytes of current userdata partition (from fastboot getvar partition-size:userdata)")
    ap.add_argument("--extra-sizes", default="", help="Optional comma-separated hex/int sizes of existing winesp,winstage,win11 to recover full tail on re-partition")
    ap.add_argument("--ratio", default=None, help="HyperOS:Windows storage ratio (e.g. '50:50', '40:60', '30:70', or '60%%'). Default '50:50' unless --win-gb is set.")
    ap.add_argument("--ratio-basis", choices=["total", "usable"], default="total", help="total=include fixed Android system & ESP/stage in ratio; usable=split allocatable remainder only")
    ap.add_argument("--win-gb", type=int, default=None, help="Legacy fixed Windows partition size in GiB (mutually exclusive with --ratio)")
    ap.add_argument("--esp-mib", type=int, default=DEFAULT_ESP_MIB, help=f"WINESP FAT32 size in MiB (min {MIN_ESP_MIB}, default {DEFAULT_ESP_MIB})")
    ap.add_argument("--stage-gib", type=int, default=DEFAULT_STAGE_GIB, help=f"WINSTAGE size in GiB (default {DEFAULT_STAGE_GIB})")
    ap.add_argument("--stage-layout", choices=["tail", "classic"], default="tail", help="tail=win11(31)+winstage(32) for zero-copy reclaim; classic=winstage(31)+win11(32)")
    ap.add_argument("--base-gpt", type=Path, default=None, help="Optional live/ROM gpt_both0.bin to preserve exact Disk GUID and partitions 1..28 verbatim")
    ap.add_argument("--verify-sizes", default="", help="Comma-separated name=bytes checks from fastboot getvar (e.g. super=0x2c0000000,rescue=0x8000000)")
    ap.add_argument("--plan-only", action="store_true", help="Compute and display layout without writing gpt_both0.bin")
    ap.add_argument("--json-out", type=Path, default=None, help="Optional JSON output file for machine-readable partition plan")
    ap.add_argument("--out", type=Path, default=None, help="Output gpt_both0.bin path (required unless --plan-only)")
    args = ap.parse_args()

    if not args.plan_only and args.out is None:
        ap.error("--out is required unless --plan-only is specified")

    total_tail = int(args.userdata_size, 0)
    if args.extra_sizes.strip():
        for tok in args.extra_sizes.split(","):
            tok = tok.strip()
            if tok:
                total_tail += int(tok, 0)

    plan = build_gpt_both0(
        total_tail,
        win_gb=args.win_gb,
        out_path=None if args.plan_only else args.out,
        ratio=args.ratio,
        ratio_basis=args.ratio_basis,
        esp_mib=args.esp_mib,
        stage_gib=args.stage_gib,
        stage_layout=args.stage_layout,
        base_gpt=args.base_gpt,
        verify_sizes=args.verify_sizes,
    )
    print_plan(plan, None if args.plan_only else args.out)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(asdict(plan), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
