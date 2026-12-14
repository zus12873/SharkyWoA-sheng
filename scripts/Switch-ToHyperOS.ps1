# Switch-ToHyperOS.ps1 - One-Click Reboot to Xiaomi HyperOS (or Fastboot)
# Xiaomi Pad 6S Pro 12.4 (sheng, SM8550)
#
# Writes `once=hyperos` (one-shot trigger) into WINESP:\sharky-boot.cfg while
# preserving all existing user settings (default=, lang=, timeout=, title=, entry=),
# flushes & unmounts WINESP cleanly, and triggers an immediate Windows reboot.
# On next boot, Sharky Boot Menu consumes `once=hyperos`, clears it from disk,
# and immediately boots HyperOS via PMK8550 SDAM2 ("SHKY") with zero boot loops.
param(
    [ValidateSet('hyperos', 'windows', 'fastboot')]
    [string]$Target = 'hyperos',
    [switch]$SetDefault,
    [switch]$NoReboot,
    [string]$ConfigPath = ''
)

$ErrorActionPreference = 'Stop'

function Update-SharkyBootCfgContent {
    param(
        [string]$RawText,
        [string]$KeyName,
        [string]$NewValue
    )
    $lines = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrEmpty($RawText)) {
        $clean = $RawText.TrimStart([char]0xFEFF)
        foreach ($ln in ($clean -split "`r?`n")) {
            $lines.Add($ln)
        }
        while ($lines.Count -gt 0 -and [string]::IsNullOrEmpty($lines[$lines.Count - 1])) {
            $lines.RemoveAt($lines.Count - 1)
        }
    } else {
        $lines.Add('# Sharky Boot Menu configuration (Xiaomi Pad 6S Pro / sheng)')
        $lines.Add('default=Windows 11')
        $lines.Add('timeout=5')
        $lines.Add('lang=zh')
        $lines.Add('remember_last=0')
    }

    $pattern = "^\s*$([regex]::Escape($KeyName))\s*="
    $replaced = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) {
            if (-not $replaced) {
                $lines[$i] = "${KeyName}=${NewValue}"
                $replaced = $true
            } else {
                $lines[$i] = $null
            }
        }
    }
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($ln in $lines) {
        if ($null -ne $ln) { $out.Add($ln) }
    }
    if (-not $replaced) {
        $out.Add("${KeyName}=${NewValue}")
    }
    return (($out -join "`n") + "`n")
}

function Find-FreeDriveLetter {
    $used = @((Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue).Name)
    foreach ($ch in @('S', 'Y', 'Z', 'W', 'V', 'U', 'T', 'R', 'Q', 'P')) {
        if ($used -notcontains $ch) {
            return $ch
        }
    }
    throw "No free drive letter available to mount WINESP."
}

$mountedLetter = $null
$mountedViaMountvol = $false
$mountedDiskNum = $null
$mountedPartNum = $null

try {
    $cfgFile = $ConfigPath
    if ([string]::IsNullOrWhiteSpace($cfgFile)) {
        $letter = Find-FreeDriveLetter
        $drv = "${letter}:"

        # Method 1: Official Windows mountvol /S (mounts active EFI System Partition)
        $mvOut = & mountvol.exe $drv /S 2>&1
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath "${drv}\")) {
            $mountedLetter = $letter
            $mountedViaMountvol = $true
        } else {
            # Method 2: Locate GPT EFI System Partition on boot disk and assign temporary letter
            $espGuid = '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
            $bootDisk = Get-Disk -ErrorAction Stop | Where-Object { $_.IsBoot -or $_.IsSystem } | Select-Object -First 1
            if (-not $bootDisk) {
                throw "Could not locate boot disk (mountvol /S failed: $($mvOut -join ' '))."
            }
            $espPart = Get-Partition -DiskNumber $bootDisk.Number -ErrorAction Stop |
                Where-Object { [string]$_.GptType -ieq $espGuid } |
                Select-Object -First 1
            if (-not $espPart) {
                throw "EFI System Partition (WINESP) not found on Disk $($bootDisk.Number)."
            }
            if ($espPart.DriveLetter) {
                $drv = "$($espPart.DriveLetter):"
            } else {
                Add-PartitionAccessPath -DiskNumber $bootDisk.Number -PartitionNumber $espPart.PartitionNumber -AccessPath "${drv}\" -ErrorAction Stop
                $mountedLetter = $letter
                $mountedDiskNum = $bootDisk.Number
                $mountedPartNum = $espPart.PartitionNumber
            }
        }
        $cfgFile = "${drv}\sharky-boot.cfg"
    }

    $existing = ''
    if (Test-Path -LiteralPath $cfgFile) {
        $existing = [System.IO.File]::ReadAllText($cfgFile, [System.Text.Encoding]::UTF8)
    }

    $keyToSet = if ($SetDefault) { 'default' } else { 'once' }
    $valToSet = switch ($Target) {
        'hyperos'  { if ($SetDefault) { 'HyperOS' } else { 'hyperos' } }
        'windows'  { if ($SetDefault) { 'Windows 11' } else { 'windows' } }
        'fastboot' { 'fastboot' }
    }
    $updated = Update-SharkyBootCfgContent -RawText $existing -KeyName $keyToSet -NewValue $valToSet
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($cfgFile, $updated, $utf8NoBom)

    # Flush volume cache so FAT32 directory entry & data sectors hit UFS before reboot
    if ($mountedLetter) {
        try { Write-VolumeCache -DriveLetter $mountedLetter -ErrorAction SilentlyContinue } catch {}
    }

    # Keep esp_backup in sync ONLY for permanent default changes (never cache one-shot `once=`)
    if ($SetDefault -and (Test-Path -LiteralPath 'C:\WinSheng\esp_backup')) {
        [System.IO.File]::WriteAllText('C:\WinSheng\esp_backup\sharky-boot.cfg', $updated, $utf8NoBom)
    }

    Write-Host "[OK] Updated $cfgFile ($keyToSet=$valToSet)."
} finally {
    if ($mountedLetter) {
        $drv = "${mountedLetter}:"
        if ($mountedViaMountvol) {
            & mountvol.exe $drv /D 2>&1 | Out-Null
        } elseif ($null -ne $mountedDiskNum -and $null -ne $mountedPartNum) {
            Remove-PartitionAccessPath -DiskNumber $mountedDiskNum -PartitionNumber $mountedPartNum -AccessPath "${drv}\" -ErrorAction SilentlyContinue
        }
    }
}

if (-not $NoReboot -and -not $SetDefault) {
    $msg = switch ($Target) {
        'hyperos'  { 'Switching to Xiaomi HyperOS...' }
        'fastboot' { 'Rebooting into Fastboot mode...' }
        default    { 'Rebooting into Windows 11...' }
    }
    Write-Host "[REBOOT] $msg"
    & shutdown.exe /r /t 1 /f /c $msg | Out-Null
}
