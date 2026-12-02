# Canon Photo Workflow · Canon RAW 全自动后期流水线

> 把「今天拍了照」变成「打开网页开始筛图」，中间不用手动点一下。
> Windows · Python · Canon DPP4 自动化 · 本地视觉模型 · 零云端 API

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) [![CI](https://github.com/LenoLeonLeon/canon-photo-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/LenoLeonLeon/canon-photo-workflow/actions/workflows/ci.yml)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)]()
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)]()

---

<!-- TOC -->
<details open>
<summary><b>目录</b></summary>

- [它解决什么问题](#它解决什么问题)
- [核心能力](#核心能力)
- [环境要求](#环境要求)
- [快速开始](#快速开始)
- [配置（环境变量）](#配置环境变量)
- [常用命令](#常用命令)
- [实测数据](#实测数据)
- [项目结构](#项目结构)
- [已知限制（诚实清单）](#已知限制诚实清单)
- [贡献](#贡献)

</details>
<!-- /TOC -->

## 它解决什么问题

拍完一趟回来，几十到几百张 CR3 堆在一个文件夹里。你要做的机械活是：

1. 把视频挑出去
2. 用 DPP4 一张张（或一批批）导出 JPG
3. 分开人像和风景
4. 逐张看曝光/虚焦/闭眼，挑连拍里最好的一张
5. 给选中的打星，送进 Photoshop / Camera Raw

这个项目把 1–4 全部自动化，产出**一个本地网页选图台**，你只做第 5 步。

```
CR3 原片 + 视频
   │
   ├─[1] 视频分流 ────────────→ Videos\<日期>\
   │
   ├─[2] DPP4 批量转 JPG ─────→ Pictures\<日期>\jpg导出\   （20 张/批，多批并发）
   │
   ├─[3] 本地视觉分类 ────────→ 人像\（人像） / 留在 jpg导出（风景）
   │
   ├─[4] 建索引 ──────────────→ 曝光/锐度指标 · 连拍分组选优 · 素材识别
   │                            人脸评分 · 缩略图
   │
   └─[5] 网页选图台 ──────────→ 保留 / 打星 / 删除 / 送 PS / 胶片冲印
                                星级写入 XMP，与 Camera Raw 双向同步
```

**全部本地运行**：唯一的 AI 是 Ollama 上的本地视觉模型（默认 `qwen3.6:35b`），图片不出本机，云端 token 消耗 0。

![选图台](docs/images/review-shelf.png)

> 截图：真实界面 —— 连拍自动分组、组内 ★ 选优、锐度 / 曝光指标、建议删除标记都在一屏里。

[English README](README.en.md)

---

## 核心能力

| 能力 | 实现 | 说明 |
|---|---|---|
| **DPP4 自动化** | Win32 窗口消息 + 键盘注入 | Canon DPP4 没有命令行接口，本项目直接驱动它的「批量设置」对话框；不抢鼠标 |
| **递减调度（taper）** | 批越大越先提交 | 让最后一批和第一批同时结束；实测比等分批量快 33% |
| **多批并发** | 连续提交不等待 | 单批约 6.7 核，3–4 批并发可吃满 22 核 |
| **本地视觉分类** | Ollama + 宫格批量（9 张/请求） | 0.15 s/张；只看「人物占画面比例」，背影/剪影算人像 |
| **质量筛查** | 纯 CPU（numpy/Pillow） | 过曝/死黑/低锐度/连拍组内选优；曝光用亮度 Y 而非单通道，避免蓝天误判 |
| **人脸评分** | 本地视觉，宫格批量 | 人脸数/睁眼/表情/脸部清晰度/综合分；闭眼、表情崩扣分 |
| **XMP 双向同步** | 只改 `xmp:Rating` / `xmp:Label` | Camera Raw 里打的星能读回，网页里打的星 ACR 能看见 |
| **胶片冲印** | SpektraLab 无头引擎（可选） | 27 支胶片 / 7 种相纸，一键出片 |
| **安全清理** | 只删「已被精修覆盖」的临时 JPG | 进回收站，可还原；CR3 与精修图绝不动 |

---

## 环境要求

| 项 | 要求 | 必需 |
|---|---|---|
| 系统 | Windows 10 / 11 | ✅ |
| Python | 3.10+（含 Pillow、numpy） | ✅ |
| Canon DPP4 | `C:\Program Files\Canon\Digital Photo Professional 4\Dpp4.exe` | ✅（RAW 转换） |
| Ollama | 本地服务 `127.0.0.1:11434`，装一个视觉模型 | 可选（不装则跳过分类/人脸） |
| SpektraLab | `spektralab-host.exe`（胶片冲印） | 可选 |
| Photoshop | 2024+ / Camera Raw 18+ | 可选（修图） |

> DPP4 是 Canon 官方免费软件，随 Canon 相机附带或在 Canon 官网下载。

---

## 快速开始

```powershell
# 1. 克隆
git clone https://github.com/<your-name>/canon-photo-workflow.git
cd canon-photo-workflow

# 2. 安装依赖
pip install pillow numpy

# 3. 把照片放进日期文件夹（这是你自己的事）
#    %USERPROFILE%\Pictures\2026_11_26\*.CR3

# 4. 看计划（只读，不动任何文件）
python scripts/workflow.py plan

# 5. 确认后开跑（视频 + 导出 + 分类 + 索引）
python scripts/workflow.py run --yes

# 6. 打开选图台
python scripts/workflow.py serve --open
#    或双击 photoshelf\start.bat
```

**目录约定**（脚本只读，绝不猜你的目录）：

```
%USERPROFILE%\Pictures\<YYYY_MM_DD>\        ← 你自己按日期建文件夹
    ├── *.CR3                                ← 原片（不动）
    ├── jpg导出\                             ← 自动生成
    ├── 人像\                                ← 自动生成（人像 JPG 移进来）
    └── _素材\<类别>\                        ← 星空/延时/包围素材
%USERPROFILE%\Videos\<YYYY_MM_DD>\          ← 视频移动到这
```

只认 `^\d{4}_\d{2}_\d{2}$` 的目录名，`Frostpunk`、`证件照` 之类一律不碰。

---

## 配置（环境变量）

| 变量 | 默认值 | 作用 |
|---|---|---|
| `PHOTOWF_PICTURES` | `%USERPROFILE%\Pictures` | 照片根目录 |
| `PHOTOWF_VIDEOS` | `%USERPROFILE%\Videos` | 视频去向 |
| `PHOTOSHELF_CLASSIFY_MODEL` | `qwen3.6:35b` | 分类用的 Ollama 模型 |
| `PHOTOSHELF_FACE_MODEL` | 同上 | 人脸评分模型 |
| `PHOTOSHELF_GRID_WORKERS` | `4` | 宫格并行提交路数 |
| `PHOTOSHELF_TILE` | `448` | 宫格每格像素（别改大，会爆显存） |
| `PHOTOWF_NODE` / `PHOTOWF_EGO_MJS` | 自动探测 | 选图台打开浏览器用（可选） |

---

## 常用命令

```powershell
python scripts/workflow.py status              # 全局现状（只读）
python scripts/workflow.py plan                # 计划（只读）
python scripts/workflow.py run --yes           # 全流程
python scripts/workflow.py run --date 2026_11_26 --stages export --yes   # 只补某一步
python scripts/workflow.py serve --open        # 起选图台
python scripts/workflow.py doctor              # 自检
python scripts/workflow.py offline             # 离线自检（不联网也能跑）
```

`--stages` 可选：`videos,export,classify,index,cleanup`，可逗号组合。

---

## 实测数据

在一台 Ryzen AI MAX+ 395（UMA 64GB）上，Canon R5 Mark II 45MP 素材：

| 阶段 | 速度 | 156 张耗时 |
|---|---|---|
| 视频分流 | 同盘移动 | 秒级 |
| RAW → JPG | 40–60 s/张（单批 6.7 核） | 约 25–40 分钟 |
| 人像分类 | 0.15 s/张（宫格并行） | 约 25 秒 |
| 选图索引 | 约 2 s/张（含人脸评分） | 70–85 秒 |
| 筛图 / 修图 | 人工 | 你说了算 |

taper 调度实测：40 张 45MP，等分批量 858 秒 → 递减调度 **570 秒**（快 33%）。

---

## 项目结构

```
scripts/
  workflow.py              统一入口（plan / run / serve / status / doctor）
  importer.py              扫描 / 视频分流 / 分类（纯逻辑）
  batch_export_inplace.py  DPP4 批量导出驱动（20 张/批 + taper + 并发）
  dpp.py                   DPP4 窗口/视图/选择/对话框驱动
  dpp_bridge.ps1           Win32/UIA 桥接层（PowerShell 5.1，零依赖）
  dppctl.py                桥接调用封装
  classify.py              Ollama 视觉分类（宫格批量 + 并行提交）
  qa.py                    质量筛查 + 连拍选优（纯 CPU）
  bench_ollama.py          模型吞吐基准
photoshelf/
  serve.py                 本地 HTTP 服务（标准库，无框架）
  indexer.py               索引构建（指标/素材/分组/分类/人脸/缩略图）
  xmp.py                   XMP sidecar 读写（只动 Rating/Label）
  xmp_sync.py              星级双向同步 CLI
  retouch.py               精修目录对比 / 清理
  film.py                  SpektraLab 无头冲印
  static/                  前端（原生 JS，无 CDN、无构建）
  tools.json               外部工具注册表（加一行 JSON 多一个按钮）
docs/SKILL.md              完整技术文档（含全部踩坑记录）
```

---

## 已知限制（诚实清单）

1. **DPP4 没有命令行接口**——本项目靠 Win32 消息 + 键盘注入驱动它。DPP4 版本更新后窗口结构若变，`dpp.py` 需要适配。
2. **DPP4 单实例**：脚本会先杀掉已有实例再以目标文件夹启动。转换期间别手动操作 DPP 窗口。
3. **导出期间独占**：DPP 转换会吃 6–22 核，建议别同时跑别的重活。
4. **分类需 Ollama**：没装/没启动就跳过分类，人像不会自动归档。
5. **宫格每格别超过 448px**：实测 640/896 会把 Ollama 搞崩（显存爆）。
6. **人脸评分最多 60 张/日期**（保护耗时）。
7. **未在 macOS/Linux 验证**，DPP 自动化部分是 Windows 专属。

---

## 贡献

欢迎 Issue / PR。改 `dpp.py` 之前请先跑 `workflow.py doctor` 确认 DPP 状态，并在 PR 里贴实测日志。

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=LenoLeonLeon/canon-photo-workflow&type=Date)](https://star-history.com/#LenoLeonLeon/canon-photo-workflow&Date)

## 许可证

[MIT](LICENSE)
