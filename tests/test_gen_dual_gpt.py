#!/usr/bin/env python3
"""Unit tests for adaptive proportional gen_dual_gpt.py (256 GB / 512 GB / 1 TB)."""
from __future__ import annotations

import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "installer"))
import gen_dual_gpt as gdg  # noqa: E402


def verify_gpt_blob(blob: bytes, expected_names_29_32: list[str]) -> list[tuple[str, int, int]]:
    assert len(blob) == 11 * gdg.LBS == 45056
    # Protective MBR
    assert blob[510:512] == b"\x55\xAA"
    assert blob[446 + 4] == 0xEE

    pri = blob[gdg.LBS:2 * gdg.LBS]
    ents_pri = blob[2 * gdg.LBS:6 * gdg.LBS]
    ents_bak = blob[6 * gdg.LBS:10 * gdg.LBS]
    bak = blob[10 * gdg.LBS:11 * gdg.LBS]
    assert ents_pri == ents_bak

    for label, hdr in (("primary", pri), ("backup", bak)):
        assert hdr[:8] == b"EFI PART", f"{label} missing sig"
        hsz = struct.unpack_from("<I", hdr, 12)[0]
        hcrc = struct.unpack_from("<I", hdr, 16)[0]
        chk = bytearray(hdr[:hsz])
        struct.pack_into("<I", chk, 16, 0)
        assert (zlib.crc32(chk) & 0xFFFFFFFF) == hcrc, f"{label} header CRC mismatch"

    num_ent, ent_sz, ent_crc = struct.unpack_from("<III", pri, 80)
    assert num_ent == 32 and ent_sz == 128
    assert (zlib.crc32(ents_pri[:num_ent * ent_sz]) & 0xFFFFFFFF) == ent_crc

    parts = []
    prev_end = 5
    for idx in range(32):
        o = idx * 128
        flba, llba, _attrs = struct.unpack_from("<QQQ", ents_pri, o + 32)
        name = ents_pri[o + 56:o + 128].decode("utf-16le").rstrip("\x00")
        assert flba > prev_end, f"Overlap at part {idx+1} {name}: {flba} <= {prev_end}"
        assert llba >= flba
        prev_end = llba
        parts.append((name, flba, llba))

    assert [p[0] for p in parts[28:32]] == expected_names_29_32
    # Partitions 30..32 start on 1 MiB (256-sector) boundaries
    for name, flba, _llba in parts[29:32]:
        assert flba % gdg.ALIGN_SECTORS == 0, f"{name} first_lba {flba} not 1 MiB aligned"
    return parts


class TestAdaptiveDualGpt(unittest.TestCase):
    # Realistic LUN0 userdata sizes (4K-aligned) for 256 GB, 512 GB, 1 TB sheng UFS 4.0
    U_256G = 60_912_571 * gdg.LBS   # ~232.36 GiB (exact board.toml value)
    U_512G = 121_896_960 * gdg.LBS  # ~465.00 GiB
    U_1TB  = 244_056_064 * gdg.LBS  # ~931.00 GiB

    def test_512gb_and_1tb_proportional_total_basis(self):
        with tempfile.TemporaryDirectory() as td:
            for u_bytes, exp_sku in [(self.U_256G, "256 GB"), (self.U_512G, "512 GB"), (self.U_1TB, "1 TB")]:
                for ratio, exp_h, exp_w in [("50:50", 50.0, 50.0), ("40:60", 40.0, 60.0), ("30:70", 30.0, 70.0)]:
                    out = Path(td) / f"gpt_{exp_sku.replace(' ', '')}_{ratio.replace(':', '_')}.bin"
                    plan = gdg.build_gpt_both0(u_bytes, out_path=out, ratio=ratio, ratio_basis="total", stage_layout="tail")
                    self.assertEqual(plan.nominal_sku, exp_sku)
                    self.assertAlmostEqual(plan.hyper_total_share_pct, exp_h, delta=0.15)
                    self.assertAlmostEqual(plan.win_total_share_pct, exp_w, delta=0.15)
                    self.assertEqual((plan.esp_part, plan.win_part, plan.stage_part), (30, 31, 32))
                    parts = verify_gpt_blob(out.read_bytes(), ["userdata", "winesp", "win11", "winstage"])
                    # Verify win11 is directly contiguous before winstage for zero-copy reclaim
                    self.assertEqual(parts[30][2] + 1, parts[31][1])

    def test_usable_basis_and_classic_layout(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "gpt_usable_classic.bin"
            plan = gdg.build_gpt_both0(self.U_1TB, out_path=out, ratio="40:60", ratio_basis="usable", stage_layout="classic")
            self.assertEqual((plan.esp_part, plan.stage_part, plan.win_part), (30, 31, 32))
            verify_gpt_blob(out.read_bytes(), ["userdata", "winesp", "winstage", "win11"])
            avail = self.U_1TB - plan.esp_bytes - plan.stage_bytes
            self.assertAlmostEqual(plan.win_bytes / avail, 0.60, delta=0.005)

    def test_repartition_sum_recovery_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            out1 = Path(td) / "gpt1.bin"
            p1 = gdg.build_gpt_both0(self.U_1TB, out_path=out1, ratio="50:50", stage_layout="tail")
            # Re-run on an already dual-booted tablet by summing existing tail partitions
            recovered_tail = p1.userdata_bytes + p1.esp_bytes + p1.win_bytes + p1.stage_bytes
            self.assertEqual(recovered_tail, self.U_1TB)
            out2 = Path(td) / "gpt2.bin"
            p2 = gdg.build_gpt_both0(recovered_tail, out_path=out2, ratio="30:70", stage_layout="tail")
            self.assertEqual(p2.total_lba, p1.total_lba)
            self.assertAlmostEqual(p2.win_total_share_pct, 70.0, delta=0.15)

    def test_verify_sizes_accepts_exact_and_rejects_mismatch(self):
        super_bytes = (3094591 - 211008 + 1) * gdg.LBS
        rescue_bytes = (211007 - 178240 + 1) * gdg.LBS
        ok_spec = f"super=0x{super_bytes:x},rescue=0x{rescue_bytes:x}"
        plan = gdg.build_gpt_both0(self.U_512G, ratio="50:50", verify_sizes=ok_spec)
        self.assertEqual(plan.nominal_sku, "512 GB")

        bad_spec = f"super=0x{super_bytes + 4096:x},rescue=0x{rescue_bytes:x}"
        with self.assertRaises(ValueError) as ctx:
            gdg.build_gpt_both0(self.U_512G, ratio="50:50", verify_sizes=bad_spec)
        self.assertIn("ABORT", str(ctx.exception))

    def test_base_gpt_preserves_custom_rom_guids_verbatim(self):
        with tempfile.TemporaryDirectory() as td:
            # Synthesize a custom OS3.0.306.0 CN ROM gpt_both0.bin with unique disk & super GUIDs
            custom_disk_guid = "11223344556677889900aabbccddeeff"
            custom_super_uid = "ffeeddccbbaa00998877665544332211"
            custom_parts = list(gdg.OFFICIAL_PARTS_1_28)
            name, t_hex, _u, flba, llba, attrs = custom_parts[27]
            custom_parts[27] = (name, t_hex, custom_super_uid, flba, llba, attrs)
            tpl = gdg.BaseGptTemplate(
                disk_guid_hex=custom_disk_guid,
                first_usable_lba=6,
                parts_1_28=custom_parts,
                userdata_first_lba=gdg.USERDATA_FIRST_LBA,
                userdata_type_hex=gdg.USERDATA_TYPE_HEX,
                userdata_unique_hex="abcdef0123456789abcdef0123456789",
                userdata_attrs=0,
                source="synthetic-306",
            )
            base_path = Path(td) / "base_306.bin"
            base_plan = gdg.compute_partition_plan(tpl, self.U_1TB, ratio="50:50")
            gdg.write_gpt_both0(tpl, base_plan, base_path)

            out_path = Path(td) / "out_306.bin"
            p = gdg.build_gpt_both0(self.U_1TB, out_path=out_path, ratio="40:60", base_gpt=base_path)
            blob = out_path.read_bytes()
            verify_gpt_blob(blob, ["userdata", "winesp", "win11", "winstage"])
            # Disk GUID and super Unique GUID must match base_306 verbatim
            self.assertEqual(blob[gdg.LBS + 56:gdg.LBS + 72].hex(), custom_disk_guid)
            super_off = 2 * gdg.LBS + 27 * 128
            self.assertEqual(blob[super_off + 16:super_off + 32].hex(), custom_super_uid)
            udata_off = 2 * gdg.LBS + 28 * 128
            self.assertEqual(blob[udata_off + 16:udata_off + 32].hex(), "abcdef0123456789abcdef0123456789")
            self.assertEqual(p.base_gpt_source, "file:base_306.bin")

    def test_legacy_win_gb_and_safety_floors(self):
        plan = gdg.build_gpt_both0(self.U_256G, win_gb=64, stage_layout="classic")
        self.assertGreaterEqual(plan.win_bytes, 64 * gdg.GIB)
        with self.assertRaises(ValueError):
            gdg.build_gpt_both0(self.U_256G, ratio="5:95")  # violates >=32 GiB HyperOS floor
        with self.assertRaises(ValueError):
            gdg.build_gpt_both0(self.U_256G, ratio="95:5")  # violates >=64 GiB Windows floor


if __name__ == "__main__":
    unittest.main()
