# Canon Photo Workflow

**[中文版](README.zh-CN.md)** · English

> Turn "I shot some photos today" into "open a web page and start culling" — no manual clicking in between.
> Windows · Python · Canon DPP4 automation · local vision model · zero cloud API

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) [![CI](https://github.com/LenoLeonLeon/canon-photo-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/LenoLeonLeon/canon-photo-workflow/actions/workflows/ci.yml)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)]()
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)]()

---

<!-- TOC -->
<details open>
<summary><b>Table of Contents</b></summary>

- [The problem](#the-problem)
- [Highlights](#highlights)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Measured numbers](#measured-numbers)
- [Known limitations](#known-limitations)

</details>
<!-- /TOC -->

## The problem

After a shoot you come home with dozens to hundreds of CR3 files in one folder. The mechanical work is:

1. Move videos out
2. Export JPEGs with DPP4 (one by one, or batch by batch)
3. Separate portraits from landscapes
4. Check exposure / focus / closed eyes, pick the best frame from each burst
5. Star the keepers and hand them to Photoshop / Camera Raw

This project automates steps 1–4 and produces a **local web review shelf**. You only do step 5.

![Review shelf](docs/images/review-shelf.png)

**Everything runs locally.** The only AI involved is a local vision model on Ollama (default `qwen3.6:35b`). Your photos never leave the machine.

---

## Highlights

| Capability | How | Note |
|---|---|---|
| **DPP4 automation** | Win32 window messages + keyboard injection | DPP4 has no CLI; this drives its "batch settings" dialog directly. Cursor is never stolen |
| **Taper scheduling** | Bigger batches submitted first | Last batch and first batch finish together; measured 33% faster than equal batching |
| **Concurrent batches** | Submit without waiting | ~6.7 cores per batch; 3–4 concurrent saturates 22 cores |
| **Local classification** | Ollama, 9-tile grid | 0.15 s/photo; "portrait" = subject occupies a significant part of the frame (backs and silhouettes count) |
| **Quality screening** | Pure CPU (numpy/Pillow) | Overexposure / crushed shadows / low sharpness / burst ranking |
| **Face scoring** | Local vision, batched | face count, eyes open, expression, face sharpness, composite score |
| **XMP two-way sync** | Only `xmp:Rating` / `xmp:Label` | Stars set in Camera Raw come back, stars set in the shelf appear in ACR |
| **Film emulation** | SpektraLab headless engine (optional) | 27 films / 7 papers |
| **Safe cleanup** | Only temporary JPEGs replaced by retouched exports | Goes to recycle bin; CR3 and retouched files are never touched |

---

## Requirements

| Item | Requirement | Required |
|---|---|---|
| OS | Windows 10 / 11 | ✅ |
| Python | 3.10+ with Pillow, numpy | ✅ |
| Canon DPP4 | `C:\Program Files\Canon\Digital Photo Professional 4\Dpp4.exe` | ✅ (RAW conversion) |
| Ollama | local service `127.0.0.1:11434` with a vision model | Optional (skip classification if absent) |
| SpektraLab | `spektralab-host.exe` | Optional |
| Photoshop | 2024+ / Camera Raw 18+ | Optional |

---

## Quick start

```powershell
git clone https://github.com/LenoLeonLeon/canon-photo-workflow.git
cd canon-photo-workflow
pip install pillow numpy

# Put your files into a date folder: %USERPROFILE%\Pictures\2026_11_26\*.CR3

python scripts/workflow.py plan          # read-only plan
python scripts/workflow.py run --yes     # videos + export + classify + index
python scripts/workflow.py serve --open  # start the review shelf
```

Directory convention (read-only for the scripts):

```
%USERPROFILE%\Pictures\<YYYY_MM_DD>\
    ├── *.CR3                 originals
    ├── jpg导出\              generated JPEGs
    ├── 人像\                 portraits moved here
    └── _素材\<category>\     star trails / timelapse / bracketing material
%USERPROFILE%\Videos\<YYYY_MM_DD>\   videos moved here
```

Only folders matching `^\d{4}_\d{2}_\d{2}$` are touched.

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PHOTOWF_PICTURES` | `%USERPROFILE%\Pictures` | Photo root |
| `PHOTOWF_VIDEOS` | `%USERPROFILE%\Videos` | Video destination |
| `PHOTOSHELF_CLASSIFY_MODEL` | `qwen3.6:35b` | Ollama model for classification |
| `PHOTOSHELF_FACE_MODEL` | same | Model for face scoring |
| `PHOTOSHELF_GRID_WORKERS` | `4` | Parallel grid submissions |
| `PHOTOSHELF_TILE` | `448` | Pixels per grid tile (do not increase, VRAM) |
| `PHOTOWF_NODE` / `PHOTOWF_EGO_MJS` | auto-detect | Browser launcher (optional) |

---

## Measured numbers

Canon R5 Mark II 45 MP, Ryzen AI MAX+ 395 (UMA 64 GB):

| Stage | Speed | 156 photos |
|---|---|---|
| Video split | same-disk move | seconds |
| RAW → JPEG | 40–60 s each (6.7 cores/batch) | 25–40 min |
| Portrait classification | 0.15 s each (parallel grid) | ~25 s |
| Index building | ~2 s each (incl. face scoring) | 70–85 s |

Taper scheduling: 40 photos, equal batching 858 s → tapered **570 s** (33% faster).

---

## Known limitations

1. **DPP4 has no CLI** — this drives it via Win32 messages. A DPP4 UI change may break `dpp.py`.
2. **DPP4 is single-instance** — the script kills any running instance and relaunches on the target folder. Don't touch the DPP window during conversion.
3. **Export is CPU-hungry** (6–22 cores). Avoid heavy work in parallel.
4. **Classification needs Ollama**; skipped silently if unavailable.
5. **Keep grid tiles ≤ 448 px** — 640/896 crashes Ollama (VRAM).
6. **Face scoring capped at 60 photos per date.**
7. **Windows only** for the DPP automation part.

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=LenoLeonLeon/canon-photo-workflow&type=Date)](https://star-history.com/#LenoLeonLeon/canon-photo-workflow&Date)

## License

[MIT](LICENSE)
