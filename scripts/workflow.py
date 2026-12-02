# -*- coding: utf-8 -*-
"""workflow.py —— 摄影工作流统一入口（整合 导出 / 分类 / 选图台 / 修图收尾）

设计要点：
  · `plan`  **绝不改任何文件**，只算出「这次会做什么、涉及多少文件、大概多久、有什么副作用」
  · `run`   **必须带 --yes** 才会真正动手（双保险：agent 必须先问过用户）
  · `serve` 起本地选图台并（默认）在 ego 浏览器打开
  · `status` 一行看全局

阶段（stage）：
  videos    视频分流 -> %USERPROFILE%\\Videos\\<日期>\\
  export    CR3 经 DPP4 转 JPG（20 张/批，多批并发）-> <日期>\\jpg导出\\
  classify  本地 Ollama 视觉分人像/风景 -> 人像\\（风景留 jpg导出）
  index     构建选图台索引（指标/连拍/素材/人脸/缩略图）
  cleanup   按「修图导出目录」清理 jpg导出 里已被精修覆盖的临时 JPG（进回收站，可还原）
"""
import argparse, glob, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.normpath(os.path.join(HERE, '..'))
SHELF = os.path.join(SKILL_ROOT, 'photoshelf')
sys.path.insert(0, HERE)
sys.path.insert(0, SHELF)

PICTURES = os.environ.get('PHOTOWF_PICTURES') or os.path.expanduser(r'~\Pictures')
VIDEOS = os.environ.get('PHOTOWF_VIDEOS') or os.path.expanduser(r'~\Videos')
JPG_SUB = 'jpg导出'
POR_SUB = '人像'
DATE_RE = __import__('re').compile(r'^\d{4}_\d{2}_\d{2}$')
LOGDIR = os.path.join(SKILL_ROOT, 'state', 'logs')

EST_EXPORT_S = 50      # 每张 45MP 质量8 的 DPP 导出（并发后按并行度再摊）
EST_CLASSIFY_S = 3.5
EST_INDEX_S = 1.2


# ---------------- 基础 ----------------
def date_dirs(date=None):
    if date:
        p = os.path.join(PICTURES, date)
        return [p] if os.path.isdir(p) else []
    return [os.path.join(PICTURES, d) for d in sorted(os.listdir(PICTURES))
            if DATE_RE.match(d) and os.path.isdir(os.path.join(PICTURES, d))]


def scan(date_dir):
    import importer
    return importer.scan_info(date_dir)


def _index_state(date):
    try:
        import indexer
        idx = indexer.load_index(date)
        if not idx:
            return {'indexed': False}
        return {'indexed': True, 'indexed_at': idx.get('generated'),
                'photos': len(idx.get('photos') or [])}
    except Exception as e:
        return {'indexed': False, 'error': str(e)}


def _pending_classify(date_dir, info):
    """jpg导出/人像 里还没被本地模型分类过的张数"""
    try:
        st = json.load(open(os.path.join(SKILL_ROOT, 'state', 'state.json'), encoding='utf-8'))
        done = set((st.get('dates', {}).get(os.path.basename(date_dir)) or {}).get('classified', {}).keys())
    except Exception:
        done = set()
    n = 0
    for sub in (JPG_SUB, POR_SUB):
        p = os.path.join(date_dir, sub)
        if os.path.isdir(p):
            for f in os.listdir(p):
                if f.lower().endswith(('.jpg', '.jpeg')) and f not in done:
                    n += 1
    return n


def _retouch(date_dir):
    try:
        import retouch
        date = os.path.basename(date_dir)
        pl = retouch.plan(date_dir, retouch.load_dirs(date))
        return {'candidates': retouch.candidates(date_dir),
                'dirs': pl['dirs'], 'export_total': pl['export_total'],
                'covered_count': pl['covered_count'], 'remaining': pl['remaining'],
                'unmatched_count': pl['unmatched_count']}
    except Exception as e:
        return {'error': str(e)}


# ---------------- plan（只读） ----------------
def build_plan(date=None, stages=None):
    stages = stages or ['videos', 'export', 'classify', 'index']
    out = {'pictures': PICTURES, 'videos_dir': VIDEOS, 'dates': []}
    for d in date_dirs(date):
        info = scan(d)
        name = os.path.basename(d)
        idx = _index_state(name)
        rt = _retouch(d) if 'cleanup' in stages else None
        item = {
            'date': name, 'dir': d,
            'videos': len(info['videos']),
            'video_names': info['videos'][:5],
            'raws': len(info['raws']),
            'exported': info['exported'],
            'pending_export': len(info['pending']),
            'jpg_in_export': info['exported'],
            'others': len(info['others']),
            'index': idx,
            'retouch': rt,
            'pending_classify': _pending_classify(d, info),
        }
        # 估时
        est = 0
        if 'videos' in stages:
            est += 5
        if 'export' in stages:
            est += int(len(info['pending']) * EST_EXPORT_S / 3.0)   # 并发约 3 路
        if 'classify' in stages and 'index' not in stages:
            est += int(item['pending_classify'] * EST_CLASSIFY_S)
        if 'index' in stages:
            # 含：CPU 指标(0.11s/张，与模型重叠) + 模型分类(0.30s/张) + 人脸 + 缩略图
            est += int(len(info['raws']) * 0.35)
        item['est_seconds'] = est
        item['est_human'] = '%d 分 %d 秒' % (est // 60, est % 60)
        out['dates'].append(item)
    out['total_est_seconds'] = sum(x['est_seconds'] for x in out['dates'])
    out['total_est_human'] = '%d 分 %d 秒' % (out['total_est_seconds'] // 60, out['total_est_seconds'] % 60)
    return out


def print_plan(plan, stages):
    print('=' * 68)
    print('摄影工作流 计划（未做任何修改）')
    print('=' * 68)
    print('素材根目录 : %s' % plan['pictures'])
    print('视频去向   : %s' % plan['videos_dir'])
    print('阶段       : %s' % ','.join(stages))
    print('预计总耗时 : %s' % plan['total_est_human'])
    print('-' * 68)
    for it in plan['dates']:
        print('【%s】' % it['date'])
        print('  视频待移 : %d 个' % it['videos'])
        print('  RAW 总数 : %d 张（已导出 %d，待导出 %d）'
              % (it['raws'], it['exported'], it['pending_export']))
        if it['others']:
            print('  其它文件 : %d 个（不动）' % it['others'])
        print('  待分类   : %d 张 JPG' % it['pending_classify'])
        print('  选图索引 : %s' % ('已建 @ ' + str(it['index'].get('indexed_at'))
                                  if it['index'].get('indexed') else '未建'))
        if it.get('retouch') and 'error' not in it['retouch']:
            r = it['retouch']
            if r.get('dirs'):
                print('  可清理 JPG: %d 张（修图目录 %s 已覆盖；jpg导出 共 %d 张）'
                      % (r['covered_count'], r['dirs'], r['export_total']))
            else:
                print('  可清理 JPG: 尚未指定「修图导出目录」')
        print('  预计     : %s' % it['est_human'])
    print('-' * 68)
    print('副作用：视频是【移动】；导出只新建 JPG 不动 CR3；分类会把判定为人像的 JPG 移到 人像\\；')
    print('        索引只写 state/shelf 缓存；清理只把「已被精修覆盖」的临时 JPG 送回收站（可还原）。')


# ---------------- run ----------------
def _mklog():
    os.makedirs(LOGDIR, exist_ok=True)
    path = os.path.join(LOGDIR, 'workflow-%s.log' % time.strftime('%Y%m%d-%H%M%S'))
    f = open(path, 'a', encoding='utf-8')

    def log(*a):
        s = ' '.join(str(x) for x in a)
        f.write('[%s] %s\n' % (time.strftime('%H:%M:%S'), s)); f.flush()
        print('[%s] %s' % (time.strftime('%H:%M:%S'), s), flush=True)
    log.path = path
    return log


def do_videos(date_dir, log):
    import importer
    info = scan(date_dir)
    if not info['videos']:
        log('  无视频'); return 0
    moved = importer.move_videos(info, log)
    log('  移动 %d 个视频 -> %s' % (len(moved), os.path.join(VIDEOS, os.path.basename(date_dir))))
    return len(moved)


def do_export(date_dir, log, quality=8, batch=20):
    info = scan(date_dir)
    if not info['pending']:
        log('  没有待导出的 RAW（已全部导出）'); return 0
    log('  %d 张待导出，调用 batch_export_inplace.py（%d 张/批，多批并发）' % (len(info['pending']), batch))
    py = sys.executable
    p = subprocess.run([py, os.path.join(HERE, 'batch_export_inplace.py'), date_dir,
                        '--batch', str(batch), '--quality', str(quality)])
    log('  导出进程退出码 %s' % p.returncode)
    return len(info['pending'])


def do_classify(date_dir, log):
    import importer
    info = scan(date_dir)
    res = importer.classify_exported(info, log)
    log('  分类：人像 %d / 风景 %d / 未判定 %d'
        % (len(res['portraits']), len(res['landscapes']), len(res['unknown'])))
    return len(res['portraits'])


def do_index(date_dir, log, force=False, move_portraits=True):
    """建索引；分类/人脸/移人像都在索引里一次做完（不再由 classify 阶段调模型）"""
    import indexer
    date = os.path.basename(date_dir)

    def prog(stage, pct, msg=''):
        log('  [索引] %-8s %5.1f%%  %s' % (stage, pct, msg))

    # 已有索引但照片数与现状不一致（新导出了 JPG / 有人像被移走）→ 自动强制重建
    info = scan(date_dir)
    try:
        cur = len([f for f in os.listdir(info['jpg_dir'])
                   if f.lower().endswith(('.jpg', '.jpeg'))]) if os.path.isdir(info['jpg_dir']) else 0
        cur += info.get('portrait_jpg', 0)
        old = indexer.load_index(date)
        if old and len(old.get('photos') or []) != cur:
            force = True
            log('  索引里有 %d 张、当前有 %d 张 → 自动重建'
                % (len(old.get('photos') or []), cur))
    except Exception:
        pass

    idx = indexer.build_index(date, force=force, progress=prog, move_portraits=move_portraits)
    n = len(idx.get('photos') or [])
    kinds = idx.get('kinds') or {}
    moved = idx.get('moved_portraits') or []
    tm = idx.get('timing') or {}
    log('  索引完成：%d 张（人像 %d / 风景 %d）；移入 人像/ %d 张；'
        '分类耗时 %.1fs，重叠=%s，人脸批量=%s，总耗时 %.1fs'
        % (n, kinds.get('portrait', 0), kinds.get('landscape', 0), len(moved),
           tm.get('classify_s', 0), tm.get('overlap'), tm.get('face_batch'),
           idx.get('build_seconds', 0)))
    return n


def do_cleanup(date_dir, log, apply=False):
    import retouch
    date = os.path.basename(date_dir)
    dirs = retouch.load_dirs(date)
    if not dirs:
        log('  未指定「修图导出目录」，跳过（在选图台点「清理」并勾选目录后可再来）'); return 0
    pl = retouch.plan(date_dir, dirs)
    log('  修图目录 %s 覆盖 %d 张；jpg导出 共 %d 张，可清理 %d 张，剩 %d 张'
        % (dirs, pl['covered_count'], pl['export_total'], pl['covered_count'], pl['remaining']))
    if not apply:
        log('  （只报告，不删除）'); return pl['covered_count']
    if not pl['covered']:
        return 0
    import serve
    paths = [os.path.join(os.path.join(date_dir, JPG_SUB), name) for name in pl['covered'].values()]
    ok, msg = serve.recycle(paths)
    log('  回收站：%s（%s）' % (ok, msg))
    return len(paths) if ok else 0


def cmd_run(args):
    stages = args.stages.split(',') if args.stages else ['videos', 'export', 'index']
    # 索引里已经包含「模型分类 + 移人像」，同时给 classify 就不必再跑一遍模型
    classify_covered = 'index' in stages and 'classify' in stages
    if getattr(args, 'offline', False):
        ok, detail = check_offline()
        if not ok:
            print('[X] 离线自检未通过，先修好再跑：')
            print(json.dumps(detail, ensure_ascii=False, indent=1))
            return 2
        print('[OK] 离线模式：本机模型 %s 就绪，代码无外网调用，全部步骤只在本机完成 '
              % (detail['ollama'].get('models') or []))
    targets = date_dirs(args.date)
    if not targets:
        print('没有找到日期文件夹'); return 1
    plan = build_plan(args.date, stages)
    print_plan(plan, stages)
    if not args.yes:
        print()
        print('!! 这是【计划模式】。确认后请加 --yes（或先让用户同意）再执行。')
        return 0
    log = _mklog()
    log('workflow 开始，阶段=%s，日期=%s' % (stages, [os.path.basename(t) for t in targets]))
    summary = []
    for d in targets:
        name = os.path.basename(d)
        log('=' * 60); log('【%s】' % name)
        got = {}
        try:
            if 'videos' in stages:
                log('[1] 视频分流'); got['videos'] = do_videos(d, log)
            if 'export' in stages:
                log('[2] RAW -> JPG'); got['export'] = do_export(d, log, args.quality, args.batch)
            if 'classify' in stages and not classify_covered:
                log('[3] 人像/风景分类（单独跑，宫格批量）'); got['portraits'] = do_classify(d, log)
            elif classify_covered:
                log('[3] 人像/风景分类：已并入索引（只判一次，不重复调模型）')
            if 'index' in stages:
                log('[4] 构建选图台索引（含分类 + 移人像 + 人脸评分）')
                got['indexed'] = do_index(d, log, force=args.force_index, move_portraits=True)
            if 'cleanup' in stages:
                log('[5] 清理临时 JPG'); got['cleaned'] = do_cleanup(d, log, apply=args.apply_cleanup)
        except Exception as e:
            import traceback
            log('!! %s 出错: %s' % (name, e)); log(traceback.format_exc())
            got['error'] = str(e)
        summary.append((name, got))
    log('=' * 60)
    for name, got in summary:
        log('%s -> %s' % (name, json.dumps(got, ensure_ascii=False)))
    log('日志：%s' % log.path)
    if args.serve:
        log('按 --serve 要求，起选图台并打开浏览器…')
        rc = cmd_serve(argparse.Namespace(port=8787, open=False, browse=True))
        log('选图台：%s' % ('已就绪' if rc == 0 else '启动失败'))
    else:
        log('下一步：python workflow.py serve   （起选图台筛图/打星/送 PS）')
    return 0


# ---------------- serve ----------------
def cmd_serve(args):
    import urllib.request
    url = 'http://127.0.0.1:%d/' % args.port
    def alive():
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d/api/health' % args.port, timeout=2) as r:
                return r.status == 200
        except Exception:
            return False
    if not alive():
        py = sys.executable
        cmd = '"%s" "%s" --port %d %s' % (py, os.path.join(SHELF, 'serve.py'), args.port,
                                          '--open' if args.open else '')
        subprocess.run(['powershell', '-NoProfile', '-Command',
                        'Invoke-CimMethod -ClassName Win32_Process -MethodName Create '
                        '-Arguments @{CommandLine=\'%s\'}' % cmd], capture_output=True)
        t0 = time.time()
        while time.time() - t0 < 25 and not alive():
            time.sleep(0.8)
    if alive():
        print('选图台已就绪：%s' % url)
        if args.browse:
            try:
                import serve
                print('已在 ego 浏览器打开：%s' % (serve.open_in_ego(url) and url))
            except Exception as e:
                print('打开浏览器失败：%s' % e)
        return 0
    print('选图台启动失败，看看 %s' % os.path.join(SHELF, '_serve.log'))
    return 1


# ---------------- status ----------------
def cmd_status(args):
    plan = build_plan(None, ['videos', 'export', 'classify', 'index'])
    rows = []
    for it in plan['dates']:
        rows.append({'date': it['date'], 'cr3': it['raws'], 'jpg': it['exported'],
                     'pending_export': it['pending_export'], 'videos': it['videos'],
                     'indexed': it['index'].get('indexed'),
                     'indexed_at': it['index'].get('indexed_at')})
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    return 0


def check_offline():
    """离线可用性自检：所有依赖都必须在本机。返回 (ok, 明细 dict)"""
    import urllib.request
    detail = {}
    # 1) 本地视觉模型
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=4) as r:
            tags = json.loads(r.read().decode())
        names = [m.get('name') for m in tags.get('models') or []]
        detail['ollama'] = {'up': True, 'models': names}
    except Exception as e:
        detail['ollama'] = {'up': False, 'error': str(e)}
    # 2) 代码里不该有外网调用
    import glob as _g
    import re as _re
    here = os.path.dirname(os.path.abspath(__file__))
    bad = []
    for f in _g.glob(os.path.join(here, '*.py')) + _g.glob(
            os.path.normpath(os.path.join(here, '..', 'photoshelf', '*.py'))):
        try:
            txt = open(f, encoding='utf-8', errors='replace').read()
        except Exception:
            continue
        for m in _re.finditer(r'https?://([\w\.\-]+)', txt):
            host = m.group(1)
            if host not in ('127.0.0.1', 'localhost', 'ns.adobe.com', 'www.w3.org'):
                bad.append('%s -> %s' % (os.path.basename(f), host))
    detail['external_urls'] = bad
    # 3) 外部程序（都在本机）
    import importer
    detail['local_tools'] = {
        'dpp': bool(os.path.isfile(r'C:\Program Files\Canon\Digital Photo Professional 4\Dpp4.exe')),
        'spektralab': os.path.isfile(r'C:\Program Files\SpektraLab\spektralab-host.exe'),
        'sequator': os.path.isfile(r'C:\Program Files\Sequator\Sequator.exe'),
    }
    ok = (detail['ollama'].get('up') and not bad
          and 'qwen3.6:35b' in (detail['ollama'].get('models') or []))
    return ok, detail


def cmd_offline(args):
    ok, detail = check_offline()
    print(json.dumps({'offline_ready': ok, 'detail': detail}, ensure_ascii=False, indent=1))
    if not ok:
        print('\n提示：需要本机 ollama 在跑且装了 qwen3.6:35b；外网调用必须为 0 条。')
    return 0 if ok else 1


def cmd_doctor(args):
    import importer
    out = {'importer': importer.doctor()}
    try:
        import dpp
        out['dpp'] = {'running': bool(dpp.main_win()),
                      'folder': dpp.current_folder(),
                      'browse_mode': dpp.in_browse_mode()}
    except Exception as e:
        out['dpp'] = {'error': str(e)}
    try:
        import urllib.request
        with urllib.request.urlopen('http://127.0.0.1:8787/api/health', timeout=2) as r:
            out['photoshelf_server'] = r.status == 200
    except Exception:
        out['photoshelf_server'] = False
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser(description='摄影工作流统一入口')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_run = sub.add_parser('run', help='执行（默认只看计划，带 --yes 才动手）')
    p_run.add_argument('--date', help='只处理某一天，如 2026_11_01')
    p_run.add_argument('--stages', default='videos,export,classify,index',
                       help='逗号分隔：videos,export,classify,index,cleanup')
    p_run.add_argument('--quality', type=int, default=8)
    p_run.add_argument('--batch', type=int, default=20)
    p_run.add_argument('--force-index', action='store_true')
    p_run.add_argument('--apply-cleanup', action='store_true', help='cleanup 阶段真的删（进回收站）')
    p_run.add_argument('--yes', action='store_true', help='确认执行（否则只打印计划）')
    p_run.add_argument('--offline', action='store_true',
                       help='离线模式：先自检本机模型/工具齐全，全部步骤只在本机跑')
    p_run.add_argument('--serve', action='store_true',
                       help='跑完自动起选图台并在 ego 浏览器打开（等价于再跑一条 serve）')
    p_run.set_defaults(func=cmd_run)

    p_plan = sub.add_parser('plan', help='只出计划，不改任何文件')
    p_plan.add_argument('--date')
    p_plan.add_argument('--stages', default='videos,export,classify,index,cleanup')
    p_plan.set_defaults(func=lambda a: (print_plan(build_plan(a.date, a.stages.split(',')),
                                                  a.stages.split(',')), 0)[1])

    p_srv = sub.add_parser('serve', help='起选图台（本地 web）')
    p_srv.add_argument('--port', type=int, default=8787)
    p_srv.add_argument('--open', action='store_true', help='服务端自己打开浏览器（start.bat 用）')
    p_srv.add_argument('--browse', action='store_true', help='由本进程在 ego 浏览器打开')
    p_srv.set_defaults(func=cmd_serve)

    p_st = sub.add_parser('status', help='一行看全局')
    p_st.set_defaults(func=cmd_status)

    p_doc = sub.add_parser('doctor', help='自检：目录/本地模型/选图台/DPP')
    p_doc.set_defaults(func=cmd_doctor)

    p_off = sub.add_parser('offline', help='离线自检：确认整条流程不依赖外网')
    p_off.set_defaults(func=cmd_offline)

    args = ap.parse_args()
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main() or 0)
