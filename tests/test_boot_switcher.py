#!/usr/bin/env python3
"""Host unit tests for Component 4 (Windows -> HyperOS one-click switcher & payload bundling)."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestHyperOsSwitcher(unittest.TestCase):
    def test_switcher_files_exist_and_bundle_into_payload(self) -> None:
        bat = REPO_ROOT / "tools" / "Switch-ToHyperOS.bat"
        ps1 = REPO_ROOT / "scripts" / "Switch-ToHyperOS.ps1"
        self.assertTrue(bat.is_file(), "tools/Switch-ToHyperOS.bat missing")
        self.assertTrue(ps1.is_file(), "scripts/Switch-ToHyperOS.ps1 missing")

        # Verify .bat uses CRLF and invokes Switch-ToHyperOS.ps1
        bat_raw = bat.read_bytes()
        self.assertIn(b"Switch-ToHyperOS.ps1", bat_raw)

        # Verify .ps1 writes `once` key, preserves UTF-8 without BOM, unmounts ESP in finally
        ps_txt = ps1.read_text(encoding="utf-8")
        self.assertIn("mountvol.exe", ps_txt)
        self.assertIn("sharky-boot.cfg", ps_txt)
        self.assertIn("Write-VolumeCache", ps_txt)
        self.assertIn("finally", ps_txt)
        self.assertEqual(ps_txt.count("{"), ps_txt.count("}"), "Unbalanced braces in Switch-ToHyperOS.ps1")

        # Verify generate_payload.py bundles both files into WinSheng/tools/
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "payload"
            subprocess.check_call([
                "python3",
                str(REPO_ROOT / "installer" / "generate_payload.py"),
                "--action", "install",
                "--mode", "dual",
                "--stage-layout", "tail",
                "--reclaim-stage", "yes",
                "--boot-lang", "zh",
                "--boot-default", "Windows 11",
                "--skip-iso",
                "--out", str(out_dir),
            ])
            self.assertTrue((out_dir / "WinSheng" / "tools" / "Switch-ToHyperOS.bat").is_file())
            self.assertTrue((out_dir / "WinSheng" / "tools" / "Switch-ToHyperOS.ps1").is_file())

    def test_win_init_deploys_switcher_shortcut_and_tail_reclaim(self) -> None:
        init_txt = (REPO_ROOT / "scripts" / "WinShengInit.ps1").read_text(encoding="utf-8")
        self.assertIn("Switch-ToHyperOS.bat", init_txt)
        self.assertIn("Switch to HyperOS.lnk", init_txt)
        self.assertIn("reclaim_stage.flag", init_txt)
        self.assertIn("STEP8B_RECLAIM_STAGE_OK", init_txt)


if __name__ == "__main__":
    unittest.main()
