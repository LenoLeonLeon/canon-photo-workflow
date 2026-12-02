# -*- coding: utf-8 -*-
"""修图导出目录识别与 jpg导出 清理计划

用户的工作流：DPP 导出 JPG 用来筛选 → 挑中的拿 CR3 进 PS 精修 → 精修结果导出成 JPG
放在日期文件夹里自己新建的「修图」文件夹 → 筛完这一批后，jpg导出 里的临时 JPG 就没用了，
只保留 CR3 + 精修 JPG。

本模块负责：
  · 探测候选「修图导出目录」（日期根下带 JPG 的子文件夹，排除 jpg导出/人像/_素材/_待筛/_xmp备份）
  · 记住用户选了哪些目录（state/shelf/<date>/retouch.json）
  · 对比：jpg导出 里哪些 JPG 的文件名（去扩展名）已经出现在修图目录里 → 这些可以删
  · 不碰 CR3、不碰修图目录里的文件
"""
import os, json, re

JPG_EXT = ('.jpg', '.jpeg', '.png', '.tif', '.tiff')
EXPORT_SUB = 'jpg导出'
PORTRAIT_SUB = '人像'
SKIP_PREFIX = ('_',)          # _素材 / _待筛 / _xmp备份_xxx 一律不算候选
SKIP_EXACT = {EXPORT_SUB, PORTRAIT_SUB, '缩略图', 'thumbs', 'previews'}
# 约定的固定「修图导出」目录名：日期下存在就自动采用，不用每次在界面上勾选
DEFAULT_DIRS = ('修图', '精修', 'ACR导出', '修图导出')


def _state_dir():
    import indexer
    return indexer.shelf_dir


def config_path(date):
    import indexer
    return os.path.join(indexer.shelf_dir(date), 'retouch.json')


def auto_dirs(date):
    """日期下已存在的约定修图目录（默认「修图」/「精修」）—— 无需手动勾选"""
    try:
        import indexer
        root = indexer.date_dir(date)
    except Exception:
        return []
    return [d for d in DEFAULT_DIRS if os.path.isdir(os.path.join(root, d))]


def load_dirs(date):
    """优先用手动勾选的配置；没配置（或配置为空）就自动采用约定的固定目录名"""
    p = config_path(date)
    if os.path.isfile(p):
        try:
            dirs = json.load(open(p, encoding='utf-8')).get('dirs') or []
            if dirs:
                return dirs
        except Exception:
            pass
    return auto_dirs(date)


def dir_source(date):
    """'manual' | 'auto' | 'none' —— 给界面/日志说明这些目录是哪来的"""
    p = config_path(date)
    if os.path.isfile(p):
        try:
            dirs = json.load(open(p, encoding='utf-8')).get('dirs') or []
            if dirs:
                return 'manual'
        except Exception:
            pass
    return 'auto' if auto_dirs(date) else 'none'


def save_dirs(date, dirs):
    import indexer
    p = config_path(date)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({'dirs': list(dirs)}, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return dirs


def _list_jpg(folder):
    out = {}
    if not os.path.isdir(folder):
        return out
    for f in os.listdir(folder):
        if os.path.splitext(f)[1].lower() in JPG_EXT:
            out.setdefault(os.path.splitext(f)[0].upper(), f)
    return out


def candidates(date_dir):
    """日期根下所有「带 JPG 的子文件夹」作为候选（排除工作目录）"""
    out = []
    if not os.path.isdir(date_dir):
        return out
    for name in sorted(os.listdir(date_dir)):
        p = os.path.join(date_dir, name)
        if not os.path.isdir(p) or name in SKIP_EXACT:
            continue
        if any(name.startswith(pre) for pre in SKIP_PREFIX):
            continue
        files = _list_jpg(p)
        if not files:
            continue
        out.append({'name': name, 'path': p, 'jpg': len(files)})
    return out


def _export_files(date_dir):
    return _list_jpg(os.path.join(date_dir, EXPORT_SUB))


def plan(date_dir, dirs=None):
    """对比：jpg导出 里哪些已被修图目录覆盖（=可删），以及修图目录里没对上 jpg导出 的"""
    dirs = dirs if dirs is not None else load_dirs(os.path.basename(date_dir.rstrip('\\/')))
    export = _export_files(date_dir)
    retouch = {}
    by_dir = {}
    for d in dirs:
        p = os.path.join(date_dir, d)
        f = _list_jpg(p)
        by_dir[d] = len(f)
        for stem, name in f.items():
            retouch.setdefault(stem, '%s/%s' % (d, name))
    covered = {stem: name for stem, name in export.items() if stem in retouch}
    unmatched = {stem: name for stem, name in retouch.items() if stem not in export}
    return {
        'dirs': dirs,
        'export_total': len(export),
        'retouch_dirs': [{'name': d, 'jpg': by_dir.get(d, 0)} for d in dirs],
        'retouch_total': len(retouch),
        'covered': covered,                 # jpg导出 中可删的：stem -> 文件名
        'covered_count': len(covered),
        'remaining': len(export) - len(covered),
        'unmatched_retouch': unmatched,     # 修图目录里有、jpg导出 里没有的
        'unmatched_count': len(unmatched),
    }


def cr3_count(date_dir):
    if not os.path.isdir(date_dir):
        return 0
    return sum(1 for f in os.listdir(date_dir) if f.lower().endswith('.cr3'))
