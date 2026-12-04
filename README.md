# ASUS ROG Zephyrus G15 GA503QR · OpenCore

在 ROG Zephyrus G15 GA503QR 上运行 macOS Tahoe 的 OpenCore 配置，包含当前 EFI、可复现的维护流程，以及独立维护的 [ROG-Helper](https://github.com/hikaru-im/ROG-Helper) 控制工具。

本机当前运行 **macOS Tahoe 26.7.2（25G332）**，使用 AMD 核显驱动内屏，NootedRed 已启用 Metal 3。内屏息屏唤醒和 Intel AX210 蓝牙已在实机验证。

> 仓库中的 EFI 就是当前 Tahoe 配置，已清除个人 SMBIOS 信息并通过 OpenCore 1.0.8 `ocvalidate`。写入前请先备份现有 ESP，并生成自己的 SMBIOS。

## 项目包含什么

| 路径 | 内容 |
| --- | --- |
| `EFI/` | 当前 Tahoe 配置，包含 OpenCore、ACPI、驱动和 kext。 |
| `Maintenance/` | ESP 身份核对、快照、差异审核和 Windows 恢复包生成工具。 |
| `Maintenance/EFI-WORKFLOW.md` | 每次修改 EFI 前必须执行的流程。 |
| `Maintenance/efi-policy.example.json` | 本地策略模板，填写目标 ESP 的 UUID 和校验器路径。 |

## 实测硬件

| 部件 | 配置 |
| --- | --- |
| 型号 | ASUS ROG Zephyrus G15 GA503QR |
| 处理器 | AMD Ryzen 9 5900HS |
| 核显 | AMD Radeon Renoir，NootedRed 驱动 |
| 独显 | NVIDIA GeForce RTX 3070 Laptop（`10DE:249D`） |
| 内置屏幕 | 2560 × 1440 |
| 无线网卡 | Intel AX210 |
| 目标 SMBIOS | `MacBookPro16,2` |
| OpenCore | 1.0.8 |

## 兼容性

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| macOS Tahoe 启动 | 已验证 | 本机运行 26.7.2（25G332）。 |
| 内置屏幕 | 已验证 | 2560 × 1440，由 AMD Renoir 驱动。 |
| 核显加速 | 已验证 | NootedRed 已加载，系统报告 Metal 3。 |
| 内屏息屏唤醒 | 已验证 | 屏幕熄灭后可正常恢复显示。 |
| AX210 蓝牙 | 已验证 | 控制器可识别并正常使用。 |
| ROGACPIBridge | 已验证 | `0.2.6` 已由内核加载。 |
| 键盘、触控板、音频 | 部分验证 | VoodooI2C、AppleALC 等驱动已加载，具体功能未逐项记录。 |
| RTX 3070 | 实验性 | NullMoth 驱动安装于系统卷，不作为默认图形路径。 |
| 视频硬件编解码 | 已知问题 | 曾出现 VCN 队列故障并导致 WindowServer 崩溃，不建议依赖。 |
| 外接显示 | 未验证 | 未记录 Type-C 或 HDMI 外接显示结果。 |
| 整机睡眠 | 未单独验证 | 已验证的是内屏息屏唤醒，不等同于 S3 睡眠。 |

## EFI 组件

| 组件 | 版本 | 用途 |
| --- | --- | --- |
| Lilu | 1.7.2 | 内核补丁基础库 |
| VirtualSMC | 1.3.7 | SMC 模拟 |
| NootedRed | 0.9.0 | AMD 核显加速 |
| AirportItlwm | 2.3.0 | Intel Wi-Fi |
| IntelBluetoothFirmware | 2.5.1 | AX210 蓝牙 |
| AppleALC | 1.9.7 | 音频 |
| VoodooI2C | 2.9.1 | 触控板与 I2C HID |
| AMDRyzenCPUPowerManagement | 0.7.2 | CPU 电源管理与遥测 |
| ROGACPIBridge | 0.2.6 | 性能档位、风扇与 ATK 事件 |
| RestrictEvents | 1.1.6 | 机型兼容性处理 |

## 安装前提

- 仅针对 GA503QR。不同型号、BIOS 版本或更换过网卡的机器需要单独验证。
- 使用与本配置相同版本的 OpenCore 1.0.8 和对应的 `ocvalidate`。
- `SecureBootModel` 为 `Disabled`。
- 仓库中的 `SystemSerialNumber`、`MLB` 和 `SystemUUID` 已替换为占位值。安装前用 GenSMBIOS 生成自己的 `SystemSerialNumber`、`MLB`、`SystemUUID` 和 `ROM`。
- 安装前备份当前 ESP，并保留一个能在 Windows 下恢复的副本。

当前配置使用的启动参数：

```text
-v debug=0x100 keepsyms=1 -amfipassbeta -ibtcompatbeta alcid=66
pci_log_mode=5 -NRedDisplayFix -NRedVideoFix nvfb=1 nvaccel=1
nvfbheads=4 -nvkmsnosmooth amfi_get_out_of_my_way=0x1 amfi=0x80
ipc_control_port_options=0 revpatch=sbvmm
```

其中 `-v debug=0x100 keepsyms=1 pci_log_mode=5` 是诊断参数，完成排查后可以按需移除。

## 安装流程

1. 克隆本仓库，或从 Releases 下载对应版本。
2. 复制 `EFI/OC/config.plist`，生成并填入自己的 SMBIOS 信息。
3. 备份目标 ESP，确认磁盘和分区没有选错。
4. 把 `EFI/` 写入 ESP 根目录。
5. 首次启动时保留 `-v`，确认 OpenCore 能进入安装器或系统。
6. 进入系统后逐项检查显卡、蓝牙、音频、触控板和唤醒，再决定是否移除诊断参数。

写入前建议先用 [EFI 维护流程](Maintenance/EFI-WORKFLOW.md) 核对目标磁盘，并保留可恢复的备份。

## 维护与恢复

维护工具按 GPT 分区 UUID 识别目标 ESP，比较项目目录与启动分区的逐文件差异，并生成：

- 普通磁盘上的本地快照；
- 带 SHA-256 清单的 Windows 恢复包；
- 只允许声明差异通过的审核记录。

开始前，把 `Maintenance/efi-policy.example.json` 复制为 `Maintenance/efi-policy.json`，填入目标 ESP 的 UUID 和 `ocvalidate` 路径。完整命令见 [EFI 维护流程](Maintenance/EFI-WORKFLOW.md)。

```sh
make -C Maintenance check
make -C Maintenance snapshot LABEL=before-change
make -C Maintenance test
```

工具只读写文件，不加载 kext、不执行 ACPI 方法，也不会重启。文件检查通过不等于实机启动验证。

## ROG-Helper

ROG-Helper 提供键盘背光、灯效、CPU 监控，以及依赖 ROGACPIBridge 的性能档位和风扇控制。源码、构建方式和功能边界在独立仓库维护。

[ROG-Helper 源码与使用说明](https://github.com/hikaru-im/ROG-Helper)

## 更新记录

| 日期 | 内容 |
| --- | --- |
| 2026-12-04 | 更新 Tahoe EFI，清除个人 SMBIOS，补充兼容性和维护说明。 |

## 参考项目

- [OpenCorePkg](https://github.com/acidanthera/OpenCorePkg) 与 [Dortania OpenCore Install Guide](https://dortania.github.io/OpenCore-Install-Guide/)
- [NootedRed](https://github.com/ChefKissInc/NootedRed)
- [itlwm / IntelBluetoothFirmware](https://github.com/OpenIntelWireless)
- [NullMoth NVIDIA macOS driver](https://github.com/nullmoth/nvidia-macos-driver)
- [G-Helper](https://github.com/seerge/g-helper)

## 免责声明

Hackintosh 配置依赖具体机型和固件版本。写入错误的 EFI 可能导致无法启动，操作前请确认备份可用。本仓库不提供硬件损坏或数据丢失的担保。

仓库尚未声明开源许可证。转载或再分发前请先联系维护者。
