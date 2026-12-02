# -*- coding: utf-8 -*-
"""照片质量筛查 + 连拍选优（纯本地 CPU，不用视觉大模型，图片不出本机）

判断：
  1) 曝光问题：主体过曝 / 高光溢出 / 死黑（欠曝）
  2) 锐度问题：低锐度（疑似虚焦 —— 弱判断，只提示，需人工确认）
  3) 重复与连拍：完全重复的同一张、同一场景连拍多张 → 组内选最优

用法：
  qa.py scan  <文件夹> [--limit N] [--workers N] [--out DIR]
  qa.py apply <文件夹> [--rules burst,dup,over,dark] [--apply] [--out DIR]
  qa.py doctor

scan   只读：算指标 → 分组 → 打分，输出 JSON + HTML 报告（浏览器里人工复核）
apply  落地：把判定结果移动到 <文件夹>/_待筛/<类别>/（默认 dry-run 只打印计划，加 --apply 才真移动）

设计依据（本机 Canon EOS R5m2 45MP JPG 实测 156 张）：
  · 曝光判据必须用「亮度 Y」和三通道同时裁剪，不能只用「任一通道≥250」——
    蓝天/饱和色的蓝通道本来就顶到 255，那样会把大量风景照误判成过曝。
  · 全局拉普拉斯方差不能判虚焦：浅景深（背景虚化）和低纹理场景（天空/水面）
    方差同样很低，实测那些照片本身对焦准确。
  · 真虚焦信号在 1/4 缩略图上被抹平：同一组 5 张连拍，1/4 尺度 acut_max 只差 0.05，
    1/2 尺度差 0.30（1.25 vs 1.55），与肉眼判断一致 → 锐度至少在 1/2 尺度算。
  · 连拍选优只在「同场景组内」做相对比较；绝对锐度阈值跨场景不可比（只作弱提示）。
"""
import sys, os, json, time, shutil, argparse, datetime
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from PIL import Image

try:
    import classify                      # 本地 Ollama 视觉分类（人像/风景）
except Exception:                        # 没有 classify 也能做纯 CPU 质量筛查
    classify = None

Image.MAX_IMAGE_PIXELS = None

CFG = {
    'sharp_div': 2,          # 锐度解码倍数：2 = 半分辨率（已够区分虚实，全分辨率 3 倍耗时）
    'grid': 6,               # 锐度分区网格 6x6
    'burst_gap': 8.0,        # 连拍：相邻两张时间差上限（秒）
    'burst_ham': 20,         # 连拍：dHash 汉明距离上限（64 位）
    'dup_ham': 3,            # 完全重复：汉明距离上限
    'over_subject': 3.0,     # 主体过曝：中心区 Y>=250 占比 % 阈值
    'over_global': 8.0,      # 高光溢出：全图 Y>=250 占比 % 阈值
    'dark_mean': 60.0,       # 欠曝：平均亮度 Y 低于此值（且没有亮部，见 dark_p99）
    'dark_p99': 160.0,       # 欠曝：全图 p99 亮度也要低于此值（有亮部=高反差，不是欠曝）
    'dark_black': 20.0,      # 欠曝：或者 全黑像素占比 >= 此值 且 无亮部
    'crush_pct': 25.0,       # 暗部死黑（高反差场景的阴影堆死，仅提示，不自动移动）
    'soft_abs': 1.15,        # 低锐度绝对阈值（acut_max，弱提示；实测低于 1.15 的确实偏软）
    'soft_rel': 0.88,        # 组内相对：低于组内最优的 88% 视为虚焦嫌疑
    'thumb': 420,
    'jpg_quality': 82,
    'workers': 10,
}
KIND_ZH = {True: '人像', False: '风景', None: '未判定'}


def kind_key(k):
    return 'portrait' if k is True else ('landscape' if k is False else 'none')
JPG_EXT = ('.jpg', '.jpeg')
VIDEO_EXT = ('.mp4', '.mov', '.mpeg', '.mpg', '.mts', '.m4v', '.avi', '.mxf')
FLAG_ZH = {
    'over_subject': '主体过曝',
    'over_global': '高光溢出',
    'dark': '欠曝/死黑',
    'soft': '低锐度(疑似虚焦)',
    'burst_alt': '连拍备选',
    'dup': '完全重复',
    'crush': '暗部死黑(高反差)',
    'eyes_closed': '闭眼',
    'no_face': '找不到清晰人脸',
    'face_soft': '脸部虚',
    'expression_bad': '表情崩',
}
MOVE_RULES = ('burst', 'dup', 'over', 'dark', 'soft')


def log(msg=''):
    print(msg, flush=True)


# ------------------------------------------------------------------ 单张指标
def _load(path, div=2):
    im = Image.open(path)
    w, h = im.size
    if div > 1:
        try:
            im.draft('RGB', (max(1, w // div), max(1, h // div)))
        except Exception:
            pass
    return im.convert('RGB'), (w, h)


def _dhash(rgb_im, size=8):
    g = rgb_im.convert('L').resize((size + 1, size), Image.BILINEAR)
    a = np.asarray(g, dtype=np.int16)
    v = 0
    for b in (a[:, 1:] > a[:, :-1]).flatten():
        v = (v << 1) | int(b)
    return v


def _filehash(path):
    import hashlib
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _read_exif(path):
    out = {'dt': None, 'sub': None, 'iso': None, 'fnum': None, 'et': None,
           'fl': None, 'model': None}
    try:
        ex = Image.open(path).getexif()
        out['model'] = ex.get(272) or ex.get(271)
        try:
            ifd = ex.get_ifd(0x8769)
        except Exception:
            ifd = {}
        out['dt'] = ifd.get(36867) or ex.get(306) or ifd.get(306)
        out['sub'] = ifd.get(37521)
        out['iso'] = ifd.get(34855)
        out['fnum'] = ifd.get(33437)
        out['et'] = ifd.get(33434)
        out['fl'] = ifd.get(37386)
    except Exception:
        pass
    for k, v in list(out.items()):
        if v is None or isinstance(v, (int, float, str)):
            continue
        try:
            out[k] = round(float(v), 3)
        except Exception:
            out[k] = str(v)
    if isinstance(out['iso'], float):
        out['iso'] = int(out['iso'])
    return out


def _ts(ex):
    """EXIF 时间 → epoch 秒（含亚秒）。Canon SubSecTime 为百分秒字符串：'48' → +0.48s"""
    d = ex.get('dt')
    if not d or not isinstance(d, str):
        return None
    try:
        t = datetime.datetime.strptime(d.strip()[:19], '%Y:%m:%d %H:%M:%S').timestamp()
    except Exception:
        return None
    s = ex.get('sub')
    if s is not None:
        try:
            t += float('0.' + str(s).strip())
        except Exception:
            pass
    return t


def analyze_one(path, cfg=None):
    """单张照片：曝光 + 锐度 + 指纹 + EXIF（约 0.35s / 45MP）"""
    cfg = cfg or CFG
    t0 = time.time()
    rgb_im, orig = _load(path, cfg['sharp_div'])
    arr = np.asarray(rgb_im)                                      # uint8 HxWx3
    h, w = arr.shape[:2]
    Y = (arr[:, :, 0].astype(np.float32) * 0.299
         + arr[:, :, 1].astype(np.float32) * 0.587
         + arr[:, :, 2].astype(np.float32) * 0.114)

    # ---- 锐度：分区 acutance = mean|lap| / mean|grad|，取最锐的一块
    gx = np.abs(np.diff(Y, axis=1))
    gy = np.abs(np.diff(Y, axis=0))
    grad = np.zeros_like(Y)
    grad[:, :-1] += gx
    grad[:-1, :] += gy
    del gx, gy
    lap = np.abs(-4.0 * Y[1:-1, 1:-1] + Y[:-2, 1:-1] + Y[2:, 1:-1]
                 + Y[1:-1, :-2] + Y[1:-1, 2:])
    G = cfg['grid']
    acuts, texs = [], []
    for i in range(G):
        for j in range(G):
            y0, y1 = i * h // G, (i + 1) * h // G
            x0, x1 = j * w // G, (j + 1) * w // G
            tl = lap[y0:max(y0 + 1, y1 - 1), x0:max(x0 + 1, x1 - 1)]
            tg = grad[y0:y1, x0:x1]
            if tl.size < 400:
                continue
            acuts.append(float(tl.mean()) / (float(tg.mean()) + 1e-6))
            texs.append(float(tg.mean()))
    acuts = np.array(acuts) if acuts else np.array([0.0])
    texs = np.array(texs) if texs else np.array([0.0])
    textured = acuts[texs >= np.median(texs)]
    lapvar = float(lap.var())
    del grad, lap

    # ---- 曝光（用亮度 Y，不用单通道）
    cy0, cy1 = int(h * .2), int(h * .8)
    cx0, cx1 = int(w * .2), int(w * .8)
    Yc = Y[cy0:cy1, cx0:cx1]
    allclip = float((np.minimum(np.minimum(arr[:, :, 0], arr[:, :, 1]),
                                arr[:, :, 2]) >= 250).mean() * 100)
    m = {
        'file': os.path.basename(path),
        'bytes': os.path.getsize(path),
        'orig_w': orig[0], 'orig_h': orig[1],
        'y_mean': round(float(Y.mean()), 2),
        'y_med': round(float(np.median(Y)), 2),
        'y_p01': round(float(np.percentile(Y, 1)), 2),
        'y_p99': round(float(np.percentile(Y, 99)), 2),
        'white_clip': round(float((Y >= 250).mean() * 100), 3),
        'white_clip_c': round(float((Yc >= 250).mean() * 100), 3),
        'allclip': round(allclip, 3),
        'black_clip': round(float((Y <= 4).mean() * 100), 3),
        'black_clip_c': round(float((Yc <= 4).mean() * 100), 3),
        'acut_max': round(float(acuts.max()), 4),
        'acut_med': round(float(np.median(acuts)), 4),
        'acut_tex': round(float(np.median(textured)) if textured.size else 0.0, 4),
        'lapvar': round(lapvar, 2),
        'dhash': _dhash(rgb_im),
        'sha1': _filehash(path),
        'ms': int((time.time() - t0) * 1000),
    }
    del Y, Yc, arr, rgb_im
    m['ex'] = _read_exif(path)
    m['ts'] = _ts(m['ex'])
    return m


def analyze_folder(folder, cfg=None, workers=None, limit=None):
    cfg = cfg or CFG
    allf = sorted(f for f in os.listdir(folder)
                  if f.lower().endswith(JPG_EXT) and os.path.isfile(os.path.join(folder, f)))
    if limit:
        allf = allf[:limit]
    if not allf:
        return []
    paths = [os.path.join(folder, f) for f in allf]
    workers = max(1, min(workers or cfg['workers'], len(paths), os.cpu_count() or 4))
    t0 = time.time()
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(analyze_one, paths, [cfg] * len(paths), chunksize=2):
            rows.append(r)
    el = time.time() - t0
    log('  指标：%d 张 %.1fs（%.0f ms/张，%d 进程）'
        % (len(rows), el, el * 1000 / max(1, len(rows)), workers))
    return rows


# ------------------------------------------------------------------ 分组与判定
def _ham(a, b):
    return bin(a ^ b).count('1')


def group_rows(rows, cfg=None):
    """连拍/相似分组 + 完全重复检测。返回 groups(list of list[file])"""
    cfg = cfg or CFG
    n = len(rows)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    idx = sorted(range(n), key=lambda i: (rows[i]['ts'] if rows[i]['ts'] else 0, rows[i]['file']))
    for k, i in enumerate(idx):
        for j in idx[k + 1:]:
            ti, tj = rows[i]['ts'], rows[j]['ts']
            if ti and tj and (tj - ti) > cfg['burst_gap']:
                break                                   # 已按时间排序，后面的更远
            if _ham(rows[i]['dhash'], rows[j]['dhash']) <= cfg['burst_ham']:
                union(i, j)
    buckets = {}
    for i in range(n):
        buckets.setdefault(find(i), []).append(i)
    groups = []
    for root, mem in buckets.items():
        if len(mem) < 2:
            continue
        mem.sort(key=lambda i: (rows[i]['ts'] or 0, rows[i]['file']))
        groups.append([rows[i]['file'] for i in mem])
    groups.sort(key=lambda g: g[0])
    return groups


def _expo_penalty(m, cfg):
    """曝光健康度惩罚 0~1（越大越差）"""
    p = 0.0
    p += min(1.0, m['white_clip_c'] / max(0.001, cfg['over_subject'] * 2)) * 0.45
    p += min(1.0, m['black_clip'] / max(0.001, cfg['crush_pct'] * 2)) * 0.30
    p += min(1.0, abs(m['y_mean'] - 115.0) / 115.0) * 0.25
    return min(1.0, p)


def _norm(vals):
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return [0.5] * len(vals)
    return [(v - lo) / (hi - lo) for v in vals]


def score_rows(rows, groups, cfg=None):
    """给每行加 flags / group / best / score；返回 report dict"""
    cfg = cfg or CFG
    by = {r['file']: r for r in rows}
    for r in rows:
        r['flags'] = []
        r['group'] = None
        r['best'] = False
        r['score'] = None

    # 逐张判定（绝对阈值）
    for r in rows:
        if r['white_clip_c'] >= cfg['over_subject']:
            r['flags'].append('over_subject')
        elif r['white_clip'] >= cfg['over_global']:
            r['flags'].append('over_global')          # 多半是天空/水面高光溢出，正常
        has_highlight = r['y_p99'] >= cfg['dark_p99']      # 有亮部 → 高反差，不是欠曝
        if not has_highlight and (r['y_mean'] <= cfg['dark_mean']
                                  or r['black_clip'] >= cfg['dark_black']):
            r['flags'].append('dark')
        elif r['black_clip'] >= cfg['crush_pct']:
            r['flags'].append('crush')                     # 暗部堆死，仅提示
        if r['acut_max'] < cfg['soft_abs']:
            r['flags'].append('soft')                 # 弱提示
    # 完全重复：文件字节完全一致（sha1），零误判；近乎相同的连拍帧交给连拍组处理
    seen = {}
    for r in rows:
        h = r.get('sha1')
        if not h:
            continue
        if h in seen:
            if 'dup' not in r['flags']:
                r['flags'].append('dup')
            r['dup_of'] = seen[h]
        else:
            seen[h] = r['file']

    # 组内打分（相对比较）
    out_groups = []
    for gi, g in enumerate(groups):
        mem = [by[f] for f in g]
        z_sharp = _norm([m['acut_max'] for m in mem])
        z_tex = _norm([m['acut_tex'] for m in mem])
        z_expo = [1.0 - _expo_penalty(m, cfg) for m in mem]
        for k, m in enumerate(mem):
            m['group'] = gi
            m['score'] = round(100.0 * (0.55 * z_sharp[k] + 0.25 * z_tex[k] + 0.20 * z_expo[k]), 1)
        best = max(range(len(mem)), key=lambda k: (mem[k]['score'], mem[k]['acut_tex']))
        mem[best]['best'] = True
        gb = mem[best]
        for k, m in enumerate(mem):
            if k != best:
                if 'burst_alt' not in m['flags']:
                    m['flags'].append('burst_alt')
                if gb['acut_max'] > 0 and m['acut_max'] < gb['acut_max'] * cfg['soft_rel']:
                    if 'soft' not in m['flags']:
                        m['flags'].append('soft')
        acs = [m['acut_max'] for m in mem]
        spread = (max(acs) - min(acs)) / max(max(acs), 1e-6)     # 组内相对锐度差
        out_groups.append({
            'id': gi,
            'files': g,
            'best': gb['file'],
            'best_acut': gb['acut_max'],
            'spread': round(spread, 4),
            'uniform': spread < 0.05,        # 差异过小 → 任选其一即可
            'scores': {m['file']: m['score'] for m in mem},
        })
    return out_groups


# ------------------------------------------------------------------ 报告
def _thumb(src, dst, size, quality):
    im = Image.open(src)
    try:
        im.draft('RGB', (size * 2, size * 2))
    except Exception:
        pass
    im = im.convert('RGB')
    im.thumbnail((size, size), Image.BILINEAR)
    im.save(dst, 'JPEG', quality=quality)


def _flags_zh(r):
    return '、'.join(FLAG_ZH.get(f, f) for f in r['flags']) or '正常'


def build_report(folder, rows, groups, outdir, cfg=None):
    cfg = cfg or CFG
    os.makedirs(outdir, exist_ok=True)
    thdir = os.path.join(outdir, 'thumbs')
    os.makedirs(thdir, exist_ok=True)
    for r in rows:
        dst = os.path.join(thdir, os.path.splitext(r['file'])[0] + '.jpg')
        if not os.path.exists(dst):
            try:
                _thumb(os.path.join(folder, r['file']), dst, cfg['thumb'], cfg['jpg_quality'])
            except Exception as e:
                r['thumb_error'] = str(e)
        r['thumb'] = 'thumbs/' + os.path.basename(dst)

    counts = {}
    for r in rows:
        for f in r['flags']:
            counts[f] = counts.get(f, 0) + 1
    kinds = {}
    for r in rows:
        kk = kind_key(r.get('kind'))
        kinds[kk] = kinds.get(kk, 0) + 1
    payload = {
        'folder': os.path.abspath(folder),
        'generated': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'cfg': {k: v for k, v in cfg.items()},
        'total': len(rows),
        'groups': groups,
        'counts': counts,
        'kinds': kinds,
        'rows': rows,
    }
    jp = os.path.join(outdir, '质量报告.json')
    json.dump(payload, open(jp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    hp = os.path.join(outdir, '质量报告.html')
    open(hp, 'w', encoding='utf-8').write(render_html(payload, cfg))
    return jp, hp, payload


CSS = """
body{background:#141416;color:#e8e8ea;font:14px/1.6 "Microsoft YaHei",system-ui,sans-serif;
     margin:0;padding:24px 28px 60px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:34px 0 12px;
   border-left:4px solid #ffc848;padding-left:10px}
.sub{color:#9a9aa2;font-size:13px} .kv{color:#9a9aa2;font-size:12px}
.bad{color:#ff7b72} .warn{color:#e3b341} .ok{color:#7ee787} .dim{color:#7c7c85}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;
      background:#2a2a30;margin-right:6px}
.pill.b{background:#4a1d1d;color:#ff9d94} .pill.w{background:#453a13;color:#ffd76e}
.pill.g{background:#173a22;color:#7ee787}
.group{background:#1c1c20;border:1px solid #2c2c33;border-radius:10px;padding:12px 14px;
       margin-bottom:14px}
.gtitle{font-weight:600;margin-bottom:8px}
.row{display:flex;flex-wrap:wrap;gap:10px}
figure{margin:0;width:196px;background:#232329;border:2px solid transparent;border-radius:8px;
       padding:6px;overflow:hidden}
figure.best{border-color:#ffc848;background:#2a2718}
figure img{width:100%;display:block;border-radius:4px}
figcaption{font-size:11px;color:#a8a8b0;margin-top:4px;word-break:break-all}
figure.best figcaption{color:#ffd76e}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid #2a2a30;vertical-align:middle}
th{color:#9a9aa2;font-weight:500}
td img{height:44px;border-radius:3px;display:block}
"""


def render_html(payload, cfg):
    rows, groups = payload['rows'], payload['groups']
    by = {r['file']: r for r in rows}
    cnt = payload['counts']
    c = lambda k: cnt.get(k, 0)
    h = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
         '<title>质量报告 · %s</title><style>%s</style></head><body>'
         % (os.path.basename(payload['folder'].rstrip('\\/')), CSS)]
    h.append('<h1>照片质量筛查 · %s</h1>' % os.path.basename(payload['folder'].rstrip('\\/')))
    h.append('<div class="sub">%s ｜ 共 %d 张 ｜ 连拍组 %d 组 ｜ 生成 %s</div>'
             % (payload['folder'], payload['total'], len(groups), payload['generated']))
    h.append('<div style="margin-top:10px">'
             '<span class="pill b">主体过曝 %d</span>'
             '<span class="pill w">高光溢出 %d</span>'
             '<span class="pill b">欠曝/死黑 %d</span>'
             '<span class="pill w">暗部死黑 %d</span>'
             '<span class="pill w">低锐度(待确认) %d</span>'
             '<span class="pill w">连拍备选 %d</span>'
             '<span class="pill b">完全重复 %d</span>'
             '<span class="pill g">正常 %d</span> '
             '<span class="pill">人像 %d ｜ 风景 %d ｜ 未判定 %d</span></div>'
             % (c('over_subject'), c('over_global'), c('dark'), c('crush'), c('soft'),
                c('burst_alt'), c('dup'),
                sum(1 for r in rows if not r['flags']),
                payload.get('kinds', {}).get('portrait', 0),
                payload.get('kinds', {}).get('landscape', 0),
                payload.get('kinds', {}).get('none', 0)))

    if groups:
        h.append('<h2>连拍组 · 组内选最优（★ = 建议保留）</h2>')
        for g in groups:
            uni = '（组内锐度差异 <5%%，任选其一即可）' if g.get('uniform') else ''
            h.append('<div class="group"><div class="gtitle">连拍组 %d ｜ %d 张 ｜ '
                     '最优 <span class="ok">%s</span> ｜ 最锐 acut_max=%.3f <span class="dim">%s</span>'
                     '</div><div class="row">'
                     % (g['id'] + 1, len(g['files']), g['best'], g['best_acut'], uni))
            for f in g['files']:
                r = by[f]
                kb = ('<span class="pill">%s</span>' % KIND_ZH.get(r.get('kind'), '?')
                      if r.get('kind') is not None else '')
                h.append('<figure class="%s"><img src="%s" loading="lazy"><figcaption>%s%s %s'
                         '<br><span class="kv">评分 %s ｜ acut %.2f ｜ 亮度 %.0f ｜ 死白 %.1f%%</span>'
                         '</figcaption></figure>'
                         % ('best' if r['best'] else '', r['thumb'],
                            '★ ' if r['best'] else '', f, kb, r['score'],
                            r['acut_max'], r['y_mean'], r['white_clip']))
            h.append('</div></div>')

    order = ['over_subject', 'dark', 'crush', 'soft', 'over_global', 'dup']
    prob = [r for r in rows if r['flags'] and 'burst_alt' not in r['flags']]
    prob.sort(key=lambda r: (min([order.index(f) for f in r['flags'] if f in order] or [9]),
                             -r['white_clip'], r['y_mean']))
    h.append('<h2>问题清单 · %d 张（不含连拍备选）</h2>' % len(prob))
    if not prob:
        h.append('<div class="dim">没有检出问题照片。</div>')
    else:
        h.append('<table><tr><th></th><th>文件</th><th>类型</th><th>判定</th><th>亮度Y</th>'
                 '<th>死白%</th><th>中心死白%</th><th>死黑%</th><th>acut_max</th></tr>')
        for r in prob:
            pills = ''.join('<span class="pill %s">%s</span>'
                            % ('b' if f in ('over_subject', 'dark', 'dup') else 'w',
                               FLAG_ZH.get(f, f)) for f in r['flags'])
            h.append('<tr><td><img src="%s"></td><td>%s</td><td>%s</td><td>%s</td><td>%.0f</td>'
                     '<td>%.2f</td><td>%.2f</td><td>%.2f</td><td>%.3f</td></tr>'
                     % (r['thumb'], r['file'], KIND_ZH.get(r.get('kind'), '—'), pills, r['y_mean'],
                        r['white_clip'], r['white_clip_c'], r['black_clip'], r['acut_max']))
        h.append('</table>')

    h.append('<h2>判据说明（阈值可在 qa.py 顶部 CFG 里改）</h2><div class="kv">'
             '· 主体过曝：中心 60%% 区域 亮度Y≥250 的像素占比 ≥ %.1f%%<br>'
             '· 高光溢出：全图 亮度Y≥250 占比 ≥ %.1f%%（多为天空/水面，一般可接受，仅提示）<br>'
             '· 欠曝/死黑：全图 p99 亮度 < %.0f（说明没有亮部）且 平均亮度 ≤ %.0f 或 全黑占比 ≥ %.1f%%<br>'
             '· 暗部死黑(高反差)：全黑像素占比 ≥ %.1f%%，但画面有亮部（阴影堆死，一般不算废片，仅提示）<br>'
             '· 低锐度：acut_max &lt; %.2f（绝对，弱提示）；或组内低于最优的 %.0f%%（连拍内更可靠）<br>'
             '· 连拍：EXIF 时间差 ≤ %.0fs 且 感知哈希汉明距离 ≤ %d；组内按 0.55×最锐 + 0.25×纹理区锐度 + 0.20×曝光 打分<br>'
             '· 全部本地计算，图片不上传、不调用任何在线模型。'
             '</div></body></html>'
             % (cfg['over_subject'], cfg['over_global'],
                cfg['dark_p99'], cfg['dark_mean'], cfg['dark_black'],
                cfg['crush_pct'], cfg['soft_abs'], cfg['soft_rel'] * 100,
                cfg['burst_gap'], cfg['burst_ham']))
    return ''.join(h)


# ------------------------------------------------------------------ 落地（移动文件）
MOVE_PRIORITY = [('dup', '重复'), ('burst_alt', '连拍备选'), ('over_subject', '过曝'),
                 ('dark', '死黑'), ('soft', '低锐度')]


def plan_moves(rows, rules):
    """返回 [(file, 类别目录名, 触发的flag)]"""
    plan = []
    for r in rows:
        for flag, zh in MOVE_PRIORITY:
            if flag in r['flags'] and flag in rules:
                plan.append((r['file'], zh, flag))
                break
    return plan


def do_moves(folder, plan, apply=False, prefix='_待筛'):
    base = os.path.join(folder, prefix)
    done, skipped = [], []
    for f, zh, flag in plan:
        src = os.path.join(folder, f)
        if not os.path.isfile(src):
            skipped.append((f, '源文件不存在'))
            continue
        if not apply:
            done.append((f, os.path.join(base, zh)))
            continue
        dstdir = os.path.join(base, zh)
        os.makedirs(dstdir, exist_ok=True)
        stem, ext = os.path.splitext(f)
        dst = os.path.join(dstdir, f)
        k = 1
        while os.path.exists(dst):
            dst = os.path.join(dstdir, '%s_%d%s' % (stem, k, ext))
            k += 1
        try:
            shutil.move(src, dst)
            done.append((f, dst))
        except Exception as e:
            skipped.append((f, str(e)))
    return done, skipped


# ------------------------------------------------------------------ 合并流程：质量筛查 + 人像分类
def classify_rows(rows, folder, cfg=None, workers=None, log_fn=None):
    """给每行加 kind（True=人像 / False=风景 / None=未判定）。本地 Ollama 视觉，全离线、0 云端 token。"""
    cfg = cfg or CFG
    if classify is None:
        if log_fn:
            log_fn('  !! classify.py 不可用，跳过人像/风景分类')
        return {}
    if not classify.server_ok():
        if log_fn:
            log_fn('  !! 本地 Ollama 视觉模型没在跑，跳过分类（质量筛查不受影响）')
        for r in rows:
            r['kind'] = None
        return {}
    paths = [os.path.join(folder, r['file']) for r in rows]
    t0 = time.time()

    def prog(i, n, name, res):
        if log_fn and (i % 20 == 0 or i == n):
            log_fn('    [本地模型] %d/%d %s -> %s'
                   % (i, n, name, KIND_ZH.get(res.get('portrait'), '未判定')))

    kinds = classify.classify_paths(paths, workers=workers or cfg.get('vlm_workers', 4), progress=prog)
    for r in rows:
        k = kinds.get(r['file']) or {}
        r['kind'] = k.get('portrait')
        r['kind_reason'] = k.get('reason', '')
    el = time.time() - t0
    np_ = sum(1 for r in rows if r['kind'] is True)
    nl = sum(1 for r in rows if r['kind'] is False)
    if log_fn:
        log_fn('  本地模型分类：人像 %d、风景 %d、未判定 %d ｜ 用时 %.1fs（%.2fs/张）｜ 云端 token: 0'
               % (np_, nl, len(rows) - np_ - nl, el, el / max(1, len(rows))))
    return kinds


def _move_files(folder, files, dstdir, apply=True):
    done, skipped = [], []
    for f in files:
        src = os.path.join(folder, f)
        if not os.path.isfile(src):
            skipped.append((f, '源文件不存在'))
            continue
        if not apply:
            done.append((f, os.path.join(dstdir, f)))
            continue
        os.makedirs(dstdir, exist_ok=True)
        stem, ext = os.path.splitext(f)
        dst = os.path.join(dstdir, f)
        k = 1
        while os.path.exists(dst):
            dst = os.path.join(dstdir, '%s_%d%s' % (stem, k, ext))
            k += 1
        try:
            shutil.move(src, dst)
            done.append((f, dst))
        except Exception as e:
            skipped.append((f, str(e)))
    return done, skipped


def review_folder(folder, portrait_dir=None, cfg=None, workers=None, limit=None, outdir=None,
                  use_model=True, move_portraits=False, apply_rules=None, log_fn=None):
    """一次过：CPU 指标 → 分组判定 →（可选）本地模型分类 → 合并报告 →（可选）落地移动。

    返回 {'total','groups','counts','kinds','report','moved_portraits','moved_bad'}
    """
    log_fn = log_fn or log
    cfg = cfg or CFG
    rows = analyze_folder(folder, cfg, workers=workers, limit=limit)
    if not rows:
        return {}
    log_fn('  分组 + 判定（曝光/锐度/重复）')
    groups = score_rows(rows, group_rows(rows, cfg), cfg)
    if use_model:
        log_fn('  本地模型分类（人像/风景，宫格批量 9 张/次 ≈1.2s/张）')
        classify_rows(rows, folder, cfg, workers=cfg.get('vlm_workers', 4), log_fn=log_fn)
    else:
        for r in rows:
            r['kind'] = None
    outdir = outdir or _choose_out(folder, None)
    log_fn('  生成合并报告')
    jp, hp, payload = build_report(folder, rows, groups, outdir, cfg)
    res = {'total': len(rows), 'groups': len(groups), 'counts': payload['counts'],
           'kinds': payload['kinds'], 'report': hp, 'json': jp,
           'moved_portraits': [], 'moved_bad': []}
    if portrait_dir:
        por = [r['file'] for r in rows if r.get('kind') is True]
        if por:
            done, skipped = _move_files(folder, por, portrait_dir, apply=move_portraits)
            res['moved_portraits'] = [f for f, _ in done]
            log_fn('  %s %d 张人像 -> %s'
                   % ('已移动' if move_portraits else '将移动', len(done), portrait_dir))
    if apply_rules:
        plan = plan_moves(rows, apply_rules)
        if plan:
            done, skipped = _move_files(folder, [p[0] for p in plan],
                                       os.path.join(folder, '_待筛'), apply=True)
            res['moved_bad'] = [f for f, _ in done]
    return res


# ------------------------------------------------------------------ CLI
def _choose_out(folder, out):
    if out:
        return out
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    name = os.path.basename(os.path.abspath(folder).rstrip('\\/')) or 'photos'
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'state', 'qa',
                        '%s-%s' % (name, stamp))


def _run_analysis(folder, args, cfg):
    log('[1/3] 计算指标（曝光 / 锐度 / 指纹）')
    rows = analyze_folder(folder, cfg, workers=args.workers, limit=args.limit)
    if not rows:
        log('  !! 该文件夹没有 JPG')
        return None
    log('[2/3] 连拍分组 + 逐张判定')
    groups = group_rows(rows, cfg)
    groups = score_rows(rows, groups, cfg)
    counts = {}
    for r in rows:
        for f in r['flags']:
            counts[f] = counts.get(f, 0) + 1
    kinds = {}
    for r in rows:
        kk = kind_key(r.get('kind'))
        kinds[kk] = kinds.get(kk, 0) + 1
    log('  连拍组 %d 组（涉及 %d 张）'
        % (len(groups), sum(len(g['files']) for g in groups)))
    log('  判定：' + '、'.join('%s %d' % (FLAG_ZH.get(k, k), v) for k, v in counts.items() if v)
        if counts else '  判定：无问题')
    log('[3/3] 生成报告')
    outdir = _choose_out(folder, args.out)
    jp, hp, payload = build_report(folder, rows, groups, outdir, cfg)
    log('  JSON: %s' % jp)
    log('  HTML: %s' % hp)
    return rows, groups, outdir, hp


def cmd_scan(args, cfg):
    folder = args.folder
    if not os.path.isdir(folder):
        log('!! 文件夹不存在: %s' % folder)
        return 2
    t0 = time.time()
    r = _run_analysis(folder, args, cfg)
    if not r:
        return 1
    rows, groups, outdir, hp = r
    log('完成，用时 %.1fs。报告：%s' % (time.time() - t0, hp))
    log('提示：用浏览器打开上面的 HTML 可逐组人工复核；满意后再跑 apply 落盘。')
    return 0


def cmd_review(args, cfg):
    folder = args.folder
    if not os.path.isdir(folder):
        log('!! 文件夹不存在: %s' % folder)
        return 2
    t0 = time.time()
    rules = None
    if args.apply and args.rules:
        RULE_MAP = {'over': 'over_subject', 'burst': 'burst_alt', 'dark': 'dark',
                    'soft': 'soft', 'dup': 'dup'}
        raw = set(x.strip() for x in args.rules.split(',') if x.strip())
        if 'all' in raw:
            raw = set(RULE_MAP)
        rules = {RULE_MAP[x] for x in raw if x in RULE_MAP}
    por = args.portrait_dir or os.path.join(folder, '人像')
    log('模式：%s ｜ 本地模型：%s'
        % ('落盘' if (args.apply or args.move_portraits) else 'dry-run（只出报告）',
           '关' if args.no_model else '开（人像/风景）'))
    r = review_folder(folder, portrait_dir=por, cfg=cfg, workers=args.workers,
                      limit=args.limit, outdir=args.out, use_model=not args.no_model,
                      move_portraits=args.move_portraits, apply_rules=rules)
    if not r:
        log('!! 没有可处理的 JPG')
        return 1
    log('')
    log('共 %d 张 ｜ 连拍组 %d 组 ｜ 类型：人像 %s、风景 %s、未判定 %s'
        % (r['total'], r['groups'], r['kinds'].get('portrait', 0),
           r['kinds'].get('landscape', 0), r['kinds'].get('none', 0)))
    if r['counts']:
        log('问题：' + '、'.join('%s %d' % (FLAG_ZH.get(k, k), v)
                               for k, v in r['counts'].items() if v))
    log('HTML 报告：%s' % r['report'])
    log('总用时 %.1fs' % (time.time() - t0))
    return 0


def cmd_apply(args, cfg):
    folder = args.folder
    if not os.path.isdir(folder):
        log('!! 文件夹不存在: %s' % folder)
        return 2
    RULE_MAP = {'over': 'over_subject', 'burst': 'burst_alt', 'dark': 'dark',
                'soft': 'soft', 'dup': 'dup'}
    raw_rules = set(x.strip() for x in (args.rules or 'over,dark,dup').split(',') if x.strip())
    if 'all' in raw_rules:
        raw_rules = {'over', 'dark', 'soft', 'dup', 'burst'}
    bad = raw_rules - set(RULE_MAP)
    if bad:
        log('!! 未知规则: %s（可选 over,dark,soft,dup,burst）' % ','.join(sorted(bad)))
        return 2
    rules = {RULE_MAP[x] for x in raw_rules}
    log('规则：%s ｜ 模式：%s' % (','.join(sorted(rules)), '执行移动' if args.apply else 'dry-run'))
    r = _run_analysis(folder, args, cfg)
    if not r:
        return 1
    rows, groups, outdir, hp = r
    plan = plan_moves(rows, rules)
    if not plan:
        log('没有需要移动的文件。')
        return 0
    done, skipped = do_moves(folder, plan, apply=args.apply, prefix=args.prefix)
    log('')
    for f, dst in done:
        log('  %s  %s' % ('移动' if args.apply else '将移动', f))
    if skipped:
        for f, why in skipped:
            log('  跳过 %s（%s）' % (f, why))
    log('')
    log('%s %d 张 -> %s\\%s\\<类别>\\' % ('已移动' if args.apply else '计划移动',
                                       len(done), folder, args.prefix))
    if not args.apply:
        log('这是 dry-run：确认无误后加 --apply 真正移动。文件只会被移动，不会被删除。')
    return 0


def cmd_doctor(args, cfg):
    ok = True
    log('Python: %s' % sys.version.split()[0])
    try:
        import numpy
        log('numpy: %s  PIL: %s' % (numpy.__version__, Image.__version__))
    except Exception as e:
        ok = False
        log('!! numpy/PIL 缺失: %s' % e)
    try:
        from PIL import Image as I
        log('CPU 核数: %s' % os.cpu_count())
    except Exception:
        pass
    log('默认参数：锐度半分辨率=%s 连拍间隔=%.0fs 汉明阈值=%d'
        % (cfg['sharp_div'] == 2, cfg['burst_gap'], cfg['burst_ham']))
    log('自检: %s' % ('OK' if ok else 'FAILED'))
    return 0 if ok else 1


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        description='照片质量筛查 + 连拍选优（纯本地 CPU，不上传图片）')
    ap.add_argument('cmd', choices=['scan', 'apply', 'review', 'doctor'])
    ap.add_argument('folder', nargs='?', help='JPG 文件夹（通常是 <日期>\\jpg导出）')
    ap.add_argument('--limit', type=int, default=None, help='只处理前 N 张（测试用）')
    ap.add_argument('--workers', type=int, default=CFG['workers'])
    ap.add_argument('--out', default=None, help='报告输出目录')
    ap.add_argument('--rules', default='over,dark,dup',
                    help='apply 的规则：burst,dup,over,dark,soft（默认不含 soft）')
    ap.add_argument('--apply', action='store_true', help='真正移动文件（默认 dry-run）')
    ap.add_argument('--prefix', default='_待筛', help='移动目标子目录名（默认 _待筛）')
    ap.add_argument('--cfg-set', default=None, help='临时覆盖配置，如 dark_mean=55,soft_abs=1.4')
    ap.add_argument('--no-model', action='store_true', help='review 时不跑本地视觉模型（只做质量筛查）')
    ap.add_argument('--move-portraits', action='store_true', help='review 时把判定为人像的移到 人像/')
    ap.add_argument('--portrait-dir', default=None, help='review 的人像目标目录（默认 <文件夹>\\人像）')
    args = ap.parse_args(argv)

    cfg = dict(CFG)
    if args.cfg_set:
        for kv in args.cfg_set.split(','):
            if '=' in kv:
                k, v = kv.split('=', 1)
                k, v = k.strip(), v.strip()
                try:
                    cfg[k] = float(v) if '.' in v else int(v)
                except Exception:
                    cfg[k] = v
    if args.cmd == 'doctor':
        return cmd_doctor(args, cfg)
    if not args.folder:
        ap.error('scan/apply 需要 <文件夹> 参数')
    if args.cmd == 'scan':
        return cmd_scan(args, cfg)
    if args.cmd == 'review':
        return cmd_review(args, cfg)
    return cmd_apply(args, cfg)


if __name__ == '__main__':
    sys.exit(main())
