# -*- coding: utf-8 -*-
"""film.py —— SpektraLab 无头「数码照片 → 胶片冲印」批量出片

走 spektralab-host.exe 的 stdio JSON-RPC（小端 u32 header_len + u32 payload_len + JSON + binary），
一个 host 进程可以连续处理多张，比每张起一个进程快很多。

对外接口：
  available()                      → 引擎是否在（host exe + engine 目录）
  list_stocks()                    → {'films': [{id,name,type}], 'papers': [...]}
  render_batch(inputs, out_dir, film, paper, long_edge, quality, progress, should_stop)
                                   → [{'src','dst','bytes','ok','error'}]
"""
import glob, json, os, struct, subprocess, time

HOST = r"C:\Program Files\SpektraLab\spektralab-host.exe"
RES = r"C:\Program Files\SpektraLab\host\engine"
PROFILES = os.path.join(RES, 'profiles')


def available():
    return os.path.isfile(HOST) and os.path.isdir(RES)


class Host(object):
    """一个常驻的无头引擎会话（用完 shutdown）"""

    def __init__(self, log_level='error'):
        self.p = subprocess.Popen(
            [HOST, '--resources', RES, '--log-level', log_level],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.rid = 0

    def call(self, method, params=None, payload=b''):
        self.rid += 1
        header = json.dumps({'id': self.rid, 'method': method,
                             'params': params or {}}).encode('utf-8')
        self.p.stdin.write(struct.pack('<II', len(header), len(payload)) + header + payload)
        self.p.stdin.flush()
        while True:
            raw = self.p.stdout.read(8)
            if len(raw) < 8:
                raise RuntimeError('spektralab-host 关闭了 stdout')
            hlen, plen = struct.unpack('<II', raw)
            head = self.p.stdout.read(hlen)
            body = self.p.stdout.read(plen) if plen else b''
            msg = json.loads(head)
            if 'event' in msg:          # 进度事件，跳过
                continue
            return msg, body

    def close(self):
        try:
            self.call('shutdown')
        except Exception:
            pass
        for fn in (lambda: self.p.stdin.close(), lambda: self.p.wait(timeout=10)):
            try:
                fn()
            except Exception:
                pass
        try:
            self.p.kill()
        except Exception:
            pass


def list_stocks():
    """从 profiles/*.json 的 info.support 分出胶片(film)与相纸(paper)"""
    films, papers = [], []
    for f in sorted(glob.glob(os.path.join(PROFILES, '*.json'))):
        sid = os.path.splitext(os.path.basename(f))[0]
        try:
            d = json.load(open(f, encoding='utf-8'))
            info = d.get('info') or {}
            item = {'id': sid,
                    'name': info.get('name') or sid,
                    'type': info.get('type') or '',
                    'support': info.get('support') or ''}
        except Exception:
            continue
        if item['support'] == 'paper':
            papers.append(item)
        elif item['support'] == 'film':
            films.append(item)
        else:
            # 没写 support 的按文档给的相纸名单兜底
            if sid in ('kodak_portra_endura', 'kodak_endura_premier', 'kodak_supra_endura',
                       'kodak_ultra_endura', 'kodak_ektacolor_edge',
                       'fujifilm_crystal_archive_typeii', 'ilford_multigrade_iv_rc',
                       'kodak_2383', 'kodak_2393'):
                papers.append(item)
            else:
                films.append(item)
    return {'films': films, 'papers': papers}


def host_info():
    """hello：确认 Vulkan 后端可用"""
    h = Host()
    try:
        msg, _ = h.call('hello')
        return msg.get('result') if msg.get('ok') else {'ok': False, 'error': msg}
    finally:
        h.close()


def render_batch(inputs, out_dir, film=None, paper=None, long_edge=2400, quality=92,
                 progress=None, should_stop=None, fmt='jpeg'):
    """批量冲印；返回结果列表。progress(i, total, name, ok, msg)"""
    os.makedirs(out_dir, exist_ok=True)
    results = []
    total = len(inputs)
    h = Host()
    try:
        msg, _ = h.call('hello')
        if not msg.get('ok'):
            return [{'src': p, 'ok': False, 'error': 'hello 失败：%s' % json.dumps(msg.get('error'), ensure_ascii=False)}
                    for p in inputs]
        for i, src in enumerate(inputs, 1):
            if should_stop and should_stop():
                break
            name = os.path.basename(src)
            stem = os.path.splitext(name)[0]
            ext = {'jpeg': '.jpg', 'png': '.png', 'tiff': '.tif'}.get(fmt, '.jpg')
            dst = os.path.join(out_dir, stem + '_film' + ext)
            rec = {'src': src, 'dst': dst, 'ok': False}
            try:
                msg, _ = h.call('open', {'path': src})
                if not msg.get('ok'):
                    rec['error'] = 'open 失败：%s' % json.dumps(msg.get('error'), ensure_ascii=False)
                else:
                    sid = msg['result']['session']
                    delta = {}
                    if film:
                        delta['film_stock'] = film
                    if paper:
                        delta['print_stock'] = paper
                    if delta:
                        msg2, _ = h.call('set_params', {'session': sid, 'delta': delta})
                        if not msg2.get('ok'):
                            rec['error'] = 'set_params 失败：%s' % json.dumps(msg2.get('error'), ensure_ascii=False)
                    if 'error' not in rec:
                        msg3, _ = h.call('export_image', {
                            'session': sid, 'path': dst.replace('\\', '/'), 'format': fmt,
                            'quality': int(quality), 'color_space': 'sRGB',
                            'long_edge': int(long_edge)})
                        if msg3.get('ok'):
                            rec['ok'] = True
                            rec['bytes'] = (msg3.get('result') or {}).get('bytes')
                            rec['size'] = [(msg3.get('result') or {}).get('width'),
                                           (msg3.get('result') or {}).get('height')]
                        else:
                            rec['error'] = 'export 失败：%s' % json.dumps(msg3.get('error'), ensure_ascii=False)
                    try:
                        h.call('close', {'session': sid})
                    except Exception:
                        pass
            except Exception as e:
                rec['error'] = repr(e)
            results.append(rec)
            if progress:
                progress(i, total, name, rec['ok'], rec.get('error') or '')
    finally:
        h.close()
    return results


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == 'doctor':
        print(json.dumps({'available': available(), 'host': host_info(),
                          'stocks': {k: len(v) for k, v in list_stocks().items()}},
                         ensure_ascii=False, indent=1))
    else:
        s = list_stocks()
        print('胶片 %d 支：%s' % (len(s['films']), ', '.join(f['id'] for f in s['films'][:8])))
        print('相纸 %d 种：%s' % (len(s['papers']), ', '.join(p['id'] for p in s['papers'])))
