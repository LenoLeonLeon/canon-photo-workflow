# -*- coding: utf-8 -*-
"""photoshelf —— 本地照片管理台（Python 标准库实现，无第三方依赖）

启动：
    python serve.py            # 默认 http://127.0.0.1:8787
    python serve.py --open     # 顺便打开浏览器

功能：多日期浏览 / 质量筛选 / 连拍选优 / 人像人脸评分 / 素材归类 /
     保留·删除(JPG+CR3 进回收站，可还原) / 用 PS 精修 / 在 DPP 打开
"""
import os, sys, re, json, time, glob, shutil, socket, argparse, subprocess, threading, traceback
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', 'scripts')))
STATIC = os.path.join(HERE, 'static')

import indexer            # noqa: E402
import qa                 # noqa: E402
import xmp                # noqa: E402  XMP sidecar 读写（星级 ↔ PS/ACR 互通）
import retouch
import film            # noqa: E402  修图导出目录对比与 jpg导出 清理

VERSION = '1.0'
PORT = 8787

# 浏览器分工（2026-11-08 用户要求）：agent 侧一律用 ego 浏览器，Edge 留给用户自己。
# --open 优先在 ego 里打开；找不到 ego 才退回系统默认浏览器。
EGO_MJS = os.environ.get('PHOTOWF_EGO_MJS', '')   # 可选：ego-browser 的 .mjs 路径
NODE_EXE = os.environ.get('PHOTOWF_NODE') or shutil.which('node') or ''


def open_in_ego(url):
    """在 ego（agent 专用浏览器，独立 profile）里打开 URL。返回 True/False"""
    if not (os.path.isfile(EGO_MJS) and os.path.isfile(NODE_EXE)):
        return False
    script = ('await page.goto("%s");\nconsole.log("opened");\n' % url).encode('utf-8')

    def _run():
        try:
            subprocess.run([NODE_EXE, EGO_MJS], input=script, timeout=180,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=0x00000008)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
    return True


JOBS = {}                 # job_id -> dict
JOBS_LOCK = threading.Lock()
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_serve.log')


def log(msg):
    """安全日志：pythonw 没有控制台（stdout/stderr 为 None），统一落到文件"""
    line = '[%s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg)
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line)
    except Exception:
        pass
    try:
        if sys.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
    except Exception:
        pass


# ------------------------------------------------------------------ 回收站 / 外部程序
def recycle(paths):
    """把文件送进回收站（可还原）。返回 (ok, err)"""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT),
                    ('pFrom', wintypes.LPCWSTR), ('pTo', wintypes.LPCWSTR),
                    ('fFlags', ctypes.c_ushort), ('fAnyOperationsAborted', wintypes.BOOL),
                    ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]

    exist = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not exist:
        return False, '文件不存在'
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = 3                                     # FO_DELETE
    op.pFrom = '\0'.join(exist) + '\0\0'
    op.pTo = None
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400    # ALLOWUNDO|NOCONFIRMATION|SILENT|NOERRORUI
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        return False, 'SHFileOperation 返回 %d' % rc
    return True, ''


def find_photoshop():
    """找 Photoshop.exe：先查注册表 App Paths，再扫常见安装位置"""
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Photoshop.exe')
        v, _ = winreg.QueryValueEx(k, '')
        v = v.strip('"')
        if os.path.isfile(v):
            return v
    except Exception:
        pass
    pats = (r'C:\Program Files\Photoshop\Adobe Photoshop*\Photoshop.exe',
            r'C:\Program Files\Adobe\Adobe Photoshop *\Photoshop.exe',
            r'C:\Program Files (x86)\Adobe\Adobe Photoshop *\Photoshop.exe',
            r'D:\Program Files\Photoshop\Adobe Photoshop*\Photoshop.exe')
    cands = []
    for pat in pats:
        cands += sorted(glob.glob(pat), reverse=True)
    return cands[0] if cands else None


def find_dpp():
    for pat in (r'C:\Program Files\Canon\Digital Photo Professional 4\Dpp4.exe',
                r'C:\Program Files (x86)\Canon\Digital Photo Professional 4\Dpp4.exe'):
        if os.path.isfile(pat):
            return pat
    return None


def launch(argv):
    """脱离式启动外部程序（不阻塞、不随本服务退出）"""
    DETACHED = 0x00000008
    subprocess.Popen(argv, close_fds=True, creationflags=DETACHED,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ------------------------------------------------------------------ 索引任务
def start_index_job(date, force=False):
    jid = '%d-%d' % (int(time.time() * 1000), len(JOBS) + 1)
    job = {'id': jid, 'date': date, 'state': 'queued', 'pct': 0, 'stage': 'queued',
           'message': '排队中', 'error': None, 'started': time.strftime('%Y-%m-%d %H:%M:%S'),
           't0': time.time()}
    with JOBS_LOCK:
        JOBS[jid] = job

    def run():
        job['state'] = 'running'
        try:
            indexer.build_index(date, force=force,
                                progress=lambda st, p, m: job.update(stage=st, pct=p, message=m))
            job['state'] = 'done'
            job['message'] = '索引完成'
        except Exception as e:
            job['state'] = 'error'
            job['error'] = str(e)
            job['message'] = '索引失败'
            traceback.print_exc()
        finally:
            job['elapsed_s'] = round(time.time() - (job.get('t0') or time.time()), 1)

    threading.Thread(target=run, daemon=True).start()
    return jid


def _photo_file(idx, p, prefer_cr3=False):
    """取照片的实际文件（JPG 优先，退回 CR3）"""
    j = _abs(idx, p)
    c = _abs_cr3(idx, p)
    if prefer_cr3 and c and os.path.isfile(c):
        return c
    if os.path.isfile(j):
        return j
    return c if (c and os.path.isfile(c)) else None


def start_film_job(date, ids, film_id, paper_id, long_edge=2400, quality=92, out_name=None,
                   prefer_cr3=False):
    """把选中（或整个日期）的照片用 SpektraLab 无头引擎批量冲印到 <日期>/<输出目录>/"""
    jid = '%d-%d' % (int(time.time() * 1000), len(JOBS) + 1)
    job = {'id': jid, 'date': date, 'state': 'queued', 'pct': 0, 'stage': 'queued',
           'message': '排队中', 'error': None, 'started': time.strftime('%Y-%m-%d %H:%M:%S'),
           't0': time.time(), 'kind': 'film', 'done': 0, 'total': 0, 'failed': 0}
    with JOBS_LOCK:
        JOBS[jid] = job

    def run():
        job['state'] = 'running'
        try:
            idx = indexer.load_index(date)
            if not idx:
                raise RuntimeError('该日期还没索引')
            pool = idx['photos']
            if ids:
                want = set(ids)
                pool = [p for p in pool if p['id'] in want]
            inputs = []
            for p in pool:
                f = _photo_file(idx, p, prefer_cr3)
                if f:
                    inputs.append(f)
            if not inputs:
                raise RuntimeError('没有可处理的文件')
            job['total'] = len(inputs)
            name = out_name or ('胶片_%s' % (film_id or 'default'))
            out_dir = os.path.join(idx['dir'], name)
            job['message'] = '冲印中 0/%d' % len(inputs)

            def prog(i, total, fname, ok, err):
                job['done'] = i
                job['failed'] += 0 if ok else 1
                job['pct'] = round(100.0 * i / max(1, total), 1)
                job['message'] = '冲印中 %d/%d %s' % (i, total, fname)

            res = film.render_batch(inputs, out_dir, film=film_id, paper=paper_id,
                                    long_edge=long_edge, quality=quality,
                                    progress=prog, should_stop=lambda: job.get('cancel'))
            okn = sum(1 for r in res if r.get('ok'))
            job['state'] = 'done'
            job['pct'] = 100
            job['out_dir'] = out_dir
            job['ok_count'] = okn
            job['message'] = '完成：%d/%d 张 → %s' % (okn, len(inputs), out_dir)
        except Exception as e:
            job['state'] = 'error'
            job['error'] = str(e)
            job['message'] = '冲印失败：%s' % e
            traceback.print_exc()
        finally:
            job['elapsed_s'] = round(time.time() - (job.get('t0') or time.time()), 1)

    threading.Thread(target=run, daemon=True).start()
    return jid


# ------------------------------------------------------------------ 业务逻辑
def api_dates():
    out = []
    for d in indexer.list_dates():
        root = indexer.date_dir(d)
        jpg = 0
        for sub in (indexer.JPG_SUB, indexer.POR_SUB):
            p = os.path.join(root, sub)
            if os.path.isdir(p):
                jpg += sum(1 for f in os.listdir(p) if f.lower().endswith(indexer.JPG_EXT))
        cr3 = sum(1 for f in os.listdir(root) if f.lower().endswith('.cr3'))
        idx = indexer.load_index(d)
        row = {'date': d, 'dir': root, 'jpg': jpg, 'cr3': cr3,
               'indexed': bool(idx), 'total': len(idx['photos']) if idx else 0,
               'indexed_at': idx.get('generated') if idx else None,
               'counts': idx.get('counts') if idx else {},
               'buckets': idx.get('buckets') if idx else {},
               'kinds': idx.get('kinds') if idx else {},
               'special_counts': idx.get('special_counts') if idx else {}}
        if idx:
            row['decisions'] = {
                'keep': sum(1 for p in idx['photos'] if p['user'].get('keep')),
                'deleted': sum(1 for p in idx['photos'] if p['user'].get('deleted')),
            }
            fs = [p['face']['score'] for p in idx['photos'] if p.get('face')]
            row['faces'] = {'avg': round(sum(fs) / len(fs), 1) if fs else None, 'n': len(fs)}
        out.append(row)
    return {'root': indexer.PICTURES, 'server': 'photoshelf ' + VERSION, 'dates': out}


def api_photos(date):
    idx = indexer.load_index(date)
    if not idx:
        return None
    return idx


def _find_photo(idx, pid):
    for p in idx['photos']:
        if p['id'] == pid:
            return p
    return None


def _abs(idx, p):
    return os.path.join(idx['dir'], p['jpg'].replace('/', os.sep))


def _abs_cr3(idx, p):
    if not p.get('cr3'):
        return None
    return os.path.join(idx['dir'], p['cr3'])


TOOLS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools.json')


def load_tools():
    """读 tools.json（外部工具注册表）；available 判断 exe 是否存在"""
    try:
        cfg = json.load(open(TOOLS_FILE, encoding='utf-8'))
    except Exception:
        return []
    out = []
    for t in cfg.get('tools') or []:
        exe = (t.get('exe') or '').strip()
        t2 = dict(t)
        t2['available'] = bool(exe) and os.path.isfile(exe)
        out.append(t2)
    return out


def _tool_by_id(tid):
    for t in load_tools():
        if t.get('id') == tid:
            return t
    return None


def _clip(text):
    """把文本放进剪贴板（Unicode 安全：写临时文件再让 PowerShell 读）"""
    try:
        import tempfile
        tmp = os.path.join(tempfile.gettempdir(), 'photoshelf_clip.txt')
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        subprocess.run(['powershell', '-NoProfile', '-Command',
                        "Set-Clipboard -Value (Get-Content -Raw -Encoding UTF8 '%s')" % tmp],
                       capture_output=True)
        return True
    except Exception:
        return False


def act_run_tool(idx, photos, arg=None):
    """启动 tools.json 里登记的外部工具（Sequator / SpektraLab / Fotufilm ...）

    arg 可以是工具 id 字符串，或 {"id": ..., "dry": true}（dry 只返回将执行的命令行，不启动）
    """
    dry = False
    tid = arg
    if isinstance(arg, dict):
        tid = arg.get('id')
        dry = bool(arg.get('dry'))
    t = _tool_by_id(tid)
    if not t:
        return '未知工具：%s' % tid
    if not t.get('available'):
        return '没找到程序：%s（检查 tools.json 里的 exe 路径）' % t.get('exe')
    if not photos:
        return '先选中照片再点这个工具'
    files = []
    for p in photos:
        f = _abs(idx, p)
        if not os.path.isfile(f):
            f = _abs_cr3(idx, p)
        if f and os.path.isfile(f):
            files.append(f)
    if not files:
        return '这些照片没有对应文件（JPG/CR3 都不在）'
    scope = t.get('scope') or 'single'
    argv = [t['exe']]
    for a in (t.get('args') or []):
        if a == '{files}':
            argv.extend(files if scope == 'multi' else files[:1])
        elif a == '{file}':
            argv.append(files[0])
        elif a == '{folder}':
            argv.append(os.path.dirname(files[0]))
        else:
            argv.append(a)
    if dry:
        return 'DRY 将执行：' + json.dumps(argv, ensure_ascii=False)
    try:
        launch(argv)
    except Exception as e:
        return '启动失败：%s' % e
    n = len(files) if scope == 'multi' else 1
    msg = '已启动 %s（传入 %d 个文件）' % (t['name'], n)
    if t.get('clipboard'):
        okc = _clip('\n'.join(files[:60]))
        if okc:
            msg += '；路径已复制到剪贴板 —— 若程序没自动载入，直接在它里面 Ctrl+V 粘贴'
    return msg


def act_keep(idx, photos, arg=None):
    bd = xmp.backup_dir_for(idx['dir'])
    backed = set()
    n = 0
    for p in photos:
        p['user']['keep'] = True
        cr3 = _abs_cr3(idx, p)
        if cr3 and os.path.exists(cr3):
            ok, _ = xmp.set_rating(cr3, p['user'].get('rating') or 0, keep=True,
                                   backup_dir=bd, backed=backed)
            n += 1 if ok else 0
    indexer.save_index(idx)
    return '已标记保留 %d 张（XMP 绿标 %d 张）' % (len(photos), n), []


def act_unkeep(idx, photos, arg=None):
    bd = xmp.backup_dir_for(idx['dir'])
    backed = set()
    n = 0
    for p in photos:
        p['user']['keep'] = False
        cr3 = _abs_cr3(idx, p)
        if cr3 and os.path.exists(cr3):
            ok, _ = xmp.set_rating(cr3, p['user'].get('rating') or 0, keep=False,
                                   backup_dir=bd, backed=backed)
            n += 1 if ok else 0
    indexer.save_index(idx)
    return '已取消保留 %d 张（XMP 已清标 %d 张）' % (len(photos), n), []


def act_rate(idx, photos, arg=None):
    """打星 → 同时写进 CR3 的 XMP sidecar，在 Camera Raw / Bridge 里直接能看到"""
    r = max(0, min(5, int(arg or 0)))
    bd = xmp.backup_dir_for(idx['dir'])
    backed = set()
    n, miss = 0, 0
    for p in photos:
        p['user']['rating'] = r
        cr3 = _abs_cr3(idx, p)
        if cr3 and os.path.exists(cr3):
            ok, _ = xmp.set_rating(cr3, r, keep=bool(p['user'].get('keep')),
                                   backup_dir=bd, backed=backed)
            n += 1 if ok else 0
        else:
            miss += 1
    indexer.save_index(idx)
    msg = '已打 %d 星 × %d 张' % (r, len(photos))
    msg += '，已写入 XMP：%d 张' % n if n else ''
    if miss:
        msg += '（%d 张没有 CR3，PS 里看不到星级）' % miss
    return msg, []


def act_pull_xmp(idx, photos, arg=None):
    """反向：从 CR3 的 XMP 把星级/绿标读回索引（在 ACR / Bridge 里打的星也能回来）"""
    n_side = n_chg = 0
    for p in photos:
        cr3 = _abs_cr3(idx, p)
        if not cr3 or not os.path.exists(cr3):
            continue
        st = xmp.pull_one(cr3)
        if not st.get('exists'):
            continue
        n_side += 1
        u = p['user']
        changed = False
        if st.get('rating') is not None and int(st['rating']) != int(u.get('rating') or 0):
            u['rating'] = int(st['rating'])
            u['rating_src'] = 'xmp'
            changed = True
        if st.get('label') is not None:
            keep = str(st['label']).lower() == 'green'
            if keep != bool(u.get('keep')):
                u['keep'] = keep
                u['keep_src'] = 'xmp'
                changed = True
        if changed:
            n_chg += 1
    indexer.save_index(idx)
    return '从 XMP 读回 %d 张（有 sidecar %d 张，星级/保留有变化 %d 张）' % (
        len(photos), n_side, n_chg), []


def act_sync_xmp(idx, photos, arg=None):
    """批量：把索引里的星级/保留标记全量写回 XMP（老数据补同步用）"""
    bd = xmp.backup_dir_for(idx['dir'])
    backed = set()
    n, miss, fail = 0, 0, 0
    for p in photos:
        cr3 = _abs_cr3(idx, p)
        if not cr3 or not os.path.exists(cr3):
            miss += 1
            continue
        ok, _ = xmp.set_rating(cr3, p['user'].get('rating') or 0,
                               keep=bool(p['user'].get('keep')),
                               backup_dir=bd, backed=backed)
        n += 1 if ok else 0
        fail += 0 if ok else 1
    msg = '已同步 %d 张到 XMP（星级 + 保留绿标）' % n
    if miss:
        msg += '，%d 张没有 CR3 跳过' % miss
    if fail:
        msg += '，%d 张失败' % fail
    return msg, []


def act_delete(idx, photos, arg=None):
    """删除，arg 决定粒度：both(默认) | jpg | raw —— 都进回收站，可还原"""
    mode = arg if arg in ('both', 'jpg', 'raw') else 'both'
    files, gone, remain, failed = [], [], 0, []
    for p in photos:
        j = _abs(idx, p)
        c = _abs_cr3(idx, p)
        has_j = bool(j and os.path.exists(j))
        has_c = bool(c and os.path.exists(c))
        if not has_j and not has_c:
            failed.append({'id': p['id'], 'error': '文件已不在'})
            continue
        if mode in ('both', 'jpg') and has_j:
            files.append(j)
        if mode in ('both', 'raw') and has_c:
            files.append(c)
        left = (has_c if mode == 'jpg' else has_j if mode == 'raw' else False)
        if left:
            remain += 1
        else:
            gone.append(p['id'])
    if not files:
        return '没有可删除的文件', failed
    ok, err = recycle(files)
    if not ok:
        return '删除失败：%s' % err, failed + [{'id': p['id'], 'error': err} for p in photos]
    if gone:
        gs = set(gone)
        idx['photos'] = [p for p in idx['photos'] if p['id'] not in gs]
        indexer.save_index(idx)
    label = {'both': 'JPG+RAW', 'jpg': 'JPG（RAW 保留）', 'raw': 'RAW（JPG 保留）'}[mode]
    msg = '已删除 %s：%d 个文件进回收站' % (label, len(files))
    if remain:
        msg += '，另有 %d 张只删了一种文件、仍在列表里' % remain
    return msg, failed


def act_clean_jpg_export(idx, photos=None, arg=None):
    """把 jpg导出 里「已经有精修版」的临时 JPG 送回收站（保留 CR3 与修图目录）"""
    root = idx['dir']
    pl = retouch.plan(root)
    if not pl['dirs']:
        return '还没选「修图文件夹」：请先在清理面板里勾选你导出精修图的文件夹', []
    if not pl['covered_count']:
        return '没有可清理的：修图目录里的文件名和 jpg导出 没有重合', []
    files = [os.path.join(root, retouch.EXPORT_SUB, name) for name in pl['covered'].values()]
    exist = [f for f in files if os.path.isfile(f)]
    if not exist:
        return 'jpg导出 里这些文件已经不在了（可能清理过）', []
    ok, err = recycle(exist)
    if not ok:
        return '删除失败：%s' % err, []
    # 索引里把这些照片的 jpg 指向精修版（缩略图已缓存，界面不受影响）
    upper = {k.upper(): v for k, v in pl['covered'].items()}
    n = 0
    for p in idx['photos']:
        stem = (p.get('id') or '').upper()
        if stem in upper:
            p['jpg'] = '%s/%s' % (pl['dirs'][0], upper[stem])
            p['jpg_cleaned'] = True
            n += 1
    indexer.save_index(idx)
    return '已清理 %d 个临时 JPG（进回收站，可还原）；CR3 与修图目录均未动' % len(exist), []


def act_move_special(idx, photos, arg):
    sub = arg or 'manual'
    name = {'star': '星空长曝', 'timelapse': '延时素材', 'bracket': '包围合成',
            'manual': '人工标记'}.get(sub, '人工标记')
    dstdir = os.path.join(idx['dir'], indexer.SPECIAL_SUB, name)
    os.makedirs(dstdir, exist_ok=True)
    moved = 0
    for p in photos:
        for src in (_abs(idx, p), _abs_cr3(idx, p)):
            if not src or not os.path.exists(src):
                continue
            stem, ext = os.path.splitext(os.path.basename(src))
            dst = os.path.join(dstdir, os.path.basename(src))
            k = 1
            while os.path.exists(dst):
                dst = os.path.join(dstdir, '%s_%d%s' % (stem, k, ext))
                k += 1
            try:
                shutil.move(src, dst)
            except Exception:
                continue
        p['special'] = sub
        p['jpg'] = '%s/%s/%s' % (indexer.SPECIAL_SUB, name, os.path.basename(p['jpg']))
        moved += 1
    indexer.save_index(idx)
    return '已移到 _素材\\%s %d 张（含 CR3）' % (name, moved)


def act_open_ps(idx, photos, arg=None):
    exe = find_photoshop()
    if not exe:
        return '没找到 Photoshop.exe'
    for p in photos[:8]:
        f = _abs(idx, p)
        if os.path.exists(f):
            launch([exe, f])
    return '已用 Photoshop 打开 %d 张' % min(8, len(photos))


def act_open_ps_raw(idx, photos, arg=None):
    exe = find_photoshop()
    if not exe:
        return '没找到 Photoshop.exe'
    n = 0
    for p in photos[:8]:
        f = _abs_cr3(idx, p)
        if f and os.path.exists(f):
            launch([exe, f])
            n += 1
    if not n:
        return '这些照片没有对应的 CR3'
    return '已用 Photoshop(Camera Raw) 打开 %d 个 CR3' % n


def act_ps_five_star(idx, photos, arg=None):
    """把打满 N 星（默认 5）的 CR3 一次性送进 Photoshop → 自动进 Camera Raw。

    传了 ids 就只在选中里挑；没传（日期级按钮）就看整个日期。
    """
    exe = find_photoshop()
    if not exe:
        return '没找到 Photoshop.exe'
    try:
        star = int(arg or 5)
    except Exception:
        star = 5
    pool = photos if photos else (idx.get('photos') or [])
    targets = []
    for p in pool:
        u = p.get('user') or {}
        if int(u.get('rating') or 0) >= star:
            targets.append(p)
    if not targets:
        return '没有 %d 星的照片：先在卡片右下角点第 5 颗星，再点这个按钮' % star
    limit = 12          # 一次开太多 PS 会假死
    n = 0
    for p in targets[:limit]:
        f = _abs_cr3(idx, p)
        if f and os.path.exists(f):
            launch([exe, f])
            n += 1
            time.sleep(0.8)     # 交给 PS 排队，别瞬间灌 12 个
    msg = '已把 %d 个 %d 星 CR3 送进 Photoshop/ACR' % (n, star)
    if len(targets) > limit:
        msg += '（还有 %d 张没开，一次最多 %d 个，再点一次继续）' % (len(targets) - limit, limit)
    return msg


def act_open_dpp(idx, photos, arg=None):
    exe = find_dpp()
    folder = os.path.dirname(_abs(idx, photos[0])) if photos else idx['dir']
    if exe:
        launch([exe, folder])
        return '已启动 DPP：%s' % folder
    os.startfile(folder)
    return '未找到 DPP，已打开文件夹'


def act_open_dir(idx, photos, arg=None):
    if not photos:
        launcher = ['explorer', idx['dir']]
    else:
        launcher = ['explorer', '/select,', _abs(idx, photos[0])]
    launch(launcher)
    return '已打开资源管理器'


def act_film_render(idx, photos, arg=None):
    """批量胶片冲印（SpektraLab 无头引擎）。arg={film,paper,long_edge,quality,out_name,prefer_cr3}"""
    if not film.available():
        return 'SpektraLab 无头引擎不存在（检查 film.py 里的 HOST 路径）'
    a = arg if isinstance(arg, dict) else {}
    film_id = a.get('film') or None
    paper_id = a.get('paper') or None
    le = int(a.get('long_edge') or 2400)
    q = int(a.get('quality') or 92)
    ids = [p['id'] for p in photos] if photos else None
    date = idx['date']
    if not ids:
        return '先选中照片（或去掉选区处理整个日期）'
    jid = start_film_job(date, ids, film_id, paper_id, for_long_edge(le), q,
                         out_name=a.get('out_name'), prefer_cr3=bool(a.get('prefer_cr3')))
    return {'message': '已开始冲印 %d 张（胶片 %s / 相纸 %s），长边 %d、质量 %d'
                       % (len(ids), film_id or '默认', paper_id or '默认', le, q),
            'job': jid}


def for_long_edge(n):
    return max(320, min(12000, int(n)))


ACTIONS = {
    'keep': act_keep, 'unkeep': act_unkeep, 'rate': act_rate,
    'sync_xmp': act_sync_xmp, 'pull_xmp': act_pull_xmp,
    'delete': act_delete, 'move_special': act_move_special,
    'open_ps': act_open_ps, 'open_ps_raw': act_open_ps_raw,
    'ps_five_star': act_ps_five_star,
    'run_tool': act_run_tool,
    'film_render': act_film_render,
    'open_dpp': act_open_dpp, 'open_dir': act_open_dir,
    'clean_jpg_export': act_clean_jpg_export,
}


def api_action(body):
    date = body.get('date')
    ids = body.get('ids') or []
    action = body.get('action')
    arg = body.get('arg')
    if action not in ACTIONS:
        return 400, {'ok': False, 'error': '未知操作: %s' % action}
    if action in ('delete', 'move_special', 'clean_jpg_export') and not body.get('confirm'):
        return 400, {'ok': False, 'error': '危险操作需要二次确认（confirm=true）'}
    idx = indexer.load_index(date)
    if not idx:
        return 404, {'ok': False, 'error': '该日期还没索引: %s' % date}
    if not ids and action in ('pull_xmp', 'sync_xmp', 'clean_jpg_export', 'ps_five_star', 'run_tool'):
        photos = idx['photos']
    else:
        photos = [p for p in (_find_photo(idx, i) for i in ids) if p]
    if not photos:
        return 404, {'ok': False, 'error': '找不到这些照片'}
    try:
        res = ACTIONS[action](idx, photos, arg)
        extra = None
        if isinstance(res, dict):
            extra = res
            res = res.get('message') or ''
        if isinstance(res, tuple):
            msg, failed = res
        else:
            msg, failed = res, []
    except Exception as e:
        log('action %s 出错: %s' % (action, traceback.format_exc()))
        return 500, {'ok': False, 'error': str(e)}
    payload = {'ok': True, 'action': action, 'affected': [p['id'] for p in photos],
               'failed': failed, 'message': msg}
    if extra:
        payload.update(extra)
    return 200, payload


# ------------------------------------------------------------------ HTTP
MIME = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
        '.css': 'text/css; charset=utf-8', '.jpg': 'image/jpeg', '.png': 'image/png',
        '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml',
        '.ico': 'image/x-icon'}


class Handler(SimpleHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        log(fmt % args)

    # ---------- helpers
    def _send(self, code, payload=None, raw=None, ctype='application/json; charset=utf-8'):
        if raw is not None:
            body, ctype = raw, ctype
        else:
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _file(self, path):
        if not os.path.isfile(path):
            self._send(404, {'ok': False, 'error': 'not found'})
            return
        ext = os.path.splitext(path)[1].lower()
        with open(path, 'rb') as f:
            data = f.read()
        self._send(200, raw=data, ctype=MIME.get(ext, 'application/octet-stream'))

    def _json_body(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            return json.loads(self.rfile.read(n).decode('utf-8')) if n else {}
        except Exception:
            return {}

    # ---------- routing
    def do_GET(self):
        u = urlparse(self.path)
        path, q = unquote(u.path), parse_qs(u.query)
        try:
            if path in ('/', '/index.html'):
                return self._file(os.path.join(STATIC, 'index.html'))
            if path.startswith('/static/'):
                return self._file(os.path.join(HERE, path.lstrip('/')))
            if path in ('/app.js', '/style.css', '/favicon.ico'):
                return self._file(os.path.join(STATIC, path.lstrip('/')))
            if path == '/api/health':
                return self._send(200, {'ok': True, 'version': VERSION})
            if path == '/api/dates':
                return self._send(200, api_dates())
            if path == '/api/photos':
                date = (q.get('date') or [''])[0]
                idx = api_photos(date)
                if not idx:
                    return self._send(404, {'ok': False, 'error': '未索引: %s' % date})
                return self._send(200, idx)
            if path == '/api/film/stocks':
                st = film.list_stocks() if film.available() else {'films': [], 'papers': []}
                return self._send(200, {'ok': True, 'available': film.available(), **st})
            if path == '/api/tools':
                return self._send(200, {'ok': True, 'tools': load_tools()})
            if path == '/api/retouch':
                date = (q.get('date') or [''])[0]
                idx = indexer.load_index(date)
                root = indexer.date_dir(date)
                if not os.path.isdir(root):
                    return self._send(404, {'ok': False, 'error': '日期不存在: %s' % date})
                dirs = retouch.load_dirs(date)
                pl = retouch.plan(root, dirs)
                return self._send(200, {
                    'ok': True, 'date': date, 'root': root,
                    'candidates': retouch.candidates(root),
                    'dirs': dirs,
                    'planned_dirs': pl['dirs'],
                    'export_total': pl['export_total'],
                    'retouch_total': pl['retouch_total'],
                    'covered_count': pl['covered_count'],
                    'remaining': pl['remaining'],
                    'unmatched_count': pl['unmatched_count'],
                    'covered_ids': [k for k in pl['covered'].keys()][:500],
                    'cr3': retouch.cr3_count(root),
                })
            if path == '/api/job':
                jid = (q.get('id') or [''])[0]
                job = JOBS.get(jid)
                if not job:
                    return self._send(404, {'ok': False, 'error': 'job 不存在'})
                out = {k: v for k, v in job.items()}
                if job.get('elapsed_s') is None:
                    out['elapsed_s'] = round(time.time() - job['t0'], 1)
                return self._send(200, out)
            m = re.match(r'^/(thumb|preview)/([\w\-]+)/([\w\-]+)\.jpg$', path)
            if m:
                kind, date, pid = m.group(1), m.group(2), m.group(3)
                idx = indexer.load_index(date)
                if not idx:
                    return self._send(404, {'ok': False, 'error': '未索引'})
                p = _find_photo(idx, pid)
                if not p:
                    return self._send(404, {'ok': False, 'error': '无此照片'})
                src = os.path.join(idx['dir'], p['jpg'].replace('/', os.sep))
                if kind == 'thumb':
                    f = indexer.ensure_thumb(date, pid, src, 320)
                else:
                    try:
                        want = int((q.get('size') or ['1600'])[0])
                    except Exception:
                        want = 1600
                    want = max(800, min(3200, want))
                    f = indexer.ensure_preview(date, pid, src, want)
                if not os.path.isfile(f):
                    return self._send(410, {'ok': False, 'error': '图片读不出来（可能已被移动/删除）'})
                return self._file(f)
            return self._send(404, {'ok': False, 'error': '未知路径: %s' % path})
        except BrokenPipeError:
            pass
        except Exception as e:
            log('GET %s 出错: %s' % (path, traceback.format_exc()))
            return self._send(500, {'ok': False, 'error': str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        try:
            body = self._json_body()
            if path == '/api/action':
                code, payload = api_action(body)
                return self._send(code, payload)
            if path == '/api/retouch':
                date = body.get('date')
                if not os.path.isdir(indexer.date_dir(date or '')):
                    return self._send(400, {'ok': False, 'error': '日期不存在'})
                dirs = [d for d in (body.get('dirs') or []) if isinstance(d, str)]
                retouch.save_dirs(date, dirs)
                pl = retouch.plan(indexer.date_dir(date), dirs)
                return self._send(200, {'ok': True, 'dirs': dirs,
                                        'covered_count': pl['covered_count'],
                                        'remaining': pl['remaining'],
                                        'message': '已记住修图文件夹：%s' % ('、'.join(dirs) if dirs else '（清空）')})
            if path == '/api/index':
                date = body.get('date')
                if not os.path.isdir(indexer.date_dir(date or '')):
                    return self._send(400, {'ok': False, 'error': '日期不存在'})
                jid = start_index_job(date, force=bool(body.get('force')))
                return self._send(200, {'ok': True, 'job_id': jid})
            return self._send(404, {'ok': False, 'error': '未知接口'})
        except Exception as e:
            log('POST %s 出错: %s' % (path, traceback.format_exc()))
            return self._send(500, {'ok': False, 'error': str(e)})


def main():
    ap = argparse.ArgumentParser(description='photoshelf 本地照片管理台')
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--open', action='store_true', help='启动后打开浏览器')
    a = ap.parse_args()
    if not os.path.isdir(STATIC):
        log('!! static/ 目录缺失: %s' % STATIC)
        return 1
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    srv.daemon_threads = True
    url = 'http://127.0.0.1:%d/' % a.port
    log('photoshelf %s 运行中 → %s' % (VERSION, url))
    log('  照片根目录: %s' % indexer.PICTURES)
    log('  索引缓存:   %s' % indexer.STATE)
    if a.open:
        def _open():
            if open_in_ego(url):
                log('已在 ego 浏览器中打开（agent 专用，独立 profile）: %s' % url)
            else:
                log('没找到 ego，退回系统默认浏览器: %s' % url)
                import webbrowser
                webbrowser.open(url)
        threading.Timer(0.8, _open).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log('停止')
    return 0


if __name__ == '__main__':
    sys.exit(main())
