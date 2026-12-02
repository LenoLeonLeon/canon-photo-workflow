# -*- coding: utf-8 -*-
"""importer.py —— 导入/分流/分类的纯逻辑（从旧 photowf.py 中搬出，已去掉旧的 DPP 导出实现）

职责：
  · scan_info(date_dir)      扫描某个日期文件夹：RAW / 视频 / 其它文件 / 已导出 / 待导出
  · move_videos(info, log)   视频【移动】到 %USERPROFILE%\\Videos\\<日期>\\
  · classify_exported(...)   本地 Ollama 视觉分人像/风景（宫格批量），人像移到 人像\\

DPP 的批量导出**不在这里**，由 batch_export_inplace.py 负责（真实日期文件夹、20 张/批、多批并发）。
"""
import json, os, re, shutil, time

import sys
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
SHELF = os.path.normpath(os.path.join(HERE, '..', 'photoshelf'))
if SHELF not in sys.path:
    sys.path.insert(0, SHELF)
import classify                      # Ollama 视觉分类（宫格批量）

PICTURES = os.environ.get('PHOTOWF_PICTURES') or os.path.expanduser(r'~\Pictures')
VIDEOS = os.environ.get('PHOTOWF_VIDEOS') or os.path.expanduser(r'~\Videos')
JPG_SUB = 'jpg导出'
PORTRAIT_SUB = '人像'
STATE_DIR = os.path.join(os.path.dirname(HERE), 'state')
STATE_FILE = os.path.join(STATE_DIR, 'state.json')
LOG_DIR = os.path.join(STATE_DIR, 'logs')
VIDEO_EXTS = {'.mp4', '.mov', '.mpeg', '.mpg', '.mts', '.m4v', '.avi', '.mxf'}
RAW_EXTS = {'.cr3', '.cr2', '.crw'}
DATE_RE = re.compile(r'^\d{4}_\d{2}_\d{2}$')


# ---------------- state ----------------
def load_state():
    if os.path.isfile(STATE_FILE):
        try:
            with open(STATE_FILE, encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {'dates': {}}


def save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


# ---------------- scanning ----------------
def date_folders():
    out = []
    if not os.path.isdir(PICTURES):
        return out
    for name in sorted(os.listdir(PICTURES)):
        p = os.path.join(PICTURES, name)
        if os.path.isdir(p) and DATE_RE.match(name):
            out.append(p)
    return out


def scan_info(date_dir):
    name = os.path.basename(date_dir)
    raws, videos, others = [], [], []
    for f in sorted(os.listdir(date_dir)):
        p = os.path.join(date_dir, f)
        if not os.path.isfile(p):
            continue
        ext = os.path.splitext(f)[1].lower()
        if ext in RAW_EXTS:
            raws.append(f)
        elif ext in VIDEO_EXTS:
            videos.append(f)
        else:
            others.append(f)
    jpg_dir = os.path.join(date_dir, JPG_SUB)
    por_dir = os.path.join(date_dir, PORTRAIT_SUB)
    exported = set()
    # A RAW counts as exported if its JPG exists in jpg导出 OR was already moved to 人像
    for d in (jpg_dir, por_dir):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower().endswith(('.jpg', '.jpeg')):
                    exported.add(os.path.splitext(f)[0].upper())
    pending = [r for r in raws if os.path.splitext(r)[0].upper() not in exported]
    return {'date': name, 'dir': date_dir, 'raws': raws, 'videos': videos,
            'others': others, 'exported': len(exported), 'pending': pending,
            'jpg_dir': jpg_dir, 'portrait_dir': por_dir,
            'portrait_jpg': (len([f for f in os.listdir(por_dir)
                                  if f.lower().endswith(('.jpg', '.jpeg'))])
                             if os.path.isdir(por_dir) else 0)}


# ---------------- step: videos ----------------
def move_videos(info, log, dry=False):
    if not info['videos']:
        return []
    dst = os.path.join(VIDEOS, info['date'])
    if not dry:
        os.makedirs(dst, exist_ok=True)
    moved = []
    for f in info['videos']:
        src = os.path.join(info['dir'], f)
        target = os.path.join(dst, f)
        if os.path.exists(target):
            base, ext = os.path.splitext(f)
            i = 1
            while os.path.exists(os.path.join(dst, '%s_%d%s' % (base, i, ext))):
                i += 1
            target = os.path.join(dst, '%s_%d%s' % (base, i, ext))
        log('  video ->', target, '(%.1f MB)' % (os.path.getsize(src) / 1e6))
        if not dry:
            shutil.move(src, target)
        moved.append(os.path.basename(target))
    return moved


# ---------------- step: portrait / landscape ----------------
def classify_exported(info, log, dry=False, limit=None, batch=True):
    """把 jpg导出 里新出现的 JPG 交给本机 Ollama 视觉判人像/风景；人像移到 人像\\。

    批量（宫格 9 张拼一张）实测 0.30s/张，逐张单图 1.33s/张 —— 默认走批量。
    """
    jpg_dir, por_dir = info['jpg_dir'], info['portrait_dir']
    empty = {'portraits': [], 'landscapes': [], 'unknown': {}}
    if not os.path.isdir(jpg_dir):
        return empty
    st = load_state()
    done = set((st['dates'].get(info['date']) or {}).get('classified', {}).keys())
    files = [f for f in sorted(os.listdir(jpg_dir))
             if f.lower().endswith(('.jpg', '.jpeg')) and f not in done]
    if limit:
        files = files[:limit]
    if not files:
        log('  nothing new to classify')
        return empty
    if not classify.server_ok():
        log('  !! 本机 Ollama 视觉不可用，跳过分类（不会退回云端）')
        return {'portraits': [], 'landscapes': [], 'unknown': {f: 'ollama-offline' for f in files},
                'error': 'ollama-offline'}
    paths = [os.path.join(jpg_dir, f) for f in files]
    t0 = time.time()
    batch_res = None
    if batch:
        try:
            batch_res = classify.classify_paths(paths)
        except Exception as e:
            log('  !! 批量分类失败，退回逐张：%s' % e)
    used = '宫格批量' if batch_res else '逐张'
    log('  [本地模型] 分类方式=%s，%d 张耗时 %.1fs（%.2fs/张）'
        % (used, len(files), time.time() - t0, (time.time() - t0) / max(1, len(files))))
    res = {'portraits': [], 'landscapes': [], 'unknown': {}}
    for i, f in enumerate(files, 1):
        p = os.path.join(jpg_dir, f)
        r = (batch_res or {}).get(f) or classify.classify_one(p)
        flag = r.get('portrait')
        zh = {True: '人像', False: '风景', None: '未判定'}[flag]
        log('    [本地模型] %d/%d %s -> %s (%s)  | 云端token: 0'
            % (i, len(files), f, zh, r.get('reason', '')))
        if flag is True:
            dst = os.path.join(por_dir, f)
            if not dry:
                os.makedirs(por_dir, exist_ok=True)
                if os.path.exists(dst):
                    stem, ext = os.path.splitext(f)
                    k = 1
                    while os.path.exists(os.path.join(por_dir, '%s_%d%s' % (stem, k, ext))):
                        k += 1
                    dst = os.path.join(por_dir, '%s_%d%s' % (stem, k, ext))
                shutil.move(p, dst)
            res['portraits'].append(f)
        elif flag is False:
            res['landscapes'].append(f)
        else:
            res['unknown'][f] = r.get('reason')
    log('  [本地模型·Ollama qwen3.6:35b] 识别 %d 张：人像 %d、风景 %d、未判定 %d'
        '。判断全部在本机完成，图片不出本机，云端 token 消耗 0'
        % (len(files), len(res['portraits']), len(res['landscapes']), len(res['unknown'])))
    # 落状态，避免重复分类
    if not dry:
        st = load_state()
        entry = st['dates'].setdefault(info['date'], {})
        cl = entry.setdefault('classified', {})
        for f in res['portraits']:
            cl[f] = 'portrait'
        for f in res['landscapes']:
            cl[f] = 'landscape'
        for f in res['unknown']:
            cl[f] = 'unknown'
        save_state(st)
    return res


# ---------------- doctor ----------------
def doctor():
    """自检：目录 / 本地模型 / 状态文件"""
    out = {'pictures': os.path.isdir(PICTURES), 'videos_dir': os.path.isdir(VIDEOS),
           'ollama_vision': classify.server_ok(), 'state_file': os.path.isfile(STATE_FILE)}
    try:
        import indexer
        out['photoshelf_indexer'] = True
    except Exception:
        out['photoshelf_indexer'] = False
    try:
        import retouch
        out['retouch_module'] = True
    except Exception:
        out['retouch_module'] = False
    return out


if __name__ == '__main__':
    import json as _j
    print(_j.dumps(doctor(), ensure_ascii=False, indent=1))
