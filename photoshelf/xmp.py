# -*- coding: utf-8 -*-
"""XMP sidecar 读写（给 photoshelf 的星级/保留标记做「与 PS/ACR 互通」）

设计原则（很重要）：
  · **只改 xmp:Rating / xmp:Label 两行属性**，绝不重写整个文件 ——
    用户的 sidecar 里可能有几百个 crs:* 调色参数，重写 = 毁掉他的调色。
  · 文件里没有 xmp 命名空间时，只在 <rdf:Description 上补一个 xmlns:xmp，其余原样保留。
  · 写入前自动备份到 <日期>\\_xmp备份_<时间>\\（同一批次只备份一次）。
  · 原子写：写 .tmp 再 os.replace。
"""
import os, re, time, shutil

XMP_NS_TAG = 'xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
LABEL_KEEP = 'Green'          # 保留 → 绿色标签（Bridge/ACR 里可见）


def sidecar_for(raw_path):
    """CR3/CR2 → 同名 .xmp 路径（沿用已有文件的大小写）"""
    d = os.path.dirname(raw_path)
    stem = os.path.splitext(os.path.basename(raw_path))[0]
    if not os.path.isdir(d):
        return None
    for f in os.listdir(d):
        s, e = os.path.splitext(f)
        if e.lower() == '.xmp' and s.upper() == stem.upper():
            return os.path.join(d, f)
    return os.path.join(d, stem + '.xmp')


def read_text(path):
    with open(path, 'rb') as f:
        raw = f.read()
    for enc in ('utf-8', 'utf-8-sig', 'gbk', 'latin-1'):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode('latin-1')


def get_rating(path):
    if not os.path.isfile(path):
        return None
    m = re.search(r'xmp:Rating\s*=\s*"(-?\d+)"', read_text(path))
    return int(m.group(1)) if m else None


def _set_attr(text, attr, value):
    """把 attr="..." 换成新值；没有就插到 <rdf:Description 上（顺带补 xmp 命名空间）"""
    pat = re.compile(r'(%s\s*=\s*)(["\'])(.*?)\2' % re.escape(attr))
    if pat.search(text):
        return pat.sub(lambda m: '%s%s%s%s' % (m.group(1), m.group(2), value, m.group(2)), text, count=1)
    m = re.search(r'<rdf:Description\b', text)
    if not m:
        return None
    gt = text.find('>', m.start())
    if gt < 0:
        return None
    inner = text[m.start():gt]                 # 不含结尾 '>'
    selfclose = inner.rstrip().endswith('/')
    if selfclose:
        inner = inner.rstrip()[:-1].rstrip()   # 去掉自闭合的 '/'
    if 'xmlns:xmp' not in inner:
        inner += '\n    ' + XMP_NS_TAG
    inner += '\n   %s="%s"' % (attr, value)
    return text[:m.start()] + inner + ('/>' if selfclose else '>') + text[gt + 1:]


def set_rating(raw_path, rating, keep=False, backup_dir=None, backed=None):
    """给 CR3 的 sidecar 写 xmp:Rating（顺带 xmp:Label）。

    raw_path: CR3 文件（不存在也没关系，只按路径推 sidecar 名）
    返回 (ok: bool, msg: str)
    """
    xp = sidecar_for(raw_path)
    if not xp:
        return False, '推不出 sidecar 路径'
    rating = max(0, min(5, int(rating or 0)))
    exists = os.path.isfile(xp)
    if exists:
        text = read_text(xp)
    else:
        text = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
                '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="photoshelf 1.0">\n'
                ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
                '  <rdf:Description rdf:about="" %s/>\n'
                ' </rdf:RDF>\n</x:xmpmeta>\n<?xpacket end="w"?>\n' % XMP_NS_TAG)

    new = _set_attr(text, 'xmp:Rating', str(rating))
    if new is None:
        return False, 'sidecar 里找不到 <rdf:Description>，放弃改写'
    if keep:
        new = _set_attr(new, 'xmp:Label', LABEL_KEEP) or new
    elif 'xmp:Label' in new:
        new = re.sub(r'\s*xmp:Label\s*=\s*"[^"]*"', '', new, count=1)

    if new == text and exists:
        return True, '无需修改'

    # 备份（同一批次同一文件只备份一次）
    if exists and backup_dir:
        key = os.path.abspath(xp)
        if backed is not None and key in backed:
            pass
        else:
            os.makedirs(backup_dir, exist_ok=True)
            dst = os.path.join(backup_dir, os.path.basename(xp))
            k = 1
            while os.path.exists(dst):
                s, e = os.path.splitext(os.path.basename(xp))
                dst = os.path.join(backup_dir, '%s_%d%s' % (s, k, e))
                k += 1
            shutil.copy2(xp, dst)
            if backed is not None:
                backed.add(key)

    tmp = xp + '.ps_tmp'
    with open(tmp, 'wb') as f:
        f.write(new.encode('utf-8'))
    os.replace(tmp, xp)
    return True, 'Rating=%d%s' % (rating, ' Label=%s' % LABEL_KEEP if keep else '')


def get_label(path):
    if not os.path.isfile(path):
        return None
    m = re.search(r'xmp:Label\s*=\s*"([^"]*)"', read_text(path))
    return m.group(1) if m else None


def pull_one(raw_path):
    """读回一张的 XMP 状态：{'rating': int|None, 'label': str|None, 'exists': bool, 'mtime': float}"""
    xp = sidecar_for(raw_path)
    if not xp or not os.path.isfile(xp):
        return {'rating': None, 'label': None, 'exists': False, 'mtime': 0.0}
    return {'rating': get_rating(xp), 'label': get_label(xp), 'exists': True,
            'mtime': os.path.getmtime(xp)}


def pull_many(pairs):
    """pairs: [(pid, raw_path)] → {pid: pull_one(...)}"""
    return {pid: pull_one(raw) for pid, raw in pairs}


def stamp():
    return time.strftime('%Y%m%d_%H%M%S')


def backup_dir_for(date_dir):
    return os.path.join(date_dir, '_xmp备份_%s' % stamp())
