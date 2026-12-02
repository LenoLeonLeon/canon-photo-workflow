# photoshelf — local photo review API contract

Base: `http://127.0.0.1:<port>` (default 8787). All responses are JSON unless stated.
The frontend in `static/` is the reference client; this file is the contract it relies on.

---

## 1. `GET /api/dates`

Lists date folders and their index status.

```json
{
  "root": "C:\\Users\\<you>\\Pictures",
  "server": "photoshelf 1.0",
  "dates": [
    {
      "date": "2026_11_24",
      "dir": "C:\\Users\\<you>\\Pictures\\2026_11_24",
      "jpg": 90, "cr3": 90, "total": 90,
      "indexed": true,
      "indexed_at": "2026-11-30 01:57:21",
      "counts": {"dark": 2, "over_subject": 1, "crush": 1},
      "buckets": {"landscape": 75, "portrait": 1, "star": 0, "timelapse": 0, "unknown": 0}
    }
  ]
}
```

- `jpg` / `cr3` count `jpg导出/` + `人像/` and the date folder root.
- `buckets` is computed from the index, not from filenames.

## 2. `GET /api/photos?date=YYYY_MM_DD`

Returns the cached index for one date (no recomputation).

```json
{
  "date": "2026_11_24",
  "dir": "C:\\Users\\<you>\\Pictures\\2026_11_24",
  "photos": [
    {
      "id": 0,
      "jpg": "jpg导出/IMG_0001.JPG",
      "cr3": "IMG_0001.CR3",
      "bucket": "landscape",
      "metrics": {"mean_y": 97.3, "acut_max": 1.8, "high_clip": 0.004},
      "group": 1,
      "user": {"rating": 0, "keep": false, "rating_src": "xmp"},
      "face": null,
      "special": null,
      "del_suggest": false
    }
  ],
  "groups": [{"id": 1, "members": [0, 1], "best": 0, "spread": 0.016}]
}
```

`bucket` is authoritative for the top tabs: `landscape|portrait|star|timelapse|unknown`.
Do not recompute it on the client.

## 3. `POST /api/action`

Single action endpoint. Body always includes `action`; destructive actions require
`confirm: true` (the server rejects without it).

| action | payload | effect |
|---|---|---|
| `keep` | `{id, on}` | toggle keep flag (index only) |
| `rate` | `{id, stars}` | set 0–5 stars, writes XMP sidecar |
| `delete` | `{ids, arg, confirm}` | `arg` = `both` / `jpg_only` / `raw_only` → recycle bin |
| `move_special` | `{ids, category, confirm}` | move to `_素材/<category>/` |
| `open_ps` | `{id}` | open CR3 in Photoshop (Camera Raw) |
| `open_jpg` | `{id}` | open the JPEG |
| `open_folder` | `{id}` | reveal in Explorer |
| `sync_xmp` | `{date}` | push ratings/keep flags to sidecars |
| `pull_xmp` | `{date}` | read ratings back from sidecars |
| `index` | `{date, force}` | build/rebuild index (async) |
| `ps_five_star` | `{date}` | send all 5★ CR3 files to Photoshop |
| `run_tool` | `{tool, ids}` | launch a tool from `tools.json` |
| `film_render` | `{film, paper, long_edge, quality, out_name}` | SpektraLab render (async job) |

## 4. Index (async)

`POST /api/action {"action":"index","date":"..."}` starts a background job.

`GET /api/job?id=<id>` → `{state: "running|done|error", progress: 0..100, message, result}`

Progress values are coarse (metrics / classify / faces / thumbs / done) and are also
written to `photoshelf/_serve.log`.

## 5. Images

| path | returns |
|---|---|
| `GET /thumb?id=<id>` | 320 px JPEG thumbnail |
| `GET /preview?id=<id>` | full-resolution JPEG (for the detail panel) |

The server resolves `dir + photo.jpg` on the fly; the index only stores relative paths.

## 6. Others

| path | purpose |
|---|---|
| `GET /api/tools` | external tool registry (renders buttons) |
| `GET /api/film/stocks` | SpektraLab film / paper inventory |
| `GET /api/retouch` | detected retouch-export directories |
| `GET /preview-window` | secondary-screen preview page (`?preview=1`) |

---

## Increments (append-only history)

### v1.1 · `bucket` field + delete granularity

- New `bucket` per photo (client renders tabs from it).
- `delete` gained `arg`: `both` / `jpg_only` / `raw_only`.

### v1.2 · XMP two-way sync

- `rate` writes `xmp:Rating`, `sync_xmp` writes `xmp:Label=Green` for keep flags.
- Only `Rating` and `Label` are touched; all `crs:*` keys are preserved byte-for-byte.
- Sidecar is backed up to `<date>\_xmp备份_<time>\` before writing.

### v1.3 · Reverse sync

- `pull_xmp` reads ratings from sidecars back into the index.
- Merge rule: sidecar wins when it has `Rating` (`user.rating_src="xmp"`), otherwise the
  index value is kept — rebuilding the index no longer wipes stars.

### v1.4 · Retouch directory auto-detection + 5★ batch

- `GET /api/retouch` `dirs` is detected automatically.
- New action `ps_five_star`: all 5★ CR3 → Photoshop/ACR in one click.

### v1.5–v1.6 · Performance (no API shape change)

- CPU metrics and model classification run in parallel during indexing.
- Grid submissions are parallelized (4 in flight): 156 photos in ~24 s.

### v1.7 · Tool registry + film rendering

- `photoshelf/tools.json` — one line of JSON adds a button.
  Fields: `id, name, exe, scope(single|multi|folder), args[{file}/{files}/{folder}], clipboard, hint`
- SpektraLab headless engine: `GET /api/film/stocks`, action `film_render` (background job).

---

## Frontend requirements (`static/`)

- No CDN, no build step, plain ES modules.
- All destructive UI must also send `confirm: true`; the server enforces it regardless.
- Poll `/api/job` while an index or film job is running; stop polling when hidden.
