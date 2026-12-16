# 小米平板 6S Pro（`sheng` / SM8550）HyperOS + Windows 11 自适应双系统交付指南

本分支（`feat/adaptive-dualboot`）面向 **多配置设备统一交付**（如自用 `12 GB + 512 GB`、客户 `16 GB + 1 TB`，亦兼容 `8 GB / 24 GB` 与 `256 GB` 机型），提供：

1. **单镜像动态内存 UEFI**（配套仓库：[`zus12873/SharkyWoA-UEFI-sheng@feat/adaptive-dualboot`](https://github.com/zus12873/SharkyWoA-UEFI-sheng/tree/feat/adaptive-dualboot)）
   - 同一份 `UEFI-sheng.img` / `SILICIUM_UEFI.fd` 开机按 **Tier 1 ABL FDT 多节点扫描 → Tier 2 SMEM v12 → Tier 3 静态保底** 自动识别并适配 **8 / 12 / 16 / 24 GB** 物理内存，自动守护 16 GB 高端保留页 `[0xBFCBFF000, 0xBFCC00000)` 与低端安全切口 `[0x8B8700000, 0x8C0000000)`。
   - 取消 `8GB / 12GB / 16GB` 多套编译变体，换设备刷机无需重新编译 UEFI。
2. **按比例自适应硬盘分区（Tail 零拷贝回收架构）**
   - `installer/gen_dual_gpt.py` 支持 `--ratio 50:50` / `40:60` / `30:70` / 自定义比例（默认 `--ratio-basis total`，将 Android 固定系统区计入 HyperOS 侧总配额，实现真正整盘均分）。
   - 默认 `--stage-layout tail` 分区顺序：`part29 userdata` → `part30 winesp (512 MiB)` → `part31 win11` → `part32 winstage (9 GiB)`。Windows 首次进桌面并通过校验后自动删除 `winstage` 并把 9 GiB 无损合并回 `C:`。
   - 跨 ROM 防护：写入 GPT 前自动通过 `--verify-sizes` 核验 `super` / `rescue` / `metadata` / `devinfo` / `misc` 五项受保护分区尺寸，不一致立即中止并提示通过 `--base-gpt <lun0_gpt.bin>` 导入目标机原表。
3. **3048×2032 原生星夜毛玻璃双语启动菜单（`幻梦OuO` 定制版）**
   - 纯整数零浮点、零堆内存 GOP 帧缓冲渲染器：内置 Bayer 抖动星夜雪山湖泊壁纸、实时 4-tap Kawase 毛玻璃背景模糊、左上个人头像与 ID、右上 UEFI RTC 实时时钟、居中星芒标题与动态硬件信息（`12/16 GB 内存 · 512 GB/1 TB 存储 · SM8550`）、宽幅发光毛玻璃 OS 卡片、10Hz 零闪烁圆形进度环倒计时、一体化毛玻璃功能胶囊（`切换默认系统 | Fastboot 线刷 | 关机`）与底部实体圆角键帽提示。
   - 支持**音量键 + 电源键**及 **USB-C 键盘**（`↑↓` 导航、`Enter` 启动、`1-6` 直选、`D` 设为默认、`Esc` 停倒计时），并持久化配置至 `winesp:\sharky-boot.cfg`。
4. **Windows 桌面一键切回澎湃 OS**
   - `tools/Switch-ToHyperOS.bat` + `scripts/Switch-ToHyperOS.ps1` 自动提权挂载 `WINESP`，无损写入一次性标志 `once=hyperos` 后重启；UEFI 读取后立刻消费该标志并通过 PMK8550 SDAM2（`"SHKY"`）免菜单直达原厂 HyperOS，单槽双系统永不循环、不占用 B 槽。

---

## 一、实机验证记录

已在 **Xiaomi Pad 6S Pro（`sheng`，12 GB + 512 GB，HyperOS 3 `OS3.0.305.0.WNXMIXM` + Windows 11 Pro 26H2 ARM64）** 上完整跑通并实机验证双系统均正常工作：

| 分区（LUN 0，`50:50` `total` + `tail`） | 512 GB 实机结果 | 1 TB 客户机规划（同命令自适应） |
|---|---|---|
| `part29 userdata`（HyperOS 用户区） | `233.45 GiB`（含系统 `245.26 GiB`） | `462.85 GiB`（含系统 `474.65 GiB`） |
| `part30 winesp`（FAT32 EFI） | `512 MiB` | `512 MiB` |
| `part31 win11`（NTFS 系统盘） | `235.75 GiB`（首启回收后 `244.76 GiB`） | `465.15 GiB`（首启回收后 `474.15 GiB`） |
| `part32 winstage`（尾部安装介质） | `9.00 GiB`（首启自动回收） | `9.00 GiB`（首启自动回收） |

---

## 二、准备条件

### 1. 主机工具
- **macOS**：
  ```bash
  brew install android-platform-tools wimlib dosfstools mtools
  ```
- **Ubuntu / Debian Linux**：
  ```bash
  sudo apt install android-tools-fastboot wimtools dosfstools mtools python3
  ```
- **Windows**：直接使用仓库内 `installer/install.bat`（自动调用内置工具与 `diskpart` / `dism`）。

### 2. 组装 `dist/` 交付包
1. 从上游 [`SharkyWoA/SharkyWoA-sheng` Releases](https://github.com/SharkyWoA/SharkyWoA-sheng/releases) 下载对应版本安装器压缩包，提取 `dist/`（含签名 SM8550 驱动、固件、GPU/Video UMD 与 WinPE 工具）放入本仓库 `dist/` 目录（已被 `.gitignore` 忽略，不入库）。
2. 从 [`zus12873/SharkyWoA-UEFI-sheng` Actions](https://github.com/zus12873/SharkyWoA-UEFI-sheng/actions) 下载本分支编译的通用固件产物，覆盖放入 `dist/`：
   - `dist/UEFI-sheng.img`（及兼容别名 `UEFI-sheng-12gb.img` / `UEFI-sheng-16gb.img`）
   - `dist/SILICIUM_UEFI.fd`（及兼容别名 `SILICIUM_UEFI_12GB.fd` / `SILICIUM_UEFI_16GB.fd`）
   - `dist/BootShim.Dualboot.bin`

### 3. 目标平板前置检查
- Bootloader 已解锁（`fastboot getvar unlocked` 为 `yes`），当前活动槽位为 `a`（`current-slot: a`），且 `boot_a` 为**完整原厂 HyperOS 内核**（若此前刷过其他非原厂内核，需先刷回对应版本的官方 HyperOS 线刷包——**务必保持 BL 解锁，绝不可执行 `flash_all_lock`**）。
- 提前备份平板原有数据（首次按比例缩容 `userdata` 需清空 `userdata + metadata`，以便 HyperOS 首次启动按新容量自动重新格式化 F2FS）。
- **磁盘空间提示（macOS/Linux）**：生成 `winstage.img` 期间需要约 16 GiB 临时空间；若系统盘空间紧张，可通过环境变量 `WORK_DIR=/path/to/external/work` 指定外置高速盘（注意不要将 `TMPDIR` 指向 exFAT 外置盘，否则 macOS `hdiutil attach` 挂载 ISO 会报 `Permission denied`）。

---

## 三、标准刷机流程（512 GB 与 1 TB 客户机完全通用）

### 1. 无损前置验证（可选，零写入）
将平板进入 Fastboot（电源键 + 音量减）后，可先纯内存启动预览星夜双系统菜单与内存识别：
```bash
fastboot getvar product          # 必须为 sheng
fastboot getvar current-slot     # 必须为 a
fastboot getvar slot-retry-count:a  # 若 <= 4，先执行 fastboot set_active a
fastboot boot dist/UEFI-sheng.img
```

### 2. 一键自适应 50:50 安装（macOS / Linux）
```bash
WORK_DIR=/Volumes/12873/sharkywoa_work \
bash installer/install.sh \
  --action install \
  --mode dual \
  --ram auto \
  --ratio 50:50 \
  --ratio-basis total \
  --stage-layout tail \
  --reclaim-stage yes \
  --repartition yes \
  --wipe-userdata yes \
  --user sheng \
  --pass "" \
  --boot-lang zh \
  --boot-default "Windows 11" \
  --boot-timeout 5 \
  --flash-uefi dualboot \
  --download-iso \
  --non-interactive
```
> 若本地已有微软官方 Windows 11 ARM64 ISO，将 `--download-iso` 替换为 `--iso /path/to/Win11_ARM64.iso`；若需要偏重 Windows（如 40:60 或 30:70），修改 `--ratio 40:60` 即可。

### 3. 无人值守安装与首次启动收尾
1. 脚本完成 50:50 GPT 刷写、擦除缩容后的 `userdata/metadata`、写入 `winstage` 并引导 UEFI 后，平板会自动进入 **WinPE 无人值守安装**：
   - 自动格式化 `WIN11`（NTFS）与 `WINESP`（FAT32 512 MiB）；
   - 自动释放 Windows 11 Pro ARM64 并离线注入全部 12 项 SM8550 驱动、固件、Vulkan/GPU UMD 与 `WinShengGptGuard.sys`；
   - 自动写入 `winesp:\sharky-boot.cfg`；
   - 自动运行 `WinShengUefiFlash.exe --dualboot` 原地将原厂 HyperOS `boot_a` 与通用 `SILICIUM_UEFI.fd` 合成为单槽双系统并做 100% 回读校验。
2. 安装完毕自动重启，开机进入 **星夜毛玻璃双系统启动菜单**，默认 5 秒后进入 Windows 11 桌面并自动完成：
   - 部署桌面/开始菜单 **`Switch to HyperOS`** 快捷方式；
   - 自动回收尾部 9 GiB `winstage` 合并进 `C:`；
   - 执行 `WinShengGptFix.exe` 校验所有 UFS LUN GPT 完整性。

---

## 四、日常使用与配置自定义

### 1. 系统切换方式
- **开机/重启**：自动进入星夜毛玻璃启动菜单，音量加/减（或键盘方向键）选择 **Windows 11** 或 **小米澎湃 OS**，按电源键（或回车）进入；按 `D` 或选中底部 **切换默认系统** 可永久修改默认启动项。
- **Windows 切回 HyperOS**：直接双击桌面 **`Switch to HyperOS`**，免菜单一键直达澎湃 OS。
- **HyperOS 切回 Windows**：在澎湃 OS 中直接重启平板即可自动回到星夜菜单进入 Windows 11。

### 2. 自定义菜单配置（`winesp:\sharky-boot.cfg`）
```ini
default=Windows 11
timeout=5
lang=zh
remember_last=0
```
- `lang=zh` / `lang=en`：切换中/英双语界面；
- `timeout=0..60`：倒计时秒数（`0` 为停在菜单等待手动选择）；
- `remember_last=1`：自动记住上次启动的系统为下次默认项；
- `title=自定义标题`：自定义菜单居中主标题。

### 3. 仅更新驱动或升级 UEFI（保留双系统数据）
后续更新 SM8550 驱动或升级启动菜单 UI 时，无需重装系统或重新分区：
```bash
bash installer/install.sh --action update-drivers --mode dual --flash-uefi auto --iso /path/to/Win11_ARM64.iso
```

---

## 五、常见问题与排查要点

1. **绝不使用 `flash_all_lock`**：刷回原厂 HyperOS 线刷包时严禁执行带 `lock` 的脚本，否则在非原厂签名镜像上回锁会导致变砖。
2. **macOS 执行小米官方 `flash_all.sh` 报错 `grep: invalid option -- P`**：macOS 自带 BSD `grep` 不支持 `-P`，请使用 `awk` 替代 `anti` 版本提取，或逐条执行 `flash_all.sh` 中的 `fastboot` 命令（保留 `crclist` / `sparsecrclist` 校验，最后以 `fastboot set_active a` 结束，勿切 `slot b`）。
3. **跨 ROM 模板校验失败（`--verify-sizes` 拦截）**：若客户机所刷 HyperOS 版本的 `super` / `rescue` / `metadata` 分区大小与内置 OS3.0.303.0 模板不一致，切勿强行覆盖；请先导出客户机 LUN 0 前 6 扇区 GPT，传 `--base-gpt <client_lun0_gpt.bin>` 自动继承目标机全部受保护分区与 Disk GUID。
4. **切勿在未清空 `userdata/metadata` 的情况下缩容后直接进 HyperOS**：缩容 `userdata` 后必须同步执行 `fastboot erase userdata` + `fastboot erase metadata`，否则 F2FS 校验旧分区长度会触发进 Recovery。
