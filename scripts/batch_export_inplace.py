# -*- coding: utf-8 -*-
"""20-per-batch concurrent RAW->JPG export, working directly on the real date folder.

Proven recipe (2026-11-08):
  1. launch DPP on the date folder (kills any previous instance)
  2. create _b1.._bN subfolders with HARD LINKS (20 CR3 each, no extra disk)
  3. switch DPP folder by keyboard: click the tree's *currently selected row* to focus,
     then Up/Down.  (synthetic clicks elsewhere reset the selection -> oscillation)
  4. Ctrl+A selects exactly the 20 files of that batch, 保存 -> 批量设置 -> 确定
  5. submit the next batch immediately WITHOUT waiting -> DPP runs batches concurrently
     (measured: 1 batch = 6.7 cores, 3-4 batches queued = 22.4 cores of 32)
  6. wait by file-count stability, move JPGs of each batch, delete the _bN folders

Usage:  python batch_export_inplace.py "%USERPROFILE%\\Pictures\\2026_08_19" [--quality 8] [--batch 20]
"""
import argparse, glob, json, os, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dpp
from dppctl import call

STAGE = os.path.join(tempfile.gettempdir(), 'photowf')

# Concurrency: the user's rule is "however many batches fit, run them all at once".
# MEM_PER_BATCH_GB is only a guess at what one 20-file batch of 45MP CR3 needs in a
# single Dpp4Batch process; the real DPP working set is measured at run time (see run()).
MEM_PER_BATCH_GB = 3.0
BATCH_MIN_GB = 5.0


def FREE_MEM_GB():
    try:
        import ctypes

        class MEMSTATUS(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        st = MEMSTATUS()
        st.dwLength = ctypes.sizeof(MEMSTATUS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return st.ullAvailPhys / (1024.0 ** 3)
    except Exception:
        return None


def log(*a):
    print('[%s]' % time.strftime('%H:%M:%S'), *a, flush=True)


# ---------- tree navigation (the only reliable way to switch folders) ----------
def tree_hwnd():
    w = dpp.main_win()
    return next((c['hwnd'] for c in dpp.children(w['hwnd']) if 'SysTreeView32' in c['cls']), None)


def selected_row_y():
    """find the y (window-relative) of the highlighted tree row via a screenshot"""
    from PIL import Image
    w = dpp.main_win()
    shot = os.path.join(STAGE, 'tree.png')
    os.makedirs(STAGE, exist_ok=True)
    call('shot', hwnd=w['hwnd'], path=shot)
    im = Image.open(shot).convert('RGB')
    px = im.load()
    W, H = im.size
    rows = []
    for y in range(200, min(H, 1020)):
        cnt = 0
        for x in range(200, min(W, 420)):
            r, g, b = px[x, y]
            if b > 110 and b - r > 35 and b - g > 10:   # DPP selection blue
                cnt += 1
        if cnt > 60:
            rows.append(y)
    if not rows:
        return None
    return (rows[0] + rows[-1]) // 2


def focus_tree():
    w = dpp.main_win()
    call('force', hwnd=w['hwnd']); time.sleep(0.2)
    y = selected_row_y()
    if y is None:
        y = 743          # fallback: first sub-folder row measured on a 1707x1059 window
    call('clickpoint', x=w['rect'][0] + 240, y=w['rect'][1] + y)
    time.sleep(0.5)


def cur_name():
    return os.path.basename(dpp.current_folder() or '')


def go_to(name, order, tries=24):
    for _ in range(tries):
        c = cur_name()
        if c == name:
            return True
        if c not in order or name not in order:
            return False
        focus_tree()
        call('keys', text='{DOWN}' if order.index(c) < order.index(name) else '{UP}')
        time.sleep(1.6)
    return cur_name() == name


# ---------- dialog ----------
def dismiss_warnings():
    for _ in range(3):
        hits = [w for w in dpp.visible_windows() if w['title'] == 'Digital Photo Professional 4']
        if not hits:
            return
        for w in hits:
            b = dpp.by_text(w['hwnd'], '确定', 'Button')
            if b:
                call('clickhwnd', hwnd=b['hwnd']); time.sleep(0.8)


def plan_batches(n_images, max_batch=20, schedule='taper', submit_s=32.5, per_img_s=19.0,
                 n_batches=0):
    """把 n_images 切成每批张数列表。

    equal : 老做法，每批一样多（最后一批可能不满）。
    taper : 后提交的批次更小 —— 因为每提交一批都要花 submit_s 秒，
            先提交的批次先开始转；让后面的批次更小，它们才能在几乎同一时刻结束，
            避免「最后一组刚开头、其他组已干完一半」的空转尾巴（用户 2026-11-22 要求）。
    """
    if n_images <= 0:
        return []
    if schedule == 'batches' and n_batches > 0:
        # 固定批数、尽量均分：批数少 = 提交开销小（实测单批提交 32s，批越多越吃亏），
        # 但批数少于 3~4 时 DPP 的核数用不满（单批只吃 6.7 核 / 32）。
        base = n_images // n_batches
        rem = n_images % n_batches
        return [base + (1 if i < rem else 0) for i in range(n_batches) if base + (1 if i < rem else 0) > 0]
    if schedule != 'taper':
        out = [max_batch] * (n_images // max_batch)
        if n_images % max_batch:
            out.append(n_images % max_batch)
        return out

    best = None
    for N in range(1, min(30, n_images) + 1):
        T = (n_images * per_img_s + submit_s * N * (N - 1) / 2.0) / N     # 预计总时长
        sizes = []
        for i in range(N):
            k = int(round((T - i * submit_s) / per_img_s))
            sizes.append(max(1, min(max_batch, k)))
        if sum(sizes) >= n_images:
            if best is None or T < best[0]:
                best = (T, sizes)
    if not best:
        out = [max_batch] * (n_images // max_batch)
        if n_images % max_batch:
            out.append(n_images % max_batch)
        return out
    T, sizes = best
    # 把误差摊回（多出来的从后面删，少的补到第一批）；每批至少 2 张 ——
    # 实测只有 1 张时 DPP 弹「转换并保存」而不是「批量设置」，提交会失败
    MIN_BATCH = 2
    diff = sum(sizes) - n_images
    i = len(sizes) - 1
    while diff > 0 and i >= 0:
        take = min(sizes[i] - MIN_BATCH, diff)
        sizes[i] -= take
        diff -= take
        i -= 1
    i = 0
    while diff < 0 and i < len(sizes):
        add = min(max_batch - sizes[i], -diff)
        sizes[i] += add
        diff += add
        i += 1
    sizes = [k for k in sizes if k > 0]
    # 仍有 1 张的尾巴 → 并入最后一并
    if len(sizes) >= 2 and sizes[-1] < MIN_BATCH:
        sizes[-2] += sizes[-1]
        sizes = sizes[:-1]
    return sizes


def submit_selection(quality):
    """Ctrl+A in the current folder, open 批量设置, set quality, OK (no wait)"""
    w = dpp.main_win()
    wx, wy = w['rect'][0], w['rect'][1]
    dismiss_warnings(); dpp.cancel_save_dialog(); time.sleep(0.5)
    call('clickpoint', x=wx + 470, y=wy + 330); time.sleep(0.9)
    call('force', hwnd=dpp.main_win()['hwnd']); time.sleep(0.25)
    call('keys', text='^a'); time.sleep(1.6)
    d = dpp.batch_dialog(timeout=20)
    if d['title'] != '批量设置':
        dpp.cancel_save_dialog()
        raise RuntimeError('expected 批量设置, got %s (only 1 file selected?)' % d['title'])
    H = d['hwnd']
    kids = dpp.children(H)
    tb = [c for c in kids if 'trackbar' in c['cls'].lower()]
    if tb:
        call('track', hwnd=tb[0]['hwnd'], pos=quality); time.sleep(0.25)
    cn = dpp.by_text(H, '当前文件名', 'BUTTON')
    if cn:
        call('clickhwnd', hwnd=cn['hwnd']); time.sleep(0.15)
    okb = dpp.by_text(H, '确定', 'BUTTON')
    if not okb:
        dpp.cancel_save_dialog()
        raise RuntimeError('确定 button missing')
    call('clickhwnd', hwnd=okb['hwnd'])
    time.sleep(1.0)


# ---------- main ----------
def produced(d):
    return {os.path.splitext(f)[0].upper() for f in os.listdir(d) if f.upper().endswith('.JPG')} if os.path.isdir(d) else set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('date_dir')
    ap.add_argument('--batch', type=int, default=20, help='单批最多张数（taper 模式下是上限）')
    ap.add_argument('--schedule', default='taper', choices=('taper', 'equal', 'batches'),
                    help='taper=后提交的批次更小、尽量同时结束（默认）；equal=每批一样多；'
                         'batches=固定批数均分（配合 --batches 用，批数少则提交开销小）')
    ap.add_argument('--batches', type=int, default=0,
                    help='--schedule batches 时的批数（建议 4：正好吃满 22 核/32，提交只花 3 次时间）')
    ap.add_argument('--submit-s', type=float, default=40.0,
                    help='每提交一批大约花多少秒（空载 32s、转换忙碌时涨到 50s，取 40 折中；日志会打印实测值）')
    ap.add_argument('--per-img-s', type=float, default=19.0,
                    help='并发转换时每张大约多少秒（本机 40 张实测 19s/张，2~4 批并发）')
    ap.add_argument('--max-batches', type=int, default=0,
                    help='0 = unlimited (default). In-memory cap only, never persisted.')
    ap.add_argument('--quality', type=int, default=8)
    args = ap.parse_args()
    # memory guard only: the cap is whatever RAM allows right now, never a fixed number
    args.mem_cap = FREE_MEM_GB()
    if not args.max_batches and args.mem_cap is not None:
        args.max_batches = max(2, int((args.mem_cap - 3) // MEM_PER_BATCH_GB))
    date_dir = os.path.abspath(args.date_dir)
    jpg_dir = os.path.join(date_dir, 'jpg导出')
    out_dir = os.path.join(STAGE, 'out')
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(jpg_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        p = os.path.join(out_dir, f)
        os.remove(p) if os.path.isfile(p) else shutil.rmtree(p, ignore_errors=True)

    # JPEGs in the date folder collide with RAW output names -> move them aside first
    aside = os.path.join(date_dir, '原有JPG')
    moved_aside = 0
    for f in glob.glob(os.path.join(date_dir, '*.JPG')) + glob.glob(os.path.join(date_dir, '*.jpg')):
        os.makedirs(aside, exist_ok=True)
        dst = os.path.join(aside, os.path.basename(f))
        if not os.path.exists(dst):
            shutil.move(f, dst); moved_aside += 1
    if moved_aside:
        log('moved %d existing JPG into 原有JPG (avoids duplicate-name block)' % moved_aside)

    raws = sorted(glob.glob(os.path.join(date_dir, '*.CR3')), key=lambda p: os.path.basename(p).upper())
    if not raws:
        log('no CR3 in', date_dir); return
    have = produced(jpg_dir)
    raws = [r for r in raws if os.path.splitext(os.path.basename(r))[0].upper() not in have]
    log('%d RAW still need export' % len(raws))
    if not raws:
        return

    # 1) batch folders with hard links
    for d in glob.glob(os.path.join(date_dir, '_b*')):
        shutil.rmtree(d, ignore_errors=True)
    # Every chunk gets a batch folder and ALL of them are submitted together.
    # The user's rule (2026-11-21): no fixed cap on how many batches run at once.
    sizes = plan_batches(len(raws), args.batch, args.schedule, args.submit_s, args.per_img_s,
                         args.batches)
    if args.max_batches and len(sizes) > args.max_batches:
        # 超上限就把最小的几批并进前一并，重新按 equal 规划
        log('!! taper 需要 %d 批 > --max-batches %d，改为 equal 分批'
            % (len(sizes), args.max_batches))
        sizes = plan_batches(len(raws), args.batch, 'equal')
    names = []
    pos = 0
    for bi, cnt in enumerate(sizes, 1):
        n = '_b%d' % bi
        sub = os.path.join(date_dir, n)
        os.makedirs(sub, exist_ok=True)
        for r in raws[pos:pos + cnt]:
            try:
                os.link(r, os.path.join(sub, os.path.basename(r)))
            except Exception:
                shutil.copy2(r, os.path.join(sub, os.path.basename(r)))
        names.append(n)
        pos += cnt
        log('%s: %d files' % (n, len(os.listdir(sub))))
    log('schedule=%s -> %d 批 %s（共 %d 张）；预计总时长 %.0fs'
        % (args.schedule, len(sizes), sizes,
           sum(sizes), sum(sizes) * args.per_img_s / max(1, min(4, len(sizes)))))

    # 2) launch DPP on the date folder
    subprocess.run(['powershell', '-NoProfile', '-Command',
                    "Get-Process -Name Dpp4Main,Dpp4Batch,Dpp4 -ErrorAction SilentlyContinue | Stop-Process -Force"],
                   capture_output=True)
    time.sleep(2.5)
    subprocess.run(['powershell', '-NoProfile', '-Command',
        'Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=\'"%s" "%s"\'}' % (dpp.DPP_EXE, date_dir)],
        capture_output=True)
    for _ in range(60):
        if dpp.main_win():
            break
        time.sleep(1.5)
    time.sleep(5)
    dpp.dismiss_news()
    # Wait for the folder tree to finish enumerating its children: _bN folders are
    # only walkable once the date node has been expanded. A tree read too early
    # cannot be driven by the synthetic-click + Up/Down recipe.
    for _ in range(40):
        n = len(dpp.children(tree_hwnd() or 0))
        if n:
            log('tree ready: %d nodes' % n)
            break
        time.sleep(1.0)
    else:
        log('!! option tree still empty after 40s')
    log('browse mode:', dpp.ensure_browse_mode())
    dpp.place_on_secondary()
    log('tree rows:', tree_hwnd())

    order = [os.path.basename(date_dir)] + names + ['jpg导出', '原有JPG', 'ps导出', '人像', '胶片', '新建文件夹', '新建文件夹 (2)']

    # 3) submit every batch back-to-back (no waiting -> concurrent conversion)
    submitted = []
    t_start = time.time()
    gaps = []
    for n in names:
        t_sub = time.time()
        if go_to(n, order):
            try:
                submit_selection(args.quality)
                submitted.append(n)
                gaps.append(round(time.time() - t_sub, 1))
                log('%s submitted (%.1fs, 累计 %.1fs)'
                    % (n, time.time() - t_sub, time.time() - t_start))
            except Exception as e:
                log('%s submit failed: %s' % (n, e))
        else:
            log('!! cannot reach %s (at %r)' % (n, cur_name()))
    log('submitted %d/%d batches, submit span %.0fs, avg %.1fs/batch'
        ' (use that average as --submit-s next time to calibrate the taper)'
        % (len(submitted), len(names), time.time() - t_start,
           sum(gaps) / len(gaps) if gaps else 0))
    try:
        out = subprocess.run(
            ['powershell', '-NoProfile', '-Command',
             "(Get-Process Dpp4Batch -ErrorAction SilentlyContinue | Measure-Object -Property WorkingSet64 -Sum).Sum"],
            capture_output=True, text=True).stdout.strip()
        if out.isdigit():
            log('DPP batch processes working set: %.1f GB (guard %.1f GB/batch)'
                % (int(out) / 1024.0 ** 3, MEM_PER_BATCH_GB))
    except Exception:
        pass

    # 4) wait by file-count stability, retrying batches that produced nothing
    total = sum(len(os.listdir(os.path.join(date_dir, n))) for n in names)
    for rnd in range(1, 4):
        last, calm = -1, 0
        while calm < 3:
            time.sleep(20)
            k = len(produced(out_dir))
            if k == last:
                calm += 1
            else:
                calm = 0
            last = k
            log('progress: %d/%d done (round %d)' % (k, total, rnd))
        log('round %d: produced %d/%d' % (rnd, k, total))
        if k >= total:
            break
        # DPP drops jobs it cannot schedule; refill only what is still missing
        for n in names:
            need = [f for f in os.listdir(os.path.join(date_dir, n))
                    if os.path.splitext(f)[0].upper() not in produced(out_dir)]
            if not need:
                continue
            if go_to(n, order):
                try:
                    submit_selection(args.quality); log('%s resubmitted' % n)
                except Exception as e:
                    log('%s resubmit failed: %s' % (n, e))
        names = [n for n in names if any(
            os.path.splitext(f)[0].upper() not in produced(out_dir)
            for f in os.listdir(os.path.join(date_dir, n)))]

    # 5) move results, drop batch folders
    moved = 0
    for f in sorted(os.listdir(out_dir)):
        if not f.upper().endswith('.JPG'):
            continue
        dst = os.path.join(jpg_dir, f)
        if os.path.exists(dst):
            continue
        os.replace(os.path.join(out_dir, f), dst); moved += 1
    for n in glob.glob(os.path.join(date_dir, '_b*')):
        shutil.rmtree(n, ignore_errors=True)
    log('moved %d JPG -> %s ; jpg导出 total=%d' %
        (moved, jpg_dir, len([f for f in os.listdir(jpg_dir) if f.upper().endswith('.JPG')])))
    subprocess.run(['powershell', '-NoProfile', '-Command',
                    "Get-Process -Name Dpp4Main,Dpp4Batch,Dpp4 -ErrorAction SilentlyContinue | Stop-Process -Force"],
                   capture_output=True)


if __name__ == '__main__':
    main()
