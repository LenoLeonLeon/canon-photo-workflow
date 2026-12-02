# -*- coding: utf-8 -*-
"""把 photoshelf 索引里的星级/保留标记批量写回 CR3 的 XMP sidecar。

用法：
    python xmp_sync.py 2026_11_01          # 同步该日期所有已打星/已保留的照片
    python xmp_sync.py 2026_11_01 --dry    # 只报告会写哪些，不落盘
"""
import os, sys, json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import indexer, xmp


def main(argv):
    date = argv[1] if len(argv) > 1 else (indexer.list_dates() or [''])[-1]
    dry = '--dry' in argv
    pull = '--pull' in argv      # 反向：从 XMP 读回星级/绿标
    idx = indexer.load_index(date)
    if not idx:
        print('该日期还没索引:', date)
        return 1
    if pull:
        n = chg = 0
        for p in idx['photos']:
            cr3 = os.path.join(idx['dir'], p['cr3']) if p.get('cr3') else None
            if not cr3 or not os.path.exists(cr3):
                continue
            st = xmp.pull_one(cr3)
            if not st['exists']:
                continue
            n += 1
            u = p['user']
            if st.get('rating') is not None and int(st['rating']) != int(u.get('rating') or 0):
                u['rating'] = int(st['rating']); u['rating_src'] = 'xmp'; chg += 1
            if st.get('label') is not None:
                keep = str(st['label']).lower() == 'green'
                if keep != bool(u.get('keep')):
                    u['keep'] = keep; u['keep_src'] = 'xmp'; chg += 1
        if not dry:
            indexer.save_index(idx)
        print('%s：有 sidecar %d 张，星级/保留变化 %d 张' % ('读回' if not dry else '将读回', n, chg))
        return 0

    bd = xmp.backup_dir_for(idx['dir'])
    backed = set()
    n = skip = 0
    for p in idx['photos']:
        rating = p['user'].get('rating') or 0
        keep = bool(p['user'].get('keep'))
        if not rating and not keep:
            continue
        cr3 = os.path.join(idx['dir'], p['cr3']) if p.get('cr3') else None
        if not cr3 or not os.path.exists(cr3):
            skip += 1
            continue
        if dry:
            print('  would write:', os.path.basename(cr3), 'rating=%d keep=%s' % (rating, keep))
            n += 1
            continue
        ok, msg = xmp.set_rating(cr3, rating, keep=keep, backup_dir=bd, backed=backed)
        print('  %-16s %s %s' % (os.path.basename(cr3), 'OK ' if ok else 'FAIL', msg))
        n += 1 if ok else 0
    print('\n%s %d 张%s' % ('将写入' if dry else '已写入', n,
                            '，%d 张无 CR3 跳过' % skip if skip else ''))
    if not dry and n:
        print('备份目录:', bd)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
