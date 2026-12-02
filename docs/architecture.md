# Architecture · canon-photo-workflow

## 总览

```
                    ┌─────────────────────────────────────────┐
  Pictures\<date>\  │            scripts/workflow.py          │
   ├─ *.CR3 ────────▶│  plan / run / serve / status / doctor    │
   ├─ 视频           └────────────┬────────────────────────────┘
   └─ 其它文件                    │
                    ┌─────────────┼─────────────┬──────────────┐
                    ▼             ▼             ▼              ▼
              importer.py   batch_export_    classify.py     qa.py
             (扫描/分流)    inplace.py       (Ollama 视觉)   (CPU 指标)
                              │ dpp.py                       │
                              │ dppctl.py                    │
                              │ dpp_bridge.ps1 (Win32/UIA)   │
                              ▼                              ▼
                        jpg导出\*.JPG  ──────▶  indexer.py（一次判定）
                                                     │
                                            state/shelf/<date>/index.json
                                                     │
                                                     ▼
                                             photoshelf/serve.py
                                             （本地 HTTP，无框架）
                                                     │
                                                     ▼
                                             浏览器选图台
                                           打星 / 删除 / 送 PS
                                                     │
                                                     ▼
                                              xmp.py / xmp_sync.py
                                              （Rating ↔ ACR）
```

## 模块职责

| 模块 | 职责 | 不负责 |
|---|---|---|
| `workflow.py` | 统一入口、阶段编排、确认闸门、估时 | 具体实现 |
| `importer.py` | 扫描日期夹、视频分流、调用分类 | DPP 操作 |
| `batch_export_inplace.py` | 分批、taper 调度、并发提交、进度轮询 | 窗口细节 |
| `dpp.py` | DPP4 窗口/视图/文件夹导航/批量设置 | 业务编排 |
| `dpp_bridge.ps1` | Win32/UIA 原语（PowerShell 5.1，零依赖） | 决策 |
| `classify.py` | 宫格拼图、并行提交、结果归并 | 人脸评分 |
| `qa.py` | 曝光/锐度/指纹/连拍分组/组内选优 | 模型调用 |
| `indexer.py` | 一次判定：素材识别 + 分组 + 分类 + 人脸 + 缩略图 | 文件移动策略 |
| `serve.py` | HTTP 服务 + 动作实现（删除/移动/PS/导出） | 前端渲染 |
| `xmp.py` | 只读写 `Rating` / `Label` | 其它调色字段 |

## 关键设计决策

### 1. 为什么驱动 DPP4 而不是换工具

Canon 的色彩处理链（Picture Style、镜头校正）只有 DPP4 能 1:1 还原。
代价是 DPP4 没有 CLI，只能 Win32 消息 + 键盘注入驱动——这是全项目最脆弱的一环，
因此隔离在 `dpp.py` + `dpp_bridge.ps1` 两层，UI 变化只影响这两处。

### 2. taper 调度（先多后少）

每提交一批要花 S 秒，这 S 秒里前面的批次还在转。所以后提交的批次必须更小，
才能让最后一批和第一批同时结束。实测 40 张：等分 858 秒 → 递减 570 秒。

### 3. 一次判定

人像/风景分类只在建索引时跑一遍（`indexer.build_index(move_portraits=True)`），
不在 `classify` 阶段单独跑——避免同一张图被模型判两次（结果可能不一致）。

### 4. CPU 指标 ‖ 模型分类 并行

索引一开始就把模型分类丢到后台线程（GPU），主线程同时用多进程算 CPU 指标，
总耗时 ≈ max(CPU, 模型) 而不是相加。

### 5. 宫格批量

9 张拼一张 3×3 图一次请求，单张 1.03s → 0.15s（4 路并行提交）。
每格保持 448px——实测 640/896 会把 Ollama 显存打爆。

## 失败模式

| 现象 | 原因 | 处理 |
|---|---|---|
| `DPP window not found` | DPP 卡在启动 splash | 杀进程重启；`workflow.py doctor` |
| 某批只出一部分 | 选中数量不对 | 该批记 failed，重跑幂等补齐 |
| 分类结果缺失 | Ollama 未启动 | 跳过分类，日志提示 |
| 索引重建后星级丢失 | 无 XMP sidecar | 以 sidecar 为权威，无则保留索引值 |
