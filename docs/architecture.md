# Architecture · canon-photo-workflow

## Overview

```
                    ┌─────────────────────────────────────────┐
  Pictures\<date>\  │            scripts/workflow.py          │
   ├─ *.CR3 ────────▶│  plan / run / serve / status / doctor    │
   ├─ videos         └────────────┬────────────────────────────┘
   └─ other files                 │
                    ┌─────────────┼─────────────┬──────────────┐
                    ▼             ▼             ▼              ▼
              importer.py   batch_export_    classify.py     qa.py
             (scan/split)   inplace.py       (Ollama vision) (CPU metrics)
                              │ dpp.py                       │
                              │ dppctl.py                    │
                              │ dpp_bridge.ps1 (Win32/UIA)   │
                              ▼                              ▼
                        jpg导出\*.JPG  ──────▶  indexer.py (single pass)
                                                     │
                                            state/shelf/<date>/index.json
                                                     │
                                                     ▼
                                             photoshelf/serve.py
                                             (local HTTP, no framework)
                                                     │
                                                     ▼
                                             browser review shelf
                                             star / delete / hand to PS
                                                     │
                                                     ▼
                                              xmp.py / xmp_sync.py
                                              (Rating ↔ ACR)
```

## Module responsibilities

| Module | Owns | Does not own |
|---|---|---|
| `workflow.py` | Entry point, stage orchestration, confirmation gate, time estimate | Implementation details |
| `importer.py` | Scan date folder, split videos, invoke classification | DPP operations |
| `batch_export_inplace.py` | Batching, taper scheduling, concurrent submit, progress polling | Window-level details |
| `dpp.py` | DPP4 window / view / folder navigation / batch dialog | Business orchestration |
| `dpp_bridge.ps1` | Win32/UIA primitives (PowerShell 5.1, zero dependencies) | Decisions |
| `classify.py` | Grid composition, parallel submit, result merge | Face scoring |
| `qa.py` | Exposure/sharpness/fingerprint/burst grouping/ranking | Model calls |
| `indexer.py` | Single pass: material detection, grouping, classification, faces, thumbnails | File-move policy |
| `serve.py` | HTTP service + actions (delete/move/PS/export) | Frontend rendering |
| `xmp.py` | Read/write `Rating` / `Label` only | Other adjustment fields |

## Key design decisions

### 1. Why drive DPP4 instead of switching tools

Canon's colour pipeline (Picture Style, lens correction) can only be reproduced 1:1 by
DPP4. The cost: DPP4 has no CLI, so it must be driven with Win32 messages + keyboard
injection — the most fragile part of the project, therefore isolated in `dpp.py` +
`dpp_bridge.ps1`. A UI change only affects those two files.

### 2. Taper scheduling (big first, small last)

Each batch submission costs S seconds, during which earlier batches are still converting.
Later batches must therefore be smaller so the last batch finishes at the same time as
the first. Measured on 40 photos: equal batching 858 s → tapered **570 s**.

### 3. Single judgement pass

Portrait/landscape classification runs only once, while building the index
(`indexer.build_index(move_portraits=True)`). It is not run again in the `classify` stage —
avoiding the same photo being judged twice (possibly inconsistently).

### 4. CPU metrics ‖ model classification in parallel

Index building starts model classification on a background thread (GPU) and computes CPU
metrics with a process pool on the main thread. Total time ≈ max(CPU, model) instead of sum.

### 5. Grid batching

Nine photos are stitched into one 3×3 image per request: 1.03 s → 0.15 s per photo (4
parallel submissions). Keep tiles at 448 px — 640/896 was measured to crash Ollama (VRAM).

## Failure modes

| Symptom | Cause | Handling |
|---|---|---|
| `DPP window not found` | DPP stuck on the splash screen | Kill and restart; `workflow.py doctor` |
| Batch produced partially | Wrong selection count | Mark batch failed; rerun is idempotent |
| Classification missing | Ollama not running | Skip classification, log a warning |
| Stars lost after reindex | No XMP sidecar | Sidecar is authoritative; keep index value otherwise |
