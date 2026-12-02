# Changelog

All notable changes to this project are documented here.

## [1.0.0] - 2026-12-02

Initial open-source release.

### Added
- Unified CLI: `plan` / `run` / `serve` / `status` / `doctor` / `offline`
- DPP4 batch export driver with taper scheduling and concurrent batches
- Local vision classification (Ollama, 9-tile grid, parallel submission)
- CPU quality screening and burst-frame ranking (`qa.py`)
- Local web review shelf (`photoshelf`) with star rating, deletion, PS handoff
- XMP sidecar two-way sync (`xmp:Rating` / `xmp:Label` only)
- Optional SpektraLab headless film rendering
- Safe cleanup: only temporary JPGs overridden by retouched exports go to recycle bin
- Environment-variable configuration (`PHOTOWF_PICTURES`, `PHOTOWF_VIDEOS`, ...)
