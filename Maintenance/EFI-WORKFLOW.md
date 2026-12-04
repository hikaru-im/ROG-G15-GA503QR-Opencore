# GA503QR EFI 备份、修改与校验规范

适用设备为 ASUS ROG Zephyrus G15 GA503QR。将 `Maintenance/efi-policy.example.json` 复制为 `Maintenance/efi-policy.json`，用 `diskutil info` 核对目标 EFI 系统分区的分区 UUID 和挂载路径，再填入本地策略。下载与目标 OpenCore 版本一致的 [OpenCorePkg](https://github.com/acidanthera/OpenCorePkg/releases)，在本地策略中填写版本和 `ocvalidate` 路径。示例按 1.0.8 候选编写。操作 2024 年 EFI 时，先核对并填写它对应的版本。

## 不可省略的规则

1. 按本地策略记录的 GPT 分区 UUID 识别真实 ESP，并确认为可写 FAT32 EFI 分区。
2. 修改前，项目 `EFI/` 与真实 ESP 必须逐文件一致；`config.plist` 必须通过 `plutil` 和与当前 OpenCore **同版本**的 `ocvalidate`。
3. 修改前必须同时生成：
   - 普通磁盘上的 `Backups/EFI-时间-before-名称/`；
   - `GA503QR-EFI-Recovery-时间-before-名称/` 恢复包，供 Windows 恢复；默认放在
     FAT32 ESP 根目录。ESP 空间不足时，使用 `--recovery-root` 放到明确记录的普通磁盘目录。
4. 两份快照都保存完整 EFI 有效载荷和 SHA-256 manifest。`._*` 与 `.DS_Store` 属于 macOS 元数据，不进入恢复载荷或变更判断；`.contentVisibility` 等 OpenCore 文件仍纳入。
5. Windows 恢复脚本必须核对 ESP UUID、备份文件集合及全部 SHA-256。恢复前将当前 `EFI` 改名为 `EFI-BROKEN-时间戳`；恢复失败时自动回滚；脚本不得自动重启。
6. EFI 修改先在候选文件上完成并校验。写入真实 ESP 后，必须将同一结果同步到项目 `EFI/`。
7. 修改后用显式允许清单审核差异。任何未声明的新增、删除或内容变化都必须令校验失败。
8. 工具不加载 kext、不执行 ACPI 方法、不修改系统 Kernel Collection，也不重启。文件校验通过不等同于实机启动验证。

## 固定命令

在项目根目录执行。

修改前预检：

```bash
make -C Maintenance check
```

生成双份恢复点，`LABEL` 用简短 ASCII 名称：

```bash
make -C Maintenance snapshot LABEL=rog-bridge-v2
```

ESP 空间不足时，不删除旧恢复点来凑空间，改用普通磁盘目录：

```bash
python3 Maintenance/efi_guard.py snapshot \
  --label rog-bridge-v2 \
  --recovery-root /Volumes/Data/ROG-Helper-Recovery
```

恢复包可以放在任意 Windows 能访问的磁盘。运行 `RESTORE.cmd` 时会要求输入
为 ESP 分配的盘符，然后校验分区 UUID；不会按包所在分区猜测目标。

命令完成后才可修改 EFI。它会输出本地备份与 Windows 恢复包的绝对路径，并写入 `Maintenance/latest-efi-snapshot.json`。

修改后严格审核差异。下例只允许新增一个由两个文件构成的 kext，并修改配置：

```bash
python3 Maintenance/efi_guard.py compare \
  --before Backups/EFI-时间-before-rog-bridge-v2/ESP-EFI \
  --after /Volumes/ESP/EFI \
  --allow-added 'OC/Kexts/ROGACPIBridge.kext/Contents/Info.plist' \
  --allow-added 'OC/Kexts/ROGACPIBridge.kext/Contents/MacOS/ROGACPIBridge' \
  --allow-changed 'OC/config.plist' \
  --report Maintenance/changes/YYYY-MM-DD-short-change-name.json
```

允许项是 glob，可用 `OC/Kexts/Name.kext/**` 表示整个 bundle。每个声明的允许模式都必须实际出现，防止“预期要改但没有改”的情况被忽略。`--report` 生成不可覆盖的审核记录；文件已存在时命令会停止，不能静默改写历史。

写入完成后的全量检查：

```bash
make -C Maintenance check
```

复核恢复包：

```bash
make -C Maintenance verify-recovery PACKAGE=/Volumes/ESP/GA503QR-EFI-Recovery-...
make -C Maintenance verify-snapshot SNAPSHOT=Backups/EFI-...
```

运行工具测试：

```bash
make -C Maintenance test
```

## Windows 恢复

1. 在 Windows 管理员终端中用 `diskpart` 给正确的 EFI 系统分区分配盘符。
2. 打开本次修改前生成的 `GA503QR-EFI-Recovery-...` 文件夹。
3. 右键 `RESTORE.cmd`，选择“以管理员身份运行”。
4. 输入分配给 ESP 的盘符；脚本会核对分区 UUID。
5. 看到 `RESTORE COMPLETED SUCCESSFULLY` 后再手动重启。

恢复脚本仍需在 Windows 实机至少演练一次，演练应使用临时 FAT32 测试分区或完整磁盘镜像，不能以当前启动 ESP 作为无风险测试环境。

## 审核记录

每次变更至少记录：

- 修改目的和允许变更清单；
- 修改前本地备份与 Windows 恢复包路径；
- 修改前后 `config.plist` SHA-256；
- `plutil`、对应版本 `ocvalidate`、启用引用存在性检查结果；
- 项目 EFI 与真实 ESP 是否逐文件一致；
- 是否重启、是否完成该版本实机启动验证。
