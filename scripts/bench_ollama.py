# -*- coding: utf-8 -*-
"""bench_ollama.py —— 本机 Ollama 视觉模型的吞吐基准（判断「加并发槽位值不值」）

测 4 种喂法，同一批图片：
  serial : 逐张单图请求
  grid   : 宫格批量（9 张拼一张图，一次请求）—— 当前生产用法
  grid2  : 2 个线程同时发宫格请求
  grid4  : 4 个线程同时发宫格请求

每轮结束记录 /api/ps 的 size_vram/size（<100% 说明有层回退到 CPU 了，速度会崩）。
用法：
  python bench_ollama.py [--n 36] [--date 2026_11_01] [--modes serial,grid,grid2,grid4]
"""
import argparse, glob, json, os, sys, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import classify

PICTURES = os.environ.get('PHOTOWF_PICTURES') or os.path.expanduser(r'~\Pictures')


def gpu_state():
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/ps', timeout=5) as r:
            d = json.loads(r.read().decode())
        if not d.get('models'):
            return {'loaded': False}
        m = d['models'][0]
        size = m.get('size') or 0
        vram = m.get('size_vram') or 0
        return {'loaded': True, 'size_gb': round(size / 1e9, 1), 'vram_gb': round(vram / 1e9, 1),
                'gpu_pct': round(100.0 * vram / size) if size else None,
                'context': m.get('context_length')}
    except Exception as e:
        return {'error': str(e)}


def pick_images(date, n):
    fs = sorted(glob.glob(os.path.join(PICTURES, date, 'jpg导出', '*.JPG')))
    if len(fs) < n:
        fs = sorted(glob.glob(os.path.join(PICTURES, '*', 'jpg导出', '*.JPG')))[:n]
    return fs[:n]


def bench_serial(paths):
    t0 = time.time()
    for p in paths:
        classify.classify_one(p)
    return time.time() - t0


def bench_grid(paths):
    t0 = time.time()
    classify.classify_paths(paths)
    return time.time() - t0


def bench_concurrent(paths, workers):
    chunks = [paths[i::workers] for i in range(workers)]
    errs = []

    def work(ps):
        try:
            classify.classify_paths(ps)
        except Exception as e:
            errs.append(str(e))

    t0 = time.time()
    ths = [threading.Thread(target=work, args=(c,)) for c in chunks if c]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    dt = time.time() - t0
    if errs:
        print('   !! 并发出现错误:', errs[:2])
    return dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=36)
    ap.add_argument('--date', default='2026_11_01')
    ap.add_argument('--modes', default='serial,grid,grid2,grid4')
    args = ap.parse_args()
    paths = pick_images(args.date, args.n)
    if not paths:
        print('没找到图片'); return 1
    print('图片 %d 张 | 模型就绪=%s | 起始显存状态=%s'
          % (len(paths), classify.server_ok(), json.dumps(gpu_state(), ensure_ascii=False)))
    print('%-8s %8s %10s %10s  %s' % ('模式', '总耗时', '每张', '每张倍率', 'GPU状态'))
    base = None
    rows = []
    for mode in args.modes.split(','):
        mode = mode.strip()
        if mode == 'serial':
            dt = bench_serial(paths)
        elif mode == 'grid':
            dt = bench_grid(paths)
        elif mode.startswith('grid') and mode[4:].isdigit():
            dt = bench_concurrent(paths, int(mode[4:]))
        else:
            continue
        per = dt / len(paths)
        if base is None:
            base = per
        st = gpu_state()
        gpu = '%s%% GPU' % st.get('gpu_pct') if st.get('loaded') else 'unloaded'
        print('%-8s %7.1fs %9.2fs %9.2fx  %s' % (mode, dt, per, base / per, gpu))
        rows.append({'mode': mode, 'total_s': round(dt, 2), 'per_image_s': round(per, 3),
                     'speedup_vs_first': round(base / per, 2), 'gpu': st})
    print('@@RESULT@@' + json.dumps(rows, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)
