[English](README.md) | [简体中文](README.zh-CN.md)

# zf-log

适用于 **Nikon Zf（C 3.01）** 的独立 [Fenestra](https://github.com/WonderLantern/Fenestra) 运行时模块（`zf-log.wlm`），无需修改原厂固件镜像，即可为相机增加经过校准的 **Sony S-Log3 / S-Gamut3.Cine** 与 **RED Log3G10 / REDWideGamutRGB** Log 录制、匹配的 **View Assist（视图辅助）**（实时取景与回放），以及原生 **色调模式** 菜单重命名与实时取景角标。

<p align="center">
  <img src="docs/images/log-plugin-menu.png" alt="Fenestra Log Curves 插件菜单" width="46%" />
  <img src="docs/images/log3g10-tone-mode.png" alt="原生色调模式菜单显示 Log3G10" width="46%" />
</p>

## 功能特性

- **校准的 ISP Log 曲线**：在原厂 10-bit `N-Log` 槽位上切换为经过数学校准的 **S-Log3 / S-Gamut3.Cine** 或 **RED Log3G10 / REDWideGamutRGB**（包含 `M1` 3×3 矩阵、4 列 `RGB_LUT1`、`NLG_GAMMA`、`M2` 与 `CPXS` 查找表）。
- **统一视图辅助（实时取景与回放）**：在实时取景和逐片段回放中自动切换相机内置 View Assist 监看管线至匹配的 Rec.709 变换，并在 Fenestra 菜单中提供独立的 **Auto / Off** 开关。
- **原生元数据与后期软件自动识别**：
  - 写入准确的 `colr` / `NCTG` 元数据（`0x26`、`0x27`、`0x31` 及优化校准名称），使 DaVinci Resolve、Premiere Pro 与 Final Cut Pro 能够直接识别 S-Log3 与 Log3G10 素材。
  - 在拍摄 12-bit RAW 格式时完整保留 12-bit RAW 元数据不变量。
  - 为 S-Log3 与 Log3G10 同步更新 ProRes 422 `udta`/`meta` 元数据。
- **原生 `>` 色调模式子菜单与全局角标**：直接在相机原生 **视频文件类型 → `>` 色调模式** 子菜单中新增可选的 **S-Log3** 与 **Log3G10** 项（`SDR` / `HLG` / `N-Log` / `S-Log3` / `Log3G10`），同步更新上级视频文件类型摘要文字并与 Fenestra 插件菜单双向同步；同时拦截 `0x0A7C`/`0x0A7D`，使实时取景、EVF、HDMI、`i` 菜单、信息显示与回放均准确显示 `[N-LOG]`、`[S-Log3]` 或 `[Log3G10]` 角标。
  - 原厂 Zf C 3.01 仅内置 `[N-LOG]`（`0x0A7C`/`0x0A7D`）图标。默认内置纯数学几何生成的 `[S-Log3]` 与 `[Log3G10]` 角标；如自行持有 Nikon ZR 2.00 固件镜像，可在运行 `tools/generate_payload.py` 时可选传入 `--zr-eg /path/to/zr-c200.eg.bin` 以使用原厂 `[Log3G10]` 图标并保留自定义 `[S-Log3]` 图标。
- **持久化记忆**：将当前 Log 模式与 View Assist 设置保存至 SD 卡 `/FENESTRA/zflg.sel`，开机自动恢复。
- **安全自检与完整恢复**：启动时先执行只读预检，若检测到固件已内置静态 Log 补丁则自动安全禁用；切换回 **Off (N-Log)** 或停止模块时按逆序还原全部指令与数据指针。

## 兼容性

- **相机与固件**：原厂 **Nikon Zf**，固件版本 **C 3.01**
- **Fenestra 运行时**：`WonderLantern/Fenestra` `v0.1.0-2-g67ca45f`（commit `67ca45f`），目标 `zf-c301`
- **模块共存**：使用独立 DRAM 洞穴区域（`0x412BE000..0x412C7FFF`，占用 6 页）与无锁 `B` 链图标挂钩（`0x40338A1C`、`0x40338AEC`），可与 [zf-topscreen](https://github.com/QHXWL/zf-topscreen)、[zf-burst-precapture](https://github.com/QHXWL/zf-burst-precapture) 及 [zf-crop](https://github.com/QHXWL/zf-crop) 共存。

## 安装方法

1. 从 [Releases](../../releases) 页面下载 `zf-log.wlm`（或按下方步骤从源码编译），复制到 SD 卡的 `/FENESTRA/` 目录中。
   - **macOS 用户**：请务必去除 AppleDouble 资源分支文件（`._*`），避免相机尝试加载元数据占位文件：
     ```sh
     COPYFILE_DISABLE=1 cp -X build/zf-log.wlm /Volumes/<CARD>/FENESTRA/
     rm -f /Volumes/<CARD>/FENESTRA/._*
     ```
2. 开启 Nikon Zf，进入 **Fenestra → Log Curves**。
3. 选择 **Log Mode**（`Off (N-Log)`、`S-Log3` 或 `Log3G10`）以及 **View Assist**（`Auto` 或 `Off`）。
4. 在相机原生 **视频拍摄菜单 → 色调模式** 中，选择重命名后的 `S-Log3` 或 `Log3G10` 槽位进行 10-bit 视频拍摄。

## 从源码构建

需要 AArch64 裸机 GNU 工具链（`aarch64-linux-gnu-gcc` + GNU Binutils 2.42+）、Python 3.10+（含 `capstone`）以及本地 `WonderLantern/Fenestra` 仓库（`v0.1.0-2-g67ca45f`，commit `67ca45f`）。

```sh
# 1.（可选）校验或重新生成纯数学几何实时取景角标 PNG
python3 tools/generate_icons.py --check

# 2. 生成 src/zf_log_payload.h（提供 --eg 时校验全部 34 处原厂前像）
python3 tools/generate_payload.py --eg /path/to/zf-c301.eg.bin

# 3. 编译 build/zf-log.wlm（执行 6 项安全门禁：0 重定位、entry_abi=1、0 FP/SIMD、字库校验）
python3 tools/build_wlm.py \
  --fenestra /path/to/Fenestra \
  --eg /path/to/zf-c301.eg.bin

# 4. 运行验证测试（支持无固件纯源码模式，或通过 ZF_EG_PATH 校验前像）
python3 tests/test_zf_log.py
ZF_EG_PATH=/path/to/zf-c301.eg.bin python3 tests/test_zf_log.py
```

## 技术文档

请参阅 [docs/log-curves.zh-CN.md](docs/log-curves.zh-CN.md) 了解洞穴内存布局、运行时挂钩表、M1/M2 动态克隆机制及恢复顺序。

## 许可证

采用 [CC BY-NC-SA 4.0](LICENSE) 许可协议，并附带 [商业摄影许可例外](EXCEPTIONS.md)。致谢与纯净资产说明见 [NOTICE.md](NOTICE.md)。

## 免责声明

这是一个非官方的独立项目，**与尼康公司（Nikon Corporation）及 Fenestra / WonderLantern
的作者均无关联，也未获得其授权或认可**。"Nikon" 和 "Zf" 是其各自所有者的商标，此处仅用于说明兼容性。

本仓库不包含尼康固件、解密或修改过的固件镜像，也不包含尼康代码；只包含原创源代码、
纯数学几何生成的角标图标、校准的数学查找表、校验绑定位置所需的最小指令字和地址，以及文档。相机和固件需由你自行提供。

本软件**按"原样"提供，不附带任何形式的担保**。改变相机固件的行为可能使保修失效、损坏数据
或导致相机故障。任何使用后果由你自行负责。请不要在无法承受故障风险的相机上使用。
