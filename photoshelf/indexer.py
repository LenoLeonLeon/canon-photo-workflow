# -*- coding: utf-8 -*-
"""photoshelf 索引构建器：把一个日期文件夹里的照片分析成前端要的 index.json

一次索引完成：
  1. CPU 指标（曝光/锐度/指纹）—— 并行，约 0.3s/张
  2. 素材识别：长曝光(星空)、延时序列、包围曝光 —— 这类不送模型评分
  3. 连拍分组 + 组内选优 + 问题判定（复用 qa.py）
  4. 人像/风景分类（本地 Ollama 视觉，宫格 9 张批量）
  5. 人像的人脸评分（人脸数/睁眼/表情/脸部清晰度/综合分）
  6. 缩略图（320px）

产出：state/shelf/<date>/index.json + thumbs/<id>.jpg
"""
import os, sys, re, json, time, glob, shutil, threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                '..', 'scripts')))
import qa
import classify
import xmp

HERE = os.path.dirname(os.path.abspath(__file__))
PICTURES = os.environ.get('PHOTOWF_PICTURES') or os.path.expanduser(r'~\Pictures')
STATE = os.path.normpath(os.path.join(HERE, '..', 'state', 'shelf'))
JPG_SUB = 'jpg导出'
POR_SUB = '人像'
SPECIAL_SUB = '_素材'
DATE_RE = re.compile(r'^\d{4}_\d{2}_\d{2}$')
JPG_EXT = ('.jpg', '.jpeg')

# 素材识别阈值
# 分组策略（2026-11-08 第二版：把「隔几秒又拍一张」的相似场景也归到一组）
GROUP_FAST_GAP = 10.0      # 连拍：相邻 ≤10s
GROUP_FAST_HAM = 20        # 连拍：dHash 汉明 ≤20
GROUP_WIDE_GAP = 180.0     # 相似场景：相邻 ≤180s（同一机位隔一两分钟再拍）
GROUP_WIDE_HAM = 16        # 相似场景：更严格的相似度，避免把不同景强行合并
LONG_EXPOSURE_S = 8.0      # 快门 >= 8s 视为星空/长曝光素材（用户口径）
TIMELAPSE_MIN = 8          # 同参数连续 >= 8 张视为延时序列
TIMELAPSE_GAP = 20.0       # 延时帧间隔上限（秒）
BRACKET_GAP = 4.0          # 包围曝光帧间隔上限（秒）


# ------------------------------------------------------------------ 目录
def list_dates():
    out = []
    if not os.path.isdir(PICTURES):
        return out
    for n in sorted(os.listdir(PICTURES)):
        p = os.path.join(PICTURES, n)
        if os.path.isdir(p) and DATE_RE.match(n):
            out.append(n)
    return out


def date_dir(date):
    return os.path.join(PICTURES, date)


def shelf_dir(date):
    return os.path.join(STATE, date)


def index_path(date):
    return os.path.join(shelf_dir(date), 'index.json')


def load_index(date):
    p = index_path(date)
    if not os.path.isfile(p):
        return None
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:
        return None


def save_index(idx):
    d = shelf_dir(idx['date'])
    os.makedirs(d, exist_ok=True)
    tmp = index_path(idx['date']) + '.tmp'
    json.dump(idx, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.replace(tmp, index_path(idx['date']))


# ------------------------------------------------------------------ 收集文件
def collect(date):
    """返回 [{id, jpg_rel, path, folder}]，以及 cr3 映射"""
    root = date_dir(date)
    items, cr3 = [], {}
    if os.path.isdir(root):
        for f in os.listdir(root):
            if f.lower().endswith('.cr3'):
                cr3[os.path.splitext(f)[0].upper()] = f
    for sub in (JPG_SUB, POR_SUB):
        d = os.path.join(root, sub)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.lower().endswith(JPG_EXT):
                continue
            stem = os.path.splitext(f)[0]
            items.append({
                'id': stem,
                'jpg': '%s/%s' % (sub, f),
                'path': os.path.join(d, f),
                'folder': sub,
                'cr3': cr3.get(stem.upper()),
            })
    # 日期文件夹根目录下的 JPG（相机/ACR 直出的，没走 jpg导出）也索引进来：
    # 用户 2026-11-27 要「不导出 JPG 直接给风景评分」，这些原片就是评分对象。
    for f in sorted(os.listdir(root)):
        if not f.lower().endswith(JPG_EXT):
            continue
        p = os.path.join(root, f)
        if not os.path.isfile(p):
            continue
        stem = os.path.splitext(f)[0]
        items.append({
            'id': stem,
            'jpg': f,
            'path': p,
            'folder': '.',
            'cr3': cr3.get(stem.upper()),
        })
    return items, cr3


# ------------------------------------------------------------------ 素材识别
def _num(v, d=0.0):
    try:
        return float(v)
    except Exception:
        return d


def detect_special(rows):
    """给 rows 打 special 标记：timelapse > bracket > star"""
    for r in rows:
        r['special'] = None

    def key_par(r):
        e = r['exif']
        return (round(_num(e.get('et'), 0), 4), round(_num(e.get('fnum'), 0), 1),
                int(_num(e.get('iso'), 0)), round(_num(e.get('fl'), 0), 0))

    srt = sorted(rows, key=lambda r: r['ts'] or 0)

    # --- 延时序列：同参数连续 >= 8 张
    run = [srt[0]] if srt else []
    for prev, cur in zip(srt, srt[1:]):
        gap = (cur['ts'] or 0) - (prev['ts'] or 0)
        if key_par(cur) == key_par(prev) and 0 < gap <= TIMELAPSE_GAP:
            run.append(cur)
        else:
            if len(run) >= TIMELAPSE_MIN:
                for r in run:
                    r['special'] = 'timelapse'
            run = [cur]
    if len(run) >= TIMELAPSE_MIN:
        for r in run:
            r['special'] = 'timelapse'

    # --- 包围曝光：连拍 3~5 张，同 f/ISO/焦距，快门呈阶梯
    for i in range(len(srt) - 2):
        if any(srt[i + k]['special'] for k in range(3)):
            continue
        g = srt[i:i + 3]
        if any((g[k + 1]['ts'] or 0) - (g[k]['ts'] or 0) > BRACKET_GAP for k in range(2)):
            continue
        e = [r['exif'] for r in g]
        if len({round(_num(x.get('fnum')), 1) for x in e}) != 1:
            continue
        if len({int(_num(x.get('iso'))) for x in e}) != 1:
            continue
        if max(_num(x.get('fl')) for x in e) - min(_num(x.get('fl')) for x in e) > 1:
            continue
        et = [_num(x.get('et')) for x in e]
        # 单调 + 相邻比值在 1.15~3 之间，或 1/1.3/2 倍阶梯
        mono = (et[0] < et[1] < et[2]) or (et[0] > et[1] > et[2])
        ratios = [max(a, b) / max(1e-6, min(a, b)) for a, b in zip(et, et[1:])]
        if mono and all(1.15 <= x <= 3.0 for x in ratios):
            for r in g:
                r['special'] = 'bracket'

    # --- 长曝光（星空/夜拍/流水）：快门 >= 1s
    for r in srt:
        if r['special']:
            continue
        if _num(r['exif'].get('et')) >= LONG_EXPOSURE_S:
            r['special'] = 'star'
    return rows


# ------------------------------------------------------------------ 场景分组（连拍 + 相似场景）
GROUP_MAX_SPAN = 300.0     # 一个场景组最多跨 5 分钟，防止一路链下去把半天都并成一组


def group_scenes(rows):
    """按拍摄时间**顺序**聚类（贪心，不跨度过长），返回 [{files, kind, max_gap, span_s}]

    相邻两张归为一组的条件（满足其一）：
      · 连拍：间隔 ≤10s 且 dHash 汉明 ≤20
      · 相似场景：间隔 ≤180s 且汉明 ≤14（同一机位隔一两分钟补拍）
    并且整组跨度不超过 300s；不满足就切新组。
    """
    srt = sorted(rows, key=lambda r: (r['ts'] or 0, r['file']))
    if not srt:
        return []

    def ham(a, b):
        return bin(a ^ b).count('1')

    def joinable(prev, cur, span):
        gap = (cur['ts'] or 0) - (prev['ts'] or 0)
        if gap < 0 or gap > GROUP_WIDE_GAP:
            return False
        if span > GROUP_MAX_SPAN:
            return False
        h = ham(prev['dhash'], cur['dhash'])
        if gap <= GROUP_FAST_GAP and h <= GROUP_FAST_HAM:
            return True
        return gap <= GROUP_WIDE_GAP and h <= GROUP_WIDE_HAM

    out, cur = [], [srt[0]]
    for r in srt[1:]:
        span = (r['ts'] or 0) - (cur[0]['ts'] or 0)
        if joinable(cur[-1], r, span):
            cur.append(r)
        else:
            out.append(cur)
            cur = [r]
    out.append(cur)

    res = []
    for mem in out:
        if len(mem) < 2:
            continue
        ts = [(m['ts'] or 0) for m in mem]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        max_gap = max(gaps) if gaps else 0
        res.append({'files': [m['file'] for m in mem],
                    'kind': 'burst' if min(gaps or [999]) <= GROUP_FAST_GAP else 'similar',
                    'max_gap': round(max_gap, 1),
                    'span_s': round(ts[-1] - ts[0], 1)})
    return res


# ------------------------------------------------------------------ 分桶（前端一级 tab）
BUCKETS = ('landscape', 'portrait', 'star', 'timelapse', 'unknown')


def abs_quality(r):
    """没有连拍组可比时的绝对质量分（0~100）：曝光健康 + 全局锐度水平。
    单张人像/风景都需要一个可比的分，否则界面显示空分、也没法因闭眼扣分。"""
    s = 100.0
    flags = set(r.get('flags') or [])
    for f, pen in (('over_subject', 30), ('dark', 30), ('crush', 12), ('soft', 10), ('dup', 35)):
        if f in flags:
            s -= pen
    y = r.get('y_mean') or 0
    if y < 45:
        s -= min(15.0, (45 - y) * 0.4)
    elif y > 225:
        s -= min(15.0, (y - 225) * 0.4)
    ac = r.get('acut_max') or 0
    if ac and ac < 1.15:
        s -= 8
    elif ac > 1.8:
        s += 4
    return round(max(0.0, min(100.0, s)), 1)


def bucket_of(p, ginfo):
    """一级分类桶（只表分类，不再把「建议删除」算进桶里 —— 删除是叠加标记）。"""
    sp = p.get('special')
    if sp == 'star':
        return 'star'
    if sp == 'timelapse':
        return 'timelapse'
    if sp == 'bracket':
        return 'unknown'                      # 包围曝光要后期合成 → 自己处理
    if p.get('kind') == 'portrait':
        f = p.get('face') or {}
        if f and (f.get('n') == 0):
            return 'unknown'                  # 模型说是人像但找不到清晰人脸 → 判不准
        return 'portrait'
    if p.get('kind') == 'landscape':
        return 'landscape'
    return 'unknown'


def del_suggest_of(p, ginfo):
    """是否「建议删除」（与分类正交：这些照片仍会出现在自己的分类里，只是多一个红标）。"""
    flags = set(p.get('flags') or [])
    if flags & {'over_subject', 'dark', 'dup'}:
        return True
    if 'burst_alt' in flags and ginfo:
        best = ginfo.get('best_acut') or 0
        mine = (p.get('metrics') or {}).get('acut_max') or 0
        if best > 0 and (best - mine) / best > 0.10:
            return True
    f = p.get('face') or {}
    if p.get('kind') == 'portrait' and f:
        fs = f.get('score')
        if fs is not None and f.get('n') and fs < 45:
            return True
        # 闭眼/表情崩 且人脸分一般 → 明显不如同组，建议删除
        if ('eyes_closed' in flags or 'expression_bad' in flags) and fs is not None and fs < 60:
            return True
    return False


# ------------------------------------------------------------------ 缩略图
def _thumb_job(args):
    src, dst, size = args
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        im = Image.open(src)
        try:
            im.draft('RGB', (size * 2, size * 2))
        except Exception:
            pass
        im = im.convert('RGB')
        im.thumbnail((size, size), Image.BILINEAR)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        im.save(dst, 'JPEG', quality=82)
        return True
    except Exception:
        return False


def ensure_thumb(date, pid, src, size=320):
    dst = os.path.join(shelf_dir(date), 'thumbs', pid + '.jpg')
    if not os.path.isfile(dst):
        _thumb_job((src, dst, size))
    return dst


def ensure_preview(date, pid, src, size=1600):
    """按需生成预览图；size>1600 时用独立文件名（供双屏投屏用高清图）"""
    name = pid + ('.jpg' if size <= 1600 else '@%d.jpg' % size)
    dst = os.path.join(shelf_dir(date), 'previews', name)
    if not os.path.isfile(dst):
        _thumb_job((src, dst, size))
    return dst


def make_thumb(date, photo, size=320):
    dst = os.path.join(shelf_dir(date), 'thumbs', photo['id'] + '.jpg')
    if os.path.isfile(dst):
        return dst
    _thumb_job((photo['path'], dst, size))
    return dst


def make_preview(date, photo, size=1600):
    dst = os.path.join(shelf_dir(date), 'previews', photo['id'] + '.jpg')
    if not os.path.isfile(dst):
        _thumb_job((photo['path'], dst, size))
    return dst


# ------------------------------------------------------------------ 主流程
def build_index(date, force=False, progress=None, move_portraits=False):
    """构建（或复用）某日期的索引。progress(stage, pct, message)

    move_portraits=True: 分类判为人像的 JPG 直接移到 人像\，并修正索引里的路径
      —— 这样「人像分类」只做一遍（本函数里），外部不用再调模型。

    实现要点：模型分类（GPU）在本函数一开始就丢到后台线程，与下面 CPU 指标（多进程）
    并行跑，总耗时 ≈ max(CPU, 模型) 而不是两者相加。
    """
    def prog(stage, pct, msg=''):
        if progress:
            progress(stage, round(pct, 1), msg)

    root = date_dir(date)
    if not os.path.isdir(root):
        raise RuntimeError('日期文件夹不存在: %s' % root)
    if not force:
        old = load_index(date)
        if old:
            return old

    t0 = time.time()
    prog('metrics', 1, '扫描文件')
    items, cr3map = collect(date)
    if not items:
        raise RuntimeError('该日期下没有 JPG（jpg导出/ 或 人像/）')

    # 0) 模型分类（GPU）先丢后台，和下面的 CPU 指标并行
    t_metrics = t_cls = 0.0
    use_model = classify.server_ok()
    overlap = (os.environ.get('PHOTOSHELF_NO_OVERLAP') != '1')
    cls_holder, cls_thread = {}, None
    if use_model:
        all_paths = [it['path'] for it in items]

        def _cls_worker(ps):
            try:
                cls_holder.update(classify.classify_paths(ps))
            except Exception as e:
                cls_holder['__error__'] = str(e)

        if overlap:
            cls_thread = threading.Thread(target=_cls_worker, args=(all_paths,), daemon=True)
            cls_thread.start()
            prog('classify', 1, '本地模型分类已并行启动（与 CPU 指标同时跑）')

    # 1) 指标
    cfg = dict(qa.CFG)
    paths = [it['path'] for it in items]
    n = len(paths)
    rows = []
    workers = max(1, min(cfg['workers'], os.cpu_count() or 4))
    # 允许限制指标进程数：并行跑模型时留出 CPU 给「解码/拼宫格」线程，否则分类会被饿死
    try:
        _wcap = int(os.environ.get('PHOTOSHELF_METRICS_WORKERS') or 0)
        if _wcap > 0:
            workers = max(1, min(workers, _wcap))
    except Exception:
        pass
    prog('metrics', 2, '计算曝光/锐度指标 0/%d' % n)
    try:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for k, m in enumerate(ex.map(qa.analyze_one, paths, [cfg] * n, chunksize=2), 1):
                rows.append(m)
                if k % 10 == 0 or k == n:
                    prog('metrics', 2 + 36.0 * k / n, '计算曝光/锐度指标 %d/%d' % (k, n))
    except Exception:                    # 进程池环境异常（如被嵌入到别处运行）→ 退回串行
        rows = []
        for k, p in enumerate(paths, 1):
            rows.append(qa.analyze_one(p, cfg))
            if k % 10 == 0 or k == n:
                prog('metrics', 2 + 36.0 * k / n, '计算曝光/锐度指标（串行）%d/%d' % (k, n))
    for it, m in zip(items, rows):
        m['id'] = it['id']
        m['jpg'] = it['jpg']
        m['folder'] = it['folder']
        m['path'] = it['path']
        m['cr3'] = it['cr3']
        m['file'] = it['id']          # qa.group_rows / score_rows 用 file 做键
        e = m.get('ex') or {}
        m['exif'] = {'iso': e.get('iso'), 'fnum': e.get('fnum'), 'et': e.get('et'),
                     'fl': e.get('fl'), 'dt': e.get('dt')}
        m['metrics'] = {k: m.get(k) for k in ('y_mean', 'y_med', 'white_clip', 'white_clip_c',
                                              'black_clip', 'acut_max', 'acut_tex')}

    # 2) 素材识别
    prog('special', 40, '识别星空/延时/包围素材')
    detect_special(rows)
    n_special = sum(1 for r in rows if r['special'])

    # 3) 连拍分组 + 问题判定
    prog('groups', 44, '连拍/相似场景分组')
    scenes = group_scenes(rows)
    groups = qa.score_rows(rows, [g['files'] for g in scenes], cfg)
    for g, meta in zip(groups, scenes):
        g['kind'] = meta['kind']
        g['max_gap'] = meta['max_gap']
        g['span_s'] = meta['span_s']

    # 4) 分类（素材跳过）—— 复用后台线程 / 或同步补跑
    to_cls = [r for r in rows if not r['special']]
    kinds = {}
    if use_model and to_cls:
        _t4 = time.time()
        if cls_thread is not None:
            prog('classify', 46, '等待本地模型分类（与 CPU 指标并行中）')
            cls_thread.join()
            err = cls_holder.pop('__error__', None)
            if err:
                prog('classify', 47, '模型分类失败，退回同步：%s' % err)
                kinds = classify.classify_paths([r['path'] for r in to_cls])
            else:
                kinds = {k: v for k, v in cls_holder.items()}
        else:
            cnt = {'c': 0}
            kp = [r['path'] for r in to_cls]

            def kprog(i, total, name, res):
                cnt['c'] = i
                prog('classify', 46 + 28.0 * i / max(1, len(kp)),
                     '本地模型分类 %d/%d' % (i, len(kp)))

            kinds = classify.classify_paths(kp, progress=kprog)
        t_cls = time.time() - _t4
        for r in to_cls:
            k = kinds.get(os.path.basename(r['path'])) or {}
            r['kind'] = 'portrait' if k.get('portrait') is True else (
                'landscape' if k.get('portrait') is False else None)
    elif not use_model:
        prog('classify', 46, '本机 Ollama 未启动，跳过分类（不会上云）')
    for r in rows:
        r.setdefault('kind', None)

    # 4b) 顺便把判为人像的 JPG 移进 人像\（让外部不用再跑一遍模型）
    moved_portraits = []
    moved_back = []
    if move_portraits:
        por_root = os.path.join(root, POR_SUB)
        jpg_root = os.path.join(root, JPG_SUB)
        # 反向纠正：早先按旧判据被放进 人像/、现在判成风景的，挪回 jpg导出/
        for r in rows:
            if r.get('folder') != POR_SUB or r.get('special'):
                continue
            if r.get('kind') == 'portrait':
                continue
            src = r['path']
            if not os.path.isfile(src):
                continue
            os.makedirs(jpg_root, exist_ok=True)
            dst = os.path.join(jpg_root, os.path.basename(src))
            if os.path.exists(dst):
                stem, ext = os.path.splitext(os.path.basename(src))
                k = 1
                while os.path.exists(os.path.join(jpg_root, '%s_%d%s' % (stem, k, ext))):
                    k += 1
                dst = os.path.join(jpg_root, '%s_%d%s' % (stem, k, ext))
            try:
                shutil.move(src, dst)
                r['path'] = dst
                r['folder'] = JPG_SUB
                r['jpg'] = '%s/%s' % (JPG_SUB, os.path.basename(dst))
                moved_back.append(os.path.basename(dst))
            except Exception as e:
                prog('classify', 47, '挪回风景失败 %s: %s' % (os.path.basename(src), e))
        for r in rows:
            if r.get('kind') != 'portrait' or r.get('special'):
                continue
            if r.get('folder') == POR_SUB:
                continue
            src = r['path']
            if not os.path.isfile(src):
                continue
            os.makedirs(por_root, exist_ok=True)
            dst = os.path.join(por_root, os.path.basename(src))
            if os.path.exists(dst):
                stem, ext = os.path.splitext(os.path.basename(src))
                k = 1
                while os.path.exists(os.path.join(por_root, '%s_%d%s' % (stem, k, ext))):
                    k += 1
                dst = os.path.join(por_root, '%s_%d%s' % (stem, k, ext))
            try:
                shutil.move(src, dst)
                r['path'] = dst
                r['folder'] = POR_SUB
                r['jpg'] = '%s/%s' % (POR_SUB, os.path.basename(dst))
                moved_portraits.append(os.path.basename(dst))
            except Exception as e:
                prog('classify', 47, '移动人像失败 %s: %s' % (os.path.basename(src), e))
        if moved_portraits:
            prog('classify', 48, '移入 人像/：%d 张' % len(moved_portraits))

    # 5) 人脸评分（仅人像，最多 60 张，防止一次跑太久）
    faces = [r for r in rows if r['kind'] == 'portrait' and not r['special']][:60]
    if faces and use_model:
        fp = [r['path'] for r in faces]
        prog('faces', 75, '人脸评分 0/%d' % len(faces))
        t_f = time.time()
        if os.environ.get('PHOTOSHELF_FACE_SINGLE') == '1':
            fmap = {}
            for i, p in enumerate(fp, 1):
                fmap[os.path.basename(p)] = classify.assess_face(p)
                prog('faces', 75 + 14.0 * i / max(1, len(fp)), '人脸评分 %d/%d' % (i, len(fp)))
        else:
            fmap = classify.assess_faces(fp, progress=lambda i, n: prog(
                'faces', 75 + 14.0 * i / max(1, n), '人脸评分（宫格批量）%d/%d' % (i, n)))
        for r in faces:
            r['face'] = fmap.get(os.path.basename(r['path']))
        prog('faces', 89, '人脸评分完成 %d 张，用时 %.1fs' % (len(faces), time.time() - t_f))
    for r in rows:
        r.setdefault('face', None)

    # 5b) 人像打分修正：闭眼 / 无清晰人脸 / 脸糊 / 表情崩 都要扣分（用户 2026-11-22 要求）
    #     总分 = 0.65 × 画面质量分 + 0.35 × 人脸综合分，再减去硬伤惩罚
    for r in rows:
        if r.get('kind') != 'portrait':
            continue
        f = r.get('face') or {}
        flags = r.setdefault('flags', [])
        pen = 0
        n = f.get('n')
        if n == 0:
            pen += 12
            if 'no_face' not in flags:
                flags.append('no_face')
        else:
            if f.get('eyes_open') is False:
                pen += 18
                if 'eyes_closed' not in flags:
                    flags.append('eyes_closed')
            expr = str(f.get('expression') or '')
            if expr in ('闭眼', '遮挡', '模糊'):
                pen += 15
                if 'expression_bad' not in flags:
                    flags.append('expression_bad')
            elif expr == '夸张':
                pen += 8
                if 'expression_bad' not in flags:
                    flags.append('expression_bad')
            if (f.get('face_sharp') or 0) < 0.4:
                pen += 8
                if 'face_soft' not in flags:
                    flags.append('face_soft')
        base = r.get('score')
        if base is None:                       # 单张（没连拍组）→ 用绝对质量分
            base = abs_quality(r)
            r['score_abs'] = True
        if f.get('score') is not None:
            r['score_face'] = round(0.65 * base + 0.35 * f['score'], 1)
            r['score'] = round(max(0.0, r['score_face'] - pen), 1)
        else:
            r['score'] = round(max(0.0, base - pen), 1)
        if pen:
            r['face_penalty'] = pen

    # 5c) 人像连拍组：★最优 优先选「睁眼 + 人脸分高」的那张（而不是只看锐度）
    _by_file = {r['file']: r for r in rows}
    for g in groups:
        mem = [_by_file[f] for f in g['files'] if f in _by_file]
        if not any(m.get('kind') == 'portrait' for m in mem):
            continue

        def _key(m):
            ff = m.get('face') or {}
            return (1 if ff.get('eyes_open') else 0,
                    ff.get('score') if ff.get('score') is not None else -1,
                    m.get('score') or 0)

        best = max(mem, key=_key)
        for m in mem:
            m['best'] = (m is best)
        g['best'] = best['file']
        g['best_face_score'] = (best.get('face') or {}).get('score')

    # 6) 缩略图（并行）
    prog('thumbs', 90, '生成缩略图')
    jobs = [(r['path'], os.path.join(shelf_dir(date), 'thumbs', r['id'] + '.jpg'), 320)
            for r in rows
            if not os.path.isfile(os.path.join(shelf_dir(date), 'thumbs', r['id'] + '.jpg'))]
    if jobs:
        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(_thumb_job, jobs))
    prog('thumbs', 98, '写索引')

    # 7) 用户决定合并：旧索引（保留 keep/deleted/rating）+ XMP（ACR 里打的星级/绿标优先）
    prev = (load_index(date) or {}).get('photos') or []
    prev_user = {q['id']: (q.get('user') or {}) for q in prev}
    pairs = [(r['id'], os.path.join(root, r['cr3'])) for r in rows if r.get('cr3')]
    xstate = xmp.pull_many(pairs) if pairs else {}
    n_xmp = 0
    for r in rows:
        u = {'keep': False, 'deleted': False, 'rating': 0}
        u.update(prev_user.get(r['id']) or {})
        x = xstate.get(r['id']) or {}
        if x.get('exists'):
            n_xmp += 1
            if x.get('rating') is not None:
                if int(x['rating']) != int(u.get('rating') or 0):
                    u['rating_src'] = 'xmp'
                u['rating'] = int(x['rating'])
            if x.get('label'):
                u['keep'] = (str(x['label']).lower() == 'green')
                u['keep_src'] = 'xmp'
        r['user'] = u
    prog('thumbs', 98, '读回 XMP：%d 张有 sidecar' % n_xmp)

    # 8) 组装
    photos = []
    for r in rows:
        photos.append({
            'id': r['id'],
            'jpg': r['jpg'].replace('\\', '/'),
            'cr3': r['cr3'],
            'folder': r['folder'],
            'thumb': '/thumb/%s/%s.jpg' % (date, r['id']),
            'preview': '/preview/%s/%s.jpg' % (date, r['id']),
            'kind': r['kind'],
            'special': r['special'],
            'metrics': r['metrics'],
            'flags': r.get('flags') or [],
            'group': r.get('group'),
            'best': bool(r.get('best')),
            'score': r.get('score'),
            'face': r.get('face'),
            'user': r['user'],
            'exif': r['exif'],
            'ts': r['ts'],
            'dt': (r['exif'] or {}).get('dt'),
        })
    groups_by_member = {}
    for g in groups:
        for f in g['files']:
            groups_by_member[f] = g
    for p in photos:
        g = groups_by_member.get(p['id'])
        p['bucket'] = bucket_of(p, g)
        p['del_suggest'] = del_suggest_of(p, g)
    buckets = {b: 0 for b in BUCKETS}
    for p in photos:
        buckets[p['bucket']] += 1
    buckets['suggest_delete'] = sum(1 for p in photos if p.get('del_suggest'))

    counts = {}
    kinds_c = {'portrait': 0, 'landscape': 0, 'none': 0}
    for p in photos:
        for f in p['flags']:
            counts[f] = counts.get(f, 0) + 1
        if p['special']:
            counts['special'] = counts.get('special', 0) + 1
        kinds_c[p['kind'] or 'none'] += 1
    idx = {
        'date': date,
        'dir': root,
        'generated': time.strftime('%Y-%m-%d %H:%M:%S'),
        'counts': counts,
        'kinds': kinds_c,
        'buckets': buckets,
        'groups': groups,
        'special_counts': {k: sum(1 for p in photos if p['special'] == k)
                           for k in ('star', 'timelapse', 'bracket', 'manual')},
        'photos': photos,
        'build_seconds': round(time.time() - t0, 1),
        'moved_portraits': moved_portraits,
        'moved_back': moved_back,
        'timing': {'classify_s': round(t_cls, 1),
                   'face_batch': os.environ.get('PHOTOSHELF_FACE_SINGLE') != '1',
                   'overlap': bool(cls_thread is not None)},
    }
    save_index(idx)
    prog('done', 100, '完成：%d 张（素材 %d）、用时 %.1fs' % (len(photos), n_special, idx['build_seconds']))
    return idx


if __name__ == '__main__':
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else (list_dates() or [''])[-1]
    idx = build_index(d, force='-f' in sys.argv,
                      progress=lambda s, p, m: print('[%5.1f%%] %-9s %s' % (p, s, m), flush=True))
    print('OK %s: %d 张, counts=%s' % (d, len(idx['photos']), idx['counts']))
