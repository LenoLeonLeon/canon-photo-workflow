# -*- coding: utf-8 -*-
"""Thin python wrapper around dpp_bridge.ps1 (Win32/UIA automation for Canon DPP4)."""
import json, os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = os.path.join(HERE, 'dpp_bridge.ps1')
PS = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'

def call(cmd, timeout=90, **kw):
    # 机器休眠/时钟跳变时，调用方算出的剩余时间可能变成负数 → subprocess 会立刻超时崩掉，
    # 这里兜住下限（实测出现过 "timed out after -1448s"）。
    try:
        timeout = max(5, float(timeout))
    except Exception:
        timeout = 90
    payload = {'cmd': cmd}
    payload.update(kw)
    d = tempfile.mkdtemp(prefix='dppbr_')
    cf = os.path.join(d, 'cmd.json'); of = os.path.join(d, 'out.json')
    with open(cf, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    p = subprocess.run([PS, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', BRIDGE,
                        '-CmdFile', cf, '-OutFile', of],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
    if not os.path.exists(of):
        raise RuntimeError('bridge did not produce output.\nSTDOUT:%s\nSTDERR:%s' % (p.stdout[-2000:], p.stderr[-2000:]))
    with open(of, 'r', encoding='utf-8') as f:
        res = json.load(f)
    return res

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'windows'
    kw = {}
    for a in sys.argv[2:]:
        if '=' in a:
            k, v = a.split('=', 1)
            try: v = int(v)
            except ValueError: pass
            kw[k] = v
    print(json.dumps(call(cmd, **kw), ensure_ascii=False, indent=1)[:4000])
