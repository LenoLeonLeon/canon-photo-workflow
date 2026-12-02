# -*- coding: utf-8 -*-
"""本地（离线）照片分类：人像 / 风景，用本机 Ollama 视觉模型。

性能要点（2026-11-08 实测，Ollama 0.40.15 + qwen3.6:35b）：
  · **think 必须传布尔 False**：传字符串 'false' 不会关掉思考（实测单张 2.5s / 生成 243 token 思考），
    传 False 才真关（单张 ~1.05s，输出 6~20 token）。开发日志里旧的「字符串有效」是错的。
  · 实测吞吐（稳定值，2026-11-08 复测）：单张 **2.6s/张（23 张/分钟）**；因为
    `OLLAMA_NUM_PARALLEL=1`，**多线程并发不加速**（4/6/8 线程结果都一样，都是 2.6s/张）。
  · 真正的提速手段是**宫格批量**：9 张拼成一张 3x3 图，一次请求判 9 张 → **1.21s/张（约 50 张/分钟）**，
    实测准确率与单张一致（8/8、7/7）。批量入口 `classify_batch()`。
  · 图像尺寸 640/448/384px 对吞吐影响很小，448 更省显存，默认用它。
  · num_predict 别给太小：给 64 时思考被截断会返回空串；关掉思考后 120 足够。
"""
import base64, io, json, os, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
OLLAMA = 'http://127.0.0.1:11434/api/generate'
MODEL = 'qwen3.6:35b'
# 可用 PHOTOSHELF_CLASSIFY_MODEL 另指定分类模型（实测小模型在这台机器上更慢，默认仍用主力 35B）
CLASSIFY_MODEL = os.environ.get('PHOTOSHELF_CLASSIFY_MODEL') or MODEL
FACE_MODEL = os.environ.get('PHOTOSHELF_FACE_MODEL') or MODEL
# 判据（用户 2026-11-22 明确规则）：
#   人物在画面里占很大比例 → 人像；人物很小、或者人多但都很小（人群/街拍远景）→ 风景。
#   这样人群照、远处路人、旅游点的背景人物一律进风景，而「大人物」不会被漏成人像。
PROMPT = ('判断这张照片的【人物占画面比例】，只选一个类别代码：\n'
          'A = 人物是画面主角、占据可观面积＝人像。满足任一即算 A：\n'
          '    · 单人/双人的特写、半身、全身、背影、剪影、合影；\n'
          '    · 人物（或几个人）的高度约占画面 1/3 以上；\n'
          '    · 人物即便偏暗、逆光、只看得到轮廓，但只要明显是画面主体。\n'
          'B = 人物很小且是陪衬（远景路人、背景里的人物、占画面高度不到 1/3）\n'
          'C = 人多但每个都很小（人群、街头人流、俯拍人群）\n'
          'D = 画面里没有人物\n'
          '只输出一行 JSON，不要解释：{"c": "A|B|C|D"}')
# 兼容旧提示词（PHOTOSHELF_CLS_LEGACY=1 时回退）
PROMPT_LEGACY = ('请判断这张照片是否属于"人像摄影"：画面主体是人（人像特写/半身/全身/合照，人物是画面的表达重点）。'
                 '如果画面主体是风景、建筑、静物，或者人物只是远处的小路人/背景人物，则不算人像。'
                 '只输出一行 JSON，不要解释：{"portrait": true 或 false, "reason": "不超过12字"}')
LEGACY = os.environ.get('PHOTOSHELF_CLS_LEGACY') == '1'
WORKERS = 4        # 线程数（OLLAMA_NUM_PARALLEL=1 时并发不加速，提速靠下面的宫格批量）
MAXSIDE = 448
BATCH = 9          # 宫格批量：9 张拼一图一次判完 → 1.21s/张（单张 2.6s/张）


def prompt_batch(n):
    """宫格提示词：逐格给出人物占比类别代码 A/B/C/D（A 才是人像）"""
    total = n * n
    if LEGACY:
        return ('这是一张 %dx%d 拼图，共 %d 格，按行优先编号 1~%d，每格是一张独立照片。'
                '逐格判断主体：人像(portrait) 还是 风景(landscape)。'
                '只输出 JSON，不要解释：{"1":"portrait","2":"landscape",...到%d}'
                % (n, n, total, total, total))
    return ('这是一张 %dx%d 拼图，共 %d 格，按行优先编号 1~%d（左上=1，右上=%d，左下=%d，右下=%d），'
            '每格是一张独立照片。请逐格判断【人物占画面比例】，每格只选一个代码：\n'
            'A = 人物是画面主角、占据可观面积＝人像。满足任一即算 A：\n'
            '    · 单人/双人的特写、半身、全身、背影、剪影、合影；\n'
            '    · 人物（或几个人）的高度约占画面 1/3 以上；\n'
            '    · 人物即便偏暗、逆光、只看得到轮廓，只要明显是画面主体。\n'
            'B = 人物很小且是陪衬（远景路人、背景里的人物、占画面高度不到 1/3）\n'
            'C = 人多但每个都很小（人群、街头人流、俯拍人群）\n'
            'D = 画面里没有人物\n'
            '只输出 JSON，不要解释：{"1":"A","2":"D",...到%d}'
            % (n, n, total, total, n, total - n + 1, total, total))


def _autolight(im, thresh=70.0, gamma=0.55):
    """暗图先提亮再送模型：夜景里的人物/脸部才看得清（不改原文件，只影响送模型的缩略图）"""
    try:
        import numpy as np
        a = np.asarray(im, dtype='float32')
        if a.size == 0:
            return im
        mean = float(a.mean())
        if mean < thresh:
            lut = [min(255, int(255 * ((i / 255.0) ** gamma))) for i in range(256)]
            im = im.point(lut * 3)
    except Exception:
        pass
    return im


def _thumb_b64(path, maxside=MAXSIDE):
    im = Image.open(path)
    try:
        im.draft('RGB', (maxside * 2, maxside * 2))     # 先用 DCT 域缩放，避免整幅解码
    except Exception:
        pass
    im = im.convert('RGB')
    im.thumbnail((maxside, maxside), Image.BILINEAR)
    im = _autolight(im)
    if im.mode != 'RGB':
        im = im.convert('RGB')
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=85)
    return base64.b64encode(buf.getvalue()).decode()


# 模型卸载后重载代价很大（23GB 权重 + ROCm 内核编译，实测可达 60~90s）。
# 默认让模型保持热态 30 分钟；可用 PHOTOSHELF_KEEP_ALIVE 调整（如 "5m" / "-1" 永不卸载）。
KEEP_ALIVE = os.environ.get('PHOTOSHELF_KEEP_ALIVE') or '30m'
# 分类/人脸都是短任务：num_ctx 压到 8192，KV cache 从几十 GB 降到几百 MB（实测按 256K 预留会吃掉几十 GB）
NUM_CTX = int(os.environ.get('PHOTOSHELF_NUM_CTX') or 8192)


def _post(payload, timeout=180):
    body = dict(payload)
    body.setdefault('keep_alive', KEEP_ALIVE)
    req = urllib.request.Request(OLLAMA, data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _ask(img_b64, timeout=180, npred=64):
    """返回 (response_text, thinking_len)。think 用布尔 False —— 别写成字符串。"""
    payload = {'model': CLASSIFY_MODEL, 'prompt': PROMPT, 'images': [img_b64], 'stream': False,
               'think': False, 'options': {'temperature': 0, 'num_predict': npred, 'num_ctx': NUM_CTX}}
    try:
        d = _post(payload, timeout=timeout)
    except urllib.error.HTTPError:
        payload.pop('think', None)          # 老版本 Ollama 不认 think 字段时降级
        d = _post(payload, timeout=timeout)
    return (d.get('response') or ''), len(d.get('thinking') or '')


def _parse(txt):
    if not txt:
        return None
    s = txt.strip()
    if '```' in s:
        parts = s.split('```')
        s = max(parts, key=len).replace('json', '', 1).strip()
    i, j = s.find('{'), s.rfind('}')
    if i >= 0 and j > i:
        try:
            d = json.loads(s[i:j + 1])
            if 'portrait' in d:                      # 旧格式兼容
                return {'portrait': bool(d['portrait']), 'reason': str(d.get('reason', ''))[:40]}
            code = str(d.get('c') or d.get('code') or '').strip().upper()[:1]
            if code in ('A', 'B', 'C', 'D'):
                return {'portrait': code == 'A', 'reason': 'code-' + code}
        except Exception:
            pass
    # 退化：整段就是一个类别字母（模型有时只回 "A"）
    bare = s.strip().strip('"\'。.').upper()
    if bare in ('A', 'B', 'C', 'D'):
        return {'portrait': bare == 'A', 'reason': 'code-fallback-' + bare}
    low = s.lower()
    if '"portrait"' in low and 'true' in low and 'false' not in low:
        return {'portrait': True, 'reason': 'json-fallback'}
    if '"portrait"' in low and 'false' in low and 'true' not in low:
        return {'portrait': False, 'reason': 'json-fallback'}
    head = s.strip()[:12]
    if head.startswith('是') or '是人像' in head:
        return {'portrait': True, 'reason': 'word-fallback'}
    if head.startswith('否') or '不是人像' in head:
        return {'portrait': False, 'reason': 'word-fallback'}
    return None


def server_ok():
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=4) as r:
            d = json.loads(r.read().decode())
        return any(m.get('name') == MODEL for m in d.get('models', []))
    except Exception:
        return False


def classify_one(path, retries=3):
    last = ''
    for k in range(retries):
        try:
            b = _thumb_b64(path)
            txt, th = _ask(b)
            res = _parse(txt)
            if res:
                return res
            last = 'empty(timeout? thinking=%d)' % th
        except Exception as e:
            last = str(e)
            time.sleep(1.0 + k)
    return {'portrait': None, 'reason': 'unclassified:' + last[:40]}


DARK_MEAN = float(os.environ.get('PHOTOSHELF_DARK_MEAN') or 70)


def _collage_b64(paths, tile=None, n=None, dark_out=None):
    tile = tile or TILE
    n = n or GRID_N
    """把 n x n 张照片行优先拼成一个方格图（最后一行不满留黑）"""
    c = Image.new('RGB', (tile * n, tile * n), (0, 0, 0))
    for i, p in enumerate(paths[:n * n]):
        im = Image.open(p)
        try:
            im.draft('RGB', (tile * 2, tile * 2))
        except Exception:
            pass
        im = im.convert('RGB')
        im.thumbnail((tile, tile), Image.BILINEAR)
        if dark_out is not None:
            try:
                import numpy as np
                if float(np.asarray(im, dtype='float32').mean()) < DARK_MEAN:
                    dark_out.add(os.path.basename(p))     # 暗图：宫格里看不清 → 稍后单张复检
            except Exception:
                pass
        im = _autolight(im)
        c.paste(im, ((i % n) * tile, (i // n) * tile))
    buf = io.BytesIO()
    c.save(buf, 'JPEG', quality=85)
    return base64.b64encode(buf.getvalue()).decode()


SUBMIT_WORKERS = int(os.environ.get('PHOTOSHELF_GRID_WORKERS') or 4)   # 同时在飞的宫格请求数
TILE = int(os.environ.get('PHOTOSHELF_TILE') or 448)      # 宫格每格像素（448 → 1344x1344 拼图）
# 实测（156 张，稳定态）：tile300 0.18s/张、tile448 0.15s/张（快 19%），准确率一致
GRID_N = int(os.environ.get('PHOTOSHELF_GRID_N') or 3)     # 宫格行列数（3 → 一次判 9 张）


def _one_grid(grp, n, per, out, lock, done, total, progress):
    """处理一个宫格：拼图 → 一次请求 → 解析；失败的格子回退单张"""
    names = [os.path.basename(p) for p in grp]
    labels = None
    dark = set()
    try:
        d = _post({'model': CLASSIFY_MODEL, 'prompt': prompt_batch(n),
                   'images': [_collage_b64(grp, n=n, dark_out=dark)], 'stream': False,
                   'think': False, 'options': {'temperature': 0, 'num_predict': 400, 'num_ctx': NUM_CTX}})
        txt = d.get('response') or ''
        i, j = txt.find('{'), txt.rfind('}')
        if i >= 0 and j > i:
            obj = json.loads(txt[i:j + 1])
            labels = {}
            for idx in range(1, len(grp) + 1):
                raw = obj.get(str(idx), '')
                if isinstance(raw, dict):            # 兼容 {"1":{"c":"A"}}
                    raw = raw.get('c') or raw.get('code') or raw.get('portrait')
                lab = str(raw).strip()
                code = lab.upper()[:1] if lab else ''
                if code in ('A', 'B', 'C', 'D'):
                    labels[idx - 1] = code                  # 保留代码：A=人像主体，B=人物偏小，C=人群，D=无人物
                else:
                    low = lab.lower()
                    if 'portrait' in low:
                        labels[idx - 1] = 'A'
                    elif 'landscape' in low:
                        labels[idx - 1] = 'D'
    except Exception:
        labels = None
    res = {}
    for idx, nm in enumerate(names):
        code = labels.get(idx) if labels else None
        if code is None:
            res[nm] = classify_one(grp[idx])              # 解析失败：单张兜底
            continue
        # 宫格里「B=人物偏小」和暗图最不可靠（实测夜景/背影人像会被判成 B 或 D）→ 单张复检，
        # 两者取并集（宁可多判人像，也不要漏掉大人物照 —— 用户 2026-11-22 明确要求）。
        # 但 C（人多且都小 = 人群）相信宫格判断：人群照一律算风景，不因暗部剪影翻成人像。
        if code == 'C':
            res[nm] = {'portrait': False, 'reason': 'gridC(crowd)'}
        elif code == 'B' or nm in dark:
            r1 = classify_one(grp[idx])
            p1 = r1.get('portrait')
            res[nm] = {'portrait': True if (p1 is True or code == 'A') else (p1 if p1 is not None else code == 'A'),
                       'reason': 'grid%s+single' % code}
        else:
            res[nm] = {'portrait': code == 'A', 'reason': 'grid%d' % per}
    with lock:
        out.update(res)
        for nm in names:
            done[0] += 1
            if progress:
                progress(done[0], total, nm, out.get(nm, {}))


def classify_batch(paths, per=None, progress=None, workers=None):
    """宫格批量分类：9 张拼一图，一次请求判完（0.30~0.50s/张，准确率与单张一致）。

    并行提交多个宫格：客户端「解码+拼图」这段 CPU 活会和别的宫格的推理重叠，
    实测 36 张：串行提交 17.2s → 4 路并发提交 13.0~13.9s（快约 25%）。
    注意这跟 Ollama 的 NUM_PARALLEL 无关（开 2 槽几乎无收益，实测见表）。

    兜底策略：某个格子没解析出结果时，该张回退成单张分类，保证不会误标。
    """
    n = GRID_N if per is None else max(2, int(round(per ** 0.5)))
    per = n * n
    out, done, lock = {}, [0], __import__('threading').Lock()
    groups = [paths[k:k + per] for k in range(0, len(paths), per)]
    w = max(1, min(int(workers or SUBMIT_WORKERS), len(groups)))
    if w == 1:
        for grp in groups:
            _one_grid(grp, n, per, out, lock, done, len(paths), progress)
        return out
    with ThreadPoolExecutor(max_workers=w) as ex:
        list(ex.map(lambda g: _one_grid(g, n, per, out, lock, done, len(paths), progress), groups))
    return out


PROMPT_FACE = (
    '这是一张人像照片，请评估人物状态（用于挑片，不是修图建议）。严格只输出 JSON，不要解释：\n'
    '{"n": 画面中清晰人脸数量, "eyes_open": true 或 false（主人物是否睁眼）, '
    '"expression": "自然"|"微笑"|"夸张"|"闭眼"|"侧脸"|"遮挡"|"模糊", '
    '"face_sharp": 0~1 的小数（脸部清晰程度）, "score": 0~100 整数（综合作品可用度）, '
    '"note": "不超过20字的中文说明"}\n'
    '评分要点：睁眼+表情自然+脸部清晰=高分；闭眼/表情崩/脸部虚/被遮挡=低分。'
)


def assess_face(path, retries=2, maxside=None):
    maxside = maxside or MAXSIDE   # 与分类统一 448，避免混用尺寸导致视觉图重分配
    """人像专项评估：人脸数量 / 睁眼 / 表情 / 脸部清晰度 / 综合分。本地模型，0 云端 token。

    返回 {'n','eyes_open','expression','face_sharp','score','note'}；失败返回 None。
    """
    for k in range(retries):
        try:
            b = _thumb_b64(path, maxside)
            d = _post({'model': FACE_MODEL, 'prompt': PROMPT_FACE, 'images': [b], 'stream': False,
                       'think': False, 'options': {'temperature': 0, 'num_predict': 200, 'num_ctx': NUM_CTX}})
            txt = (d.get('response') or '').strip()
            i, j = txt.find('{'), txt.rfind('}')
            if i < 0 or j <= i:
                continue
            o = json.loads(txt[i:j + 1])
            return {
                'n': int(o.get('n') or 0),
                'eyes_open': bool(o.get('eyes_open')),
                'expression': str(o.get('expression') or '')[:12],
                'face_sharp': round(float(o.get('face_sharp') or 0), 2),
                'score': max(0, min(100, int(o.get('score') or 0))),
                'note': str(o.get('note') or '')[:30],
            }
        except Exception:
            time.sleep(0.8 + k)
    return None


PROMPT_FACE_BATCH = (
    '这是一张 3x3 拼图，九格按行优先编号 1~9（左上=1，右上=3，左下=7，右下=9），每格是一张独立人像照片。'
    '请逐格评估人物的状态（用于挑片，不是修图建议）。严格只输出 JSON，不要解释：\n'
    '{"1": {"n": 该格清晰人脸数量, "eyes_open": true 或 false, "expression": "自然"|"微笑"|"夸张"|"闭眼"|"侧脸"|"遮挡"|"模糊", '
    '"face_sharp": 0~1 小数, "score": 0~100 整数}, "2": {...}, ... "9": {...}}\n'
    '空格子（没有照片的格）请输出 {"n":0,"eyes_open":false,"expression":"模糊","face_sharp":0,"score":0}。'
    '评分要点：睁眼+表情自然+脸部清晰=高分；闭眼/表情崩/脸部虚/被遮挡=低分。'
)


def _grid_face(paths, per=9, cell=None):
    cell = cell or TILE
    """把 up to per 张人像拼成 3x3 宫格（不足的格子填黑）"""
    from PIL import Image
    n = 3 if per >= 9 else 2
    total = n * n
    canvas = Image.new('RGB', (n * cell, n * cell), (0, 0, 0))
    for i, p in enumerate(paths[:total]):
        try:
            im = Image.open(p)
            im.thumbnail((cell, cell))
            if im.mode != 'RGB':
                im = im.convert('RGB')
            im = _autolight(im)
            c, r = i % n, i // n
            ox = c * cell + (cell - im.width) // 2
            oy = r * cell + (cell - im.height) // 2
            canvas.paste(im, (ox, oy))
        except Exception:
            pass
    buf = io.BytesIO()
    canvas.save(buf, 'JPEG', quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def _parse_face(o):
    try:
        return {
            'n': int(o.get('n') or 0),
            'eyes_open': bool(o.get('eyes_open')),
            'expression': str(o.get('expression') or '')[:12],
            'face_sharp': round(float(o.get('face_sharp') or 0), 2),
            'score': max(0, min(100, int(o.get('score') or 0))),
            'note': str(o.get('note') or '')[:30],
        }
    except Exception:
        return None


def assess_faces(paths, per=9, progress=None, retries=2):
    """宫格批量人脸评估：9 张人像拼一张图，一次请求拿 9 个结果。

    返回 {basename: face_dict 或 None}。对照组：assess_face_compare()。
    注意：格子里的脸比单张小时可能失准 —— 用 assess_face_compare() 在真实人像上校验后再开。
    """
    out = {}
    todo = list(paths)
    if not todo:
        return out
    if per <= 1 or len(todo) < 2:
        for i, p in enumerate(todo, 1):
            out[os.path.basename(p)] = assess_face(p)
            if progress:
                progress(i, len(todo))
        return out
    done = 0
    for k in range(0, len(todo), per):
        chunk = todo[k:k + per]
        got = False
        for attempt in range(retries):
            try:
                b = _grid_face(chunk, per=per)
                d = _post({'model': FACE_MODEL, 'prompt': PROMPT_FACE_BATCH, 'images': [b],
                           'stream': False, 'think': False,
                           'options': {'temperature': 0, 'num_predict': 700, 'num_ctx': NUM_CTX}})
                txt = (d.get('response') or '').strip()
                i, j = txt.find('{'), txt.rfind('}')
                if i < 0 or j <= i:
                    continue
                obj = json.loads(txt[i:j + 1])
                for idx, p in enumerate(chunk):
                    cell = obj.get(str(idx + 1))
                    out[os.path.basename(p)] = _parse_face(cell) if isinstance(cell, dict) else None
                got = True
                break
            except Exception:
                time.sleep(0.8 + attempt)
        if not got:
            # 这一格批量失败 → 逐张兜底
            for p in chunk:
                out[os.path.basename(p)] = assess_face(p)
        done += len(chunk)
        if progress:
            progress(min(done, len(todo)), len(todo))
    return out


def assess_face_compare(paths, per=9):
    """校验：同一批人像分别用「逐张单图」与「宫格批量」评，输出差异，用来判断批量化是否可用。"""
    single = {os.path.basename(p): assess_face(p) for p in paths}
    batch = assess_faces(paths, per=per)
    rows = []
    for p in paths:
        n = os.path.basename(p)
        a, b = single.get(n), batch.get(n)
        if not a or not b:
            rows.append({'file': n, 'single': a, 'batch': b, 'd_score': None, 'same_eyes': None})
            continue
        rows.append({
            'file': n, 'single': a, 'batch': b,
            'd_score': b['score'] - a['score'],
            'same_eyes': a['eyes_open'] == b['eyes_open'],
            'same_n': a['n'] == b['n'],
        })
    ok = [r for r in rows if r['d_score'] is not None]
    summary = {
        'n': len(rows), 'paired': len(ok),
        'mean_abs_d_score': round(sum(abs(r['d_score']) for r in ok) / len(ok), 1) if ok else None,
        'max_abs_d_score': max((abs(r['d_score']) for r in ok), default=None),
        'eyes_agree': sum(1 for r in ok if r['same_eyes']),
        'n_agree': sum(1 for r in ok if r['same_n']),
        'rows': rows,
    }
    return summary


def classify_paths(paths, workers=WORKERS, progress=None, batch=BATCH):
    """批量分类。len>=6 且 batch>1 时走宫格批量（约 2 倍提速）；否则逐张并发。

    返回 {basename: {'portrait':bool|None,'reason':str}}
    """
    if batch and batch > 1 and len(paths) >= 4:
        return classify_batch(paths, per=batch, progress=progress)
    out = {}
    done = [0]
    lock = __import__('threading').Lock()

    def work(p):
        r = classify_one(p)
        with lock:
            done[0] += 1
            out[os.path.basename(p)] = r
            if progress:
                progress(done[0], len(paths), os.path.basename(p), r)

    n = max(1, min(workers, len(paths)))
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(work, paths))
    return out


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == 'doctor':
        print('ollama vision ok:', server_ok())
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == 'bench':
        print('server:', server_ok())
        ps = sys.argv[2:]
        t0 = time.time()
        r = classify_paths(ps, workers=WORKERS)
        el = time.time() - t0
        print('%d 张 %.2fs（%.2fs/张，并发 %d）' % (len(ps), el, el / max(1, len(ps)), WORKERS))
        for k, v in r.items():
            print(json.dumps({'file': k, **v}, ensure_ascii=False))
        sys.exit(0)
    t0 = time.time()
    for p in sys.argv[1:]:
        r = classify_one(p)
        print(json.dumps({'file': os.path.basename(p), **r}, ensure_ascii=False))
