# photoshelf —— 本地照片管理台（接口契约）

一个**纯本地**的照片筛选/管理 Web 工具。后端 `serve.py`（Python 标准库 `http.server`，无第三方依赖），
前端 `static/`（原生 JS，**不联网、不用 CDN、不用构建工具**）。

启动：`python serve.py --port 8787`，然后浏览器打开 `http://127.0.0.1:8787/`。

数据来源：`%USERPROFILE%\Pictures\<YYYY_MM_DD>\`
- `jpg导出\*.JPG`（DPP 导出）
- `人像\*.JPG`（被判定为人像、已移过去的）
- `<日期>\*.CR3`（RAW 原件，与 JPG 同名 → 删除/移动时**同时处理这两个文件**）

照片索引缓存：`./state/shelf/<date>/index.json`，缩略图同目录 `thumbs/`、`previews/`。

---

## 1. `GET /api/dates`

```json
{
  "root": "C:\\Users\\yourname\\Pictures",
  "server": "photoshelf 1.0",
  "dates": [
    {
      "date": "2026_11_01",
      "dir": "C:\\Users\\yourname\\Pictures\\2026_11_01",
      "jpg": 156, "cr3": 156,
      "indexed": true,
      "indexed_at": "2026-11-08 17:50:12",
      "total": 156,
      "counts": {"over_subject": 6, "dark": 0, "soft": 9, "burst_alt": 64, "crush": 2},
      "kinds": {"portrait": 0, "landscape": 156, "none": 0},
      "decisions": {"keep": 12, "deleted": 3},
      "faces": {"avg": 78.5}
    }
  ]
}
```

## 2. `GET /api/photos?date=2026_11_01`

```json
{
  "date": "2026_11_01",
  "dir": "C:\\Users\\yourname\\Pictures\\2026_11_01",
  "generated": "2026-11-08 17:50:12",
  "counts": {"over_subject": 6, "crush": 2, "soft": 9, "burst_alt": 64},
  "kinds": {"landscape": 156, "portrait": 0, "none": 0},
  "groups": [
    {"id": 3, "files": ["0E5A3875", "0E5A3876", "0E5A3877"], "best": "0E5A3877",
     "spread": 0.079, "uniform": false}
  ],
  "photos": [
    {
      "id": "0E5A3869",
      "jpg": "jpg导出/0E5A3869.JPG",
      "cr3": "0E5A3869.CR3",
      "thumb": "/thumb/2026_11_01/0E5A3869.jpg",
      "preview": "/preview/2026_11_01/0E5A3869.jpg",
      "kind": "landscape",
      "special": null,
      "metrics": {"y_mean": 110.8, "y_med": 112.0, "white_clip": 0.03, "white_clip_c": 0.01,
                  "black_clip": 0.4, "acut_max": 1.63, "acut_tex": 1.31},
      "flags": ["burst_alt"],
      "group": 3, "best": false, "score": 41.9,
      "face": null,
      "user": {"keep": false, "deleted": false, "rating": 0},
      "exif": {"iso": 100, "fnum": 7.1, "et": 0.0025, "fl": 52, "dt": "2026:11:01 11:37:32"}
    }
  ]
}
```

字段说明：
- `kind`: `"portrait"` | `"landscape"` | `null`
- `special`: `null` | `"star"`（星空/长曝光） | `"timelapse"`（延时序列） | `"bracket"`（包围曝光/HDR 素材） | `"manual"`（人工标记）
- `flags` 可能值：`over_subject`(主体过曝) `over_global`(高光溢出) `dark`(欠曝) `crush`(暗部死黑)
  `soft`(低锐度) `burst_alt`(连拍备选) `dup`(完全重复)
- `group`: 连拍组 id（无则 null）；`best`: 是否组内最优；`score`: 组内 0-100 打分
- `face`: 人像才有，否则 null：
  ```json
  {"n": 1, "eyes_open": true, "expression": "自然", "face_sharp": 0.82,
   "score": 78, "note": "侧脸，表情自然"}
  ```
- `user`: 用户决定，**由前端 POST 回来持久化**；`rated` 为 0-5 星（可选）

## 3. `POST /api/action`

```json
{"date": "2026_11_01", "ids": ["0E5A3869", "0E5A3870"], "action": "keep"}
```

| action | 说明 | 额外参数 |
|---|---|---|
| `keep` | 标记保留（`user.keep=true`） | — |
| `unkeep` | 取消保留 | — |
| `delete` | **连同对应 CR3 一起送进回收站**（可还原），并从索引移除 | — |
| `open_ps` | 用 Photoshop 打开该 JPG（自动探测 PS 路径） | — |
| `open_dpp` | 用 DPP 打开所在文件夹 | — |
| `open_dir` | 资源管理器定位到该文件 | — |
| `move_special` | 把 JPG+CR3 移到 `<日期>\_素材\<子类>\` 并标记 `special` | `"arg": "star|timelapse|bracket|manual"` |
| `rate` | 打星 | `"arg": 0-5` |

返回：
```json
{"ok": true, "action": "delete", "affected": ["0E5A3869"],
 "failed": [{"id": "0E5A3870", "error": "CR3 不存在"}],
 "message": "已删除 1 张（JPG+CR3 进回收站）"}
```

## 4. 索引（异步任务）

`POST /api/index` body `{"date": "2026_11_01", "force": false}` → `{"job_id": "abc123"}`

`GET /api/job?id=abc123` →
```json
{"id": "abc123", "state": "running", "pct": 42.5,
 "stage": "classify", "message": "本地模型分类 66/156", "error": null,
 "started": "2026-11-08 17:50:12", "eta_s": 120}
```
`state`: `queued` | `running` | `done` | `error`；`stage`: `metrics|special|classify|faces|thumbs|done`

## 5. 图片

- `GET /thumb/<date>/<id>.jpg` —— 320px 长边，列表用
- `GET /preview/<date>/<id>.jpg` —— 1600px 长边，点开看大图用（首次访问时按需生成）

## 6. 其它

- `GET /api/health` → `{"ok": true, "version": "1.0"}`
- 所有接口出错时返回 HTTP 4xx/5xx + `{"ok": false, "error": "..."}`
- 静态文件：`/` → `static/index.html`，`/app.js`、`/style.css` 同理

---

## 前端要求（给 `static/`）

- 深色主题（跟现有报告一致：底色 `#141416`，强调色 `#ffc848`，正常绿 `#7ee787`，警告黄 `#e3d341`，错误红 `#ff7b72`）
- 三栏布局：左侧日期列表 / 中间缩略图网格 / 右侧详情（选中单张时展开，可折叠）
- 顶部：筛选芯片（可多选）+ 搜索（文件名）+ 排序（按名/按评分/按问题）+ 索引按钮 + 进度条
- 网格卡片：缩略图 + 角标（`人像/风景`、`★最优/备选`、问题标记）+ 底部小字（评分 / 亮度 / 锐度）
- 支持多选（点击切换，`Shift` 连选），选中后底部浮出操作条：保留 / 取消 / 删除 / 移到素材 / PS / DPP / 文件夹
- 键盘：`←/→` 或 `J/K` 移动光标，`空格` 选中/取消，`K` 保留，`X` 删除，`Enter` 用 PS 打开
- 删除前必须 `confirm()` 二次确认（文案说明：JPG + CR3 一起进回收站，可还原）
- 右侧详情：大图（preview）、EXIF、指标数值、连拍组内其它帧（可点击跳转）、人脸评分
- 空状态 / 加载中 / 错误 都要有提示；所有请求失败要提示到界面上，不能静默
- 纯前端，无 CDN、无框架、无构建；`app.js` 用 `fetch` + 原生 DOM


---

# 增量 v1.1（2026-11-08 晚 · 用户新需求）

## A. 照片新增字段 `bucket`（前端按它分栏，**必须用这个，不要自己算**）

`GET /api/photos?date=` 里每张照片多一个 `bucket`，取值：

| bucket | 含义 | 后端判定优先级（从高到低） |
|---|---|---|
| `delete` | **建议删除**（集中放一起） | 有 `over_subject`/`dark`/`dup`；或连拍备选且组内锐度差 >10%；或人像且 `face.score` < 45 |
| `star` | 星空/长曝光 | 快门 ≥ **8s** |
| `timelapse` | 延时素材 | 同参数连续 ≥8 张且间隔 ≤20s |
| `portrait` | 人像（正常） | `kind=portrait` |
| `landscape` | 风景（正常） | `kind=landscape` |
| `unknown` | **未分类 / 我判不准，留给人工** | 其余（模型判不准、包围曝光素材、人工标记、无数据） |

响应里同时给 `buckets` 计数对象：`{"landscape":120,"portrait":5,"star":0,"timelapse":0,"unknown":8,"delete":23}`。

## B. `DELETE` 粒度（新增 `arg`）

`POST /api/action` 的 `delete` 现在支持 `arg`：

| arg | 行为 |
|---|---|
| `"both"`（默认） | JPG + 同名 CR3 一起进回收站 |
| `"jpg"` | 只删 JPG（CR3 保留） |
| `"raw"` | 只删 CR3（JPG 保留） |

只删一半时，索引里不需要特殊标记（照片仍在，只是少了一种文件）；若两种都没了才从列表移除。
前端请给用户一个三选（分段控件或下拉），默认 `both`；**每个选项的 confirm 文案要写清楚删的是什么**。

## C. DPP 不再需要

前端**去掉 DPP 按钮**（后端接口保留）。用户只用 Photoshop：`open_ps`（JPG）与 `open_ps_raw`（CR3 → Camera Raw）。

## D. 布局要求（这一版的重点）

用户要回到「上一轮 HTML 报告」那种排列，而不是纯网格：

1. **顶部一级分类 tab（带计数）**：`风景` `人像` `星空` `延时` `未分类` `建议删除` —— 直接映射 `bucket`，点了就只显示该桶。
   另保留一排轻量筛选芯片（连拍最优/过曝/低锐度/已保留/人脸≥70 等）作为桶内二次筛选。
2. **主体区左右两栏**：
   - **左栏（主，宽）**：连拍组，一组一个「组块」——组名（第 N 组 · k 张 · 组内锐度差 x%）+ 组内缩略图横排 + `★最优` 高亮；组块内可点选/多选。
   - **右栏（窄）**：**不属于任何连拍组的单张**，紧凑网格。
   - 窄屏（<1200px）两栏上下堆叠。
3. 单张照片如果 `bucket=delete` 就**只出现在「建议删除」tab**，不要在正常分类里重复出现。


---

# 增量 v1.2：星级 ↔ Photoshop / Camera Raw 互通（XMP sidecar）

## 行为变化（无需前端改动）

| 动作 | 现在的副作用 |
|---|---|
| `rate`（打星 0-5） | 同时写 CR3 的 XMP sidecar：`xmp:Rating="N"`（在 ACR/Bridge 里直接可见） |
| `keep` / `unkeep` | 同时写 `xmp:Label="Green"` / 清除该属性 |
| `sync_xmp`（新动作） | 批量把索引里已有的星级+保留标记全量写回 XMP（补历史数据用）。界面入口：操作条 / 详情面板的「同步到 PS」按钮（无选中时置灰，详情按钮只作用于当前帧） |

返回的 `message` 会带 `已写入 XMP：N 张`。

## 安全约定

- **只改 `xmp:Rating` / `xmp:Label` 两个属性，绝不重写整个文件**（用户的 sidecar 里可能有几百个 `crs:*` 调色参数）
- 写入前自动备份到 `<日期>\_xmp备份_<YYYYmmdd_HHMMSS>\`（同批次同文件只备份一次）
- 原子写（`.tmp` → `os.replace`）
- 没有 CR3 的照片（只删了 RAW / 纯 JPG）跳过并在 message 里说明

## 已知冲突

如果在 Camera Raw 里**同时打开着这张图**，ACR 关闭并保存时会用它内存里的状态覆盖 sidecar，把星级冲掉。
建议：先在图库里打星，再进 ACR 修图；或者修完再点一次 `sync_xmp` 补齐。


---

# 增量 v1.3：反向同步（从 PS 读回）

## 新动作 `pull_xmp`

```json
POST /api/action
{"date":"2026_11_01","action":"pull_xmp"}                  // 不带 ids = 整个日期
{"date":"2026_11_01","ids":["0E5A3869"],"action":"pull_xmp"}
```
读取每张 CR3 旁边的 XMP sidecar，把 `xmp:Rating` / `xmp:Label=Green` 写回索引的 `user.rating` / `user.keep`，
并打上来源标记 `user.rating_src = "xmp"` / `user.keep_src = "xmp"`。

返回：`{"ok":true,"message":"从 XMP 读回 10 张（有 sidecar 1 张，星级/保留有变化 1 张）"}`

## 合并策略（索引重建时）

| 情况 | 结果 |
|---|---|
| sidecar 里有 `Rating` | **以 XMP 为准**（你在 ACR/Bridge 里打的星会盖过索引里的值） |
| sidecar 里没有 Rating | 保留索引里原有的星级 |
| sidecar 有 `Label=Green` | `keep=true` |
| 没有 sidecar | 完全保留旧索引的 `user`（不会再因为重建索引丢掉打星/保留） |

`user.rating_src = "xmp"` 表示这个星级最后是在 PS 侧定的，前端会显示「来自 PS」。

## 命令行

```bat
python photoshelf\xmp_sync.py 2026_11_01 --pull     # 只读回，不写 sidecar
python photoshelf\xmp_sync.py 2026_11_01            # 正向：把索引里的星级写进 sidecar
```

---

# 增量 v1.4：修图目录自动识别 + 5★ 批量送 PS（2026-11-08 晚）

## A. `GET /api/retouch` 的 `dirs` 现在会自动识别

不再必须手动勾选。判定顺序：

1. `state/shelf/<date>/retouch.json` 里有手动勾选 → 用手动的（`dir_source="manual"`）
2. 否则自动探测日期根下这些**约定名**的目录，存在就用：`修图` `精修` `ACR导出` `修图导出`
3. 都没有 → `dirs: []`（`dir_source="none"`）

响应新增 `dir_source`：`manual` | `auto` | `none`。
**影响**：`workflow.py` 的 cleanup 阶段现在可以全自动跑，不需要先在界面上勾选。

## B. 新动作 `ps_five_star` —— 一键把 5 星 CR3 全丢进 Photoshop/ACR

```json
POST /api/action
{"date":"2026_11_01", "action":"ps_five_star"}            // 整个日期（不带 ids）
{"date":"2026_11_01", "ids":["0E5A3869"], "action":"ps_five_star"}  // 只在选中里挑
```

- 依据索引里的 `user.rating >= 5`（可传 `arg` 改阈值，如 `"arg": 4`）
- 逐个用 Photoshop 打开对应 CR3（PS 2024 会自动进 Camera Raw）
- **一次最多开 12 个**（防止 PS 假死），超出部分在 message 里说明，再点一次继续
- 没有 5 星时返回提示而不是报错：`没有 5 星的照片：先在卡片右下角点第 5 颗星，再点这个按钮`
- 前端入口：底部操作条 **「5★ → PS 批量」**（日期级动作，不需要选中；有选中就只在选中里挑）

## C. 新增命令 `open_ps_raw` 保持原样

单个打开仍走「PS 修图 RAW」（`open_ps_raw`），新动作只是批量版。

---

# 增量 v1.5：索引内部的性能优化（不影响接口形状）

`build_index(date, force=False, progress=None, move_portraits=False)`

| 变化 | 说明 |
|---|---|
| **分类只跑一遍** | 索引内部完成人像/风景分类（宫格 9 张批量，≈0.30s/张）。`move_portraits=True` 时，判为人像的 JPG 当场移到 `人像\\` 并把该行 `jpg`/`path`/`folder` 同步改成新路径（`GET /api/photos` 拿到的就是正确路径） |
| **CPU 指标 ‖ 模型分类 并行** | 分类在后台线程跑，主线程同时用进程池算指标；实测 156 张 62.9s → 51.8s。`PHOTOSHELF_NO_OVERLAP=1` 可退回串行 |
| **指标进程数可限制** | `PHOTOSHELF_METRICS_WORKERS=N`（默认用 CPU 核数） |
| **人脸评分宫格批量** | 9 张人像拼一张图一次评完；`PHOTOSHELF_FACE_SINGLE=1` 退回逐张 |
| 索引返回值新增 | `moved_portraits: [...]`、`timing: {classify_s, face_batch, overlap}` |

**注意 `/api/index`（界面「索引本日期」）默认 `move_portraits=False`** —— 手动索引**不会**移动任何文件；
只有 `workflow.py run --stages index` 才会顺便移人像。

---

# 增量 v1.6：宫格并行提交（分类再快 2.2 倍）

`classify.classify_batch` 现在用线程池**同时提交 4 个宫格请求**（`PHOTOSHELF_GRID_WORKERS`，默认 4）。

| 场景 | 之前 | 现在 |
|---|---|---|
| 156 张分类 | 53.5s（顺序提交） | **24s（0.15s/张）** |
| 156 张完整索引（指标+分类+人脸+缩略图） | 50.9s | **31.1s** |

原因：客户端「解码 45MP + 拼宫格」是 CPU 活，顺序提交时 GPU 有等待空档；并行提交让这段 CPU 活与别的宫格的推理重叠。
**与 Ollama 的 `NUM_PARALLEL` 无关**（实测加到 2 槽无收益，见 SKILL.md「UMA 统一内存」一节）。

---

# 增量 v1.7：外部工具注册表 + SpektraLab 胶片冲印（2026-11-09）

## 新接口

| 接口 | 说明 |
|---|---|
| `GET /api/tools` | 返回 `tools.json` 注册的外部工具（含 `available` 判断 exe 是否存在） |
| `GET /api/film/stocks` | SpektraLab 可用胶片/相纸：`{available, films:[{id,name,type}], papers:[...]}` |

## 新动作（POST /api/action）

### `run_tool`  — 启动注册表里的外部工具
```json
{"date":"2026_11_01","ids":["0E5A3869","0E5A3870"],"action":"run_tool","arg":"sequator"}
{"date":"...","ids":["..."],"action":"run_tool","arg":{"id":"sequator","dry":true}}   // dry=只回命令行
```
- `scope=single` 只传第一张；`multi` 传全部；`clipboard=true` 会把路径复制到剪贴板
- 返回 `message`；dry 模式返回 `DRY 将执行：[...]`

### `film_render` — SpektraLab 无头批量冲印
```json
{"date":"2026_11_01","ids":["0E5A3869"],"action":"film_render",
 "arg":{"film":"kodak_portra_400","paper":"kodak_portra_endura","long_edge":2400,"quality":92,
        "out_name":"胶片","prefer_cr3":false}}
```
- 无 `ids` = 整个日期
- 立即返回 `{job: "<id>", message}`，用 `GET /api/job?id=<id>` 轮询（`state`: queued/running/done/error，`pct`、`message`、`out_dir`、`ok_count`）
- 输出：`<日期>/<out_name>/<原文件名>_film.jpg`；**原图不动**

## 前端

- 操作条动态按钮（来自 `/api/tools`）：`data-act="tool:<id>"`
- 顶栏「胶片冲印」→ 弹窗：胶片/相纸/长边/质量/输出目录 → 提交后台作业并轮询进度

---

# 增量 v1.8：分类判据 + 人像打分（2026-11-22）

## 分类（indexer → classify）

- 宫格提示词改为四类代码：`A`=人物是主角（含背影/剪影/占画面 1/3 高度以上）、`B`=人物很小、`C`=人群且都很小、`D`=无人物
- 只有 `A` 记为 `kind="portrait"`，`B/C/D` 记为 `kind="landscape"`
- 缩略图送模型前：`_autolight()` 对暗图（均值 <70）自动提亮（`PHOTOSHELF_DARK_MEAN` 可调）
- 判成 `B` 或暗图 → **单张复检**，两次结果取并集（`reason` 形如 `gridB+single`）
- `PHOTOSHELF_CLS_LEGACY=1` 可回退旧提示词

## 打分（indexer）

新增字段：
| 字段 | 含义 |
|---|---|
| `score` | 总分：单张=绝对质量分；人像再与人脸分加权并扣硬伤 |
| `score_abs` | true 表示这张是单张（无连拍组）用绝对分 |
| `score_face` | 人脸加权后的分（仅人像） |
| `face_penalty` | 扣掉的分值（闭眼 18 / 表情崩 15 / 无脸 12 / 脸虚 8） |

新增 flags：`eyes_closed` / `no_face` / `face_soft` / `expression_bad`（前端 `FLAG_META` 已配文案与 `.w-face` 样式）
`del_suggest`：人脸分 <45，或（闭眼/表情崩 且 人脸分 <60）
