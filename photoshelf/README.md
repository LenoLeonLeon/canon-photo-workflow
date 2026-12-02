# photoshelf — local photo review shelf

A small local website for culling a shoot: browse by date, check quality flags, pick the
best frame from each burst, star keepers, and send them to Photoshop. Everything runs on
your machine; nothing leaves it.

## Start

```bash
python serve.py --port 8787        # then open http://127.0.0.1:8787/
```

or double-click `start.bat` (auto-detects Python; opens the browser if `--open` is passed).

## First use: build the index

Every date needs an index before it can be reviewed. The index computes exposure and
sharpness metrics, groups bursts, classifies portrait/landscape with the local vision
model, scores faces, and generates thumbnails.

- From the CLI: `python ../scripts/workflow.py run --date <date> --stages index --yes`
- From the page: open the date and click **Index this date** (read-only with respect to
  your files — it does not move anything).

156 × 45 MP photos take about 70–85 s. The result is cached in
`state/shelf/<date>/index.json`; reopening is instant unless you force a rebuild.

## Top-level buckets

The six tabs map to the `bucket` field:

`landscape` · `portrait` · `star` · `timelapse` · `unknown` · `delete suggested`

- **unknown** = the model could not decide, bracketing material, or a portrait without a
  clear face — left for you.
- **delete suggested** is an orthogonal flag (`del_suggest`): overexposed subject,
  crushed shadows, exact duplicate, or a burst frame >10% softer than the group's best.
  Such photos still appear in their normal bucket with a red badge.

## Interface

- Left column: burst groups (`Group N · k photos · sharpness spread · ★ best`).
- Right column: single frames.
- Below 1200 px wide the two columns stack vertically.

## What you can do

| Action | Result |
|---|---|
| Keep / unkeep / rate | Index only, no file changes |
| Delete | Choose JPG+RAW / JPG only / RAW only — all go to the recycle bin |
| Clean temporary JPGs | Compare against a retouch-export folder, recycle only overridden ones |
| Move to material | JPG+CR3 → `<date>\_素材\<category>\` |
| Open RAW in PS | Opens CR3 in Camera Raw |
| Sync to PS / Pull from PS | Write or read star ratings through XMP sidecars |
| Cast to second screen | `⧉` opens a preview window synced via BroadcastChannel |
| Film rendering | Pick a film stock and render through SpektraLab |

## Thresholds

All thresholds live in `CFG` at the top of `scripts/qa.py` and can be overridden per run
with `--cfg-set name=value`.

| Category | Rule |
|---|---|
| Subject overexposure | centre 60% area with luma Y ≥ 250 ≥ 3% |
| Highlight clipping | whole image Y ≥ 250 ≥ 8% (usually sky/water — informational) |
| Underexposure | p99 luma < 160 and mean Y ≤ 60, or black ≥ 20% |
| Low sharpness | `acut_max < 1.15`, or < 88% of the burst's best |
| Burst | EXIF time diff ≤ 8 s and dHash Hamming ≤ 20 |
| Exact duplicate | identical file sha1 |

## File locations

| What | Where |
|---|---|
| Index and thumbnails | `state/shelf/<date>/` |
| Photos | `%USERPROFILE%\Pictures\<date>\{jpg导出,人像}\*.JPG` + `<date>\*.CR3` |
| XMP backups | `<date>\_xmp备份_<time>\` |
| Server log | `photoshelf/_serve.log` |

## Cleaning temporary JPGs (end of workflow)

After you have retouched and exported from ACR/PS into your own folder, point the cleaner
at that folder. It compares filenames against `jpg导出/` and recycles only the temporary
JPGs that were overridden. CR3 files and retouched exports are never touched.

## XMP two-way sync

- Shelf → PS: rating/keep writes `xmp:Rating` and `xmp:Label=Green` into the CR3 sidecar.
- PS → shelf: **Pull from PS** reads ratings back; rebuild keeps existing values when no
  sidecar exists.

Verified with Camera Raw 18.2.2: `Rating=4` shows four stars in the filmstrip, and all
`crs:*` adjustment keys survive the write untouched.

## Known limitations

1. Indices are per date; there is no cross-date search.
2. Face scoring is capped at 60 portraits per date.
3. `pythonw` runs without a console — if the page does not answer, check `_serve.log`.
4. The film renderer needs SpektraLab installed; the button is hidden otherwise.
5. Deleting is reversible only through the Windows recycle bin.
