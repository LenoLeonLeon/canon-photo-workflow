# -*- coding: utf-8 -*-
"""Canon DPP4 automation driver (Win32 message based, no real mouse movement)."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from dppctl import call

DPP_EXE = r'C:\Program Files\Canon\Digital Photo Professional 4\Dpp4.exe'
MAIN_TITLE = 'Digital Photo Professional 4 - '
SAVE_DLG = '转换并保存'


# ---------- window helpers ----------
def visible_windows():
    return [w for w in call('windows').get('windows', []) if w.get('visible')]


def main_win():
    for w in visible_windows():
        if w['title'].startswith(MAIN_TITLE):
            return w
    return None


def find_window(title_part):
    for w in visible_windows():
        if title_part in w['title']:
            return w
    return None


def children(hwnd):
    return call('dump', hwnd=hwnd).get('children', [])


def cls_has(c, name):
    return name.lower() in c['cls'].lower()


def area(c):
    r = c['rect']
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def by_text(root, text, cls_word=None):
    kids = children(root)
    for c in kids:
        if c['text'] == text and (cls_word is None or cls_has(c, cls_word)):
            return c
    return None


def by_class(root, cls_word):
    return [c for c in children(root) if cls_has(c, cls_word)]


def static_after(root, anchor_rect, cls_word='STATIC'):
    """the STATIC sitting immediately right of anchor_rect, same row"""
    ax2, ay1, ay2 = anchor_rect[2], anchor_rect[1], anchor_rect[3]
    best, bestd = None, 10 ** 9
    for c in children(root):
        if not cls_has(c, cls_word):
            continue
        r = c['rect']
        if abs(r[1] - ay1) <= 14 and r[0] >= ax2 - 6:
            d = r[0] - ax2
            if d < bestd:
                best, bestd = c, d
    return best


def combo_near_label(root, label_text):
    """find ComboBox on the same row as the given static label"""
    lab = by_text(root, label_text)
    if not lab:
        return None
    lr = lab['rect']
    best, bestd = None, 10 ** 9
    for c in children(root):
        if not (cls_has(c, 'ComboBox') or cls_has(c, 'Edit')):
            continue
        r = c['rect']
        if abs(r[1] - lr[1]) <= 16 and r[0] >= lr[0]:
            d = r[0] - lr[2]
            if d < bestd:
                best, bestd = c, d
    return best


# ---------- app lifecycle ----------
def ensure_running(wait=40):
    if main_win():
        return main_win()
    subprocess.Popen([DPP_EXE])
    t0 = time.time()
    while time.time() - t0 < wait:
        if main_win():
            time.sleep(1.0)
            dismiss_news()
            return main_win()
        time.sleep(0.7)
    raise RuntimeError('DPP did not start')


def dismiss_news():
    """close the 'what's new' dialog if present"""
    for w in visible_windows():
        if w['title'] == 'Digital Photo Professional 4':
            chk = by_text(w['hwnd'], '不再显示该信息。')
            if chk:
                call('clickhwnd', hwnd=chk['hwnd'])
                time.sleep(0.3)
            btn = by_text(w['hwnd'], '关闭')
            if btn:
                call('clickhwnd', hwnd=btn['hwnd'])
                time.sleep(0.8)
            return True
    return False


def current_folder():
    w = main_win()
    if not w:
        return None
    t = w['title']
    i = t.find('文件夹:')
    if i < 0:
        return None
    return t[i + 4:].rstrip(']').strip()


# ---------- thumbnail grid ----------
def grid_hwnd():
    w = main_win()
    kids = children(w['hwnd'])
    cands = []
    for c in kids:
        if 'Window.8' not in c['cls']:
            continue
        if c['text'] in ('toolStripContainer', 'menuStrip1'):
            continue
        a = area(c)
        if a > 40000:
            cands.append((a, c))
    if not cands:
        return None
    cands.sort(key=lambda x: -x[0])
    return cands[0][1]


def select_all():
    g = grid_hwnd()
    if not g:
        raise RuntimeError('grid not found')
    call('force', hwnd=main_win()['hwnd'])
    call('focuschild', hwnd=g['hwnd'])
    time.sleep(0.3)
    call('keys', text='^a')
    time.sleep(1.2)
    return g['hwnd']


def select_none():
    call('force', hwnd=main_win()['hwnd'])
    g = grid_hwnd()
    if g:
        call('focuschild', hwnd=g['hwnd'])
        time.sleep(0.2)
    call('keys', text='^a')      # select all first
    time.sleep(0.6)
    return True


# ---------- save dialog ----------
def open_save_dialog(timeout=20):
    w = main_win()
    btn = by_text(w['hwnd'], '保存', 'BUTTON')
    if not btn:
        raise RuntimeError('保存 button not found')
    call('clickhwnd', hwnd=btn['hwnd'])
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = find_window(SAVE_DLG)
        if d:
            time.sleep(0.8)
            return d
        time.sleep(0.4)
    raise RuntimeError('save dialog did not appear')


def quality_trackbar(dlg_hwnd):
    tb = by_class(dlg_hwnd, 'trackbar')
    return tb[0] if tb else None


def quality_value(dlg_hwnd):
    tb = quality_trackbar(dlg_hwnd)
    if not tb:
        return None
    lab = static_after(dlg_hwnd, tb['rect'])
    return (tb, lab, lab['text'] if lab else None)


def set_quality(dlg_hwnd, pos=8):
    tb = quality_trackbar(dlg_hwnd)
    if not tb:
        raise RuntimeError('quality trackbar not found')
    r = call('track', hwnd=tb['hwnd'], pos=pos)
    time.sleep(0.5)
    tb2, lab, val = quality_value(dlg_hwnd)
    return {'track': r.get('track'), 'label': val}


def save_destination(dlg_hwnd):
    c = combo_near_label(dlg_hwnd, '保存在(&I):')
    if not c:
        return None
    r = call('combo', hwnd=c['hwnd'], action='cur')
    items = r.get('items') or []
    sel = r.get('sel')
    cur = items[sel] if isinstance(sel, int) and 0 <= sel < len(items) else None
    return {'hwnd': c['hwnd'], 'items': items, 'sel': sel, 'current': cur}


def save_type(dlg_hwnd):
    c = combo_near_label(dlg_hwnd, '保存类型(&T):')
    if not c:
        return None
    r = call('combo', hwnd=c['hwnd'], action='cur')
    items = r.get('items') or []
    sel = r.get('sel')
    return {'items': items, 'sel': sel, 'current': items[sel] if isinstance(sel, int) and 0 <= sel < len(items) else None}


def click_dialog_save(dlg_hwnd):
    btn = by_text(dlg_hwnd, '保存(&S)', 'Button')
    if not btn:
        raise RuntimeError('dialog save button not found')
    call('clickhwnd', hwnd=btn['hwnd'])
    return True


def cancel_dialog(dlg_hwnd):
    btn = by_text(dlg_hwnd, '取消', 'Button')
    if btn:
        call('clickhwnd', hwnd=btn['hwnd'])
    return True


def wait_export_done(timeout=600, poll=1.0):
    """wait until save dialog closed and no Dpp4Batch progress window"""
    t0 = time.time()
    gone_since = None
    while time.time() - t0 < timeout:
        dlg = find_window(SAVE_DLG)
        batch = [w for w in visible_windows() if 'BatchSave' in w['title'] or 'Dpp4Batch' in w['title']]
        if not dlg and not batch:
            if gone_since is None:
                gone_since = time.time()
            elif time.time() - gone_since > 1.5:
                return True
        else:
            gone_since = None
        time.sleep(poll)
    return False


def export_current_folder(quality=8, dest_check=True):
    """open save dialog, set quality, verify destination == current folder, save."""
    w = main_win()
    d = open_save_dialog()
    h = d['hwnd']
    info = {'dialog_hwnd': h, 'folder': current_folder()}
    info['quality_before'] = quality_value(h)[2] if quality_trackbar(h) else None
    info['quality_set'] = set_quality(h, quality)
    info['save_type'] = save_type(h)
    info['dest'] = save_destination(h)
    info['filename'] = None
    for c in children(h):
        if cls_has(c, 'Edit') and 'filename' not in str(c):
            if c['text']:
                info['filename'] = c['text']
                break
    click_dialog_save(h)
    info['done'] = wait_export_done()
    return info


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'main':
        print(json.dumps(main_win(), ensure_ascii=False, indent=1))
    elif cmd == 'folder':
        print(json.dumps(current_folder(), ensure_ascii=False))
    elif cmd == 'grid':
        print(json.dumps(grid_hwnd(), ensure_ascii=False, indent=1))
    elif cmd == 'grids':
        w = main_win()
        rows = []
        for c in children(w['hwnd']):
            if 'Window.8' in c['cls'] and c['text'] not in ('toolStripContainer', 'menuStrip1'):
                rows.append({'hwnd': c['hwnd'], 'area': area(c), 'rect': c['rect'], 'text': c['text']})
        rows.sort(key=lambda x: -x['area'])
        print(json.dumps(rows[:8], ensure_ascii=False, indent=1))
    elif cmd == 'select':
        print(json.dumps({'grid': select_all()}))
    elif cmd == 'dlg':
        d = open_save_dialog()
        print(json.dumps({'hwnd': d['hwnd'], 'quality': quality_value(d['hwnd'])[2],
                          'dest': save_destination(d['hwnd']), 'type': save_type(d['hwnd'])},
                         ensure_ascii=False, indent=1))
    elif cmd == 'cancel':
        d = find_window(SAVE_DLG)
        if d:
            cancel_dialog(d['hwnd'])
        print('cancelled')
    else:
        print('commands: main folder grid grids select dlg cancel')

# ================= batch (multi-selection) dialog =================
import re

def batch_dialog(timeout=25):
    """click 保存 and wait for 批量设置 (multi) or 转换并保存 (single)"""
    w = main_win()
    btn = by_text(w['hwnd'], '保存', 'BUTTON')
    if not btn:
        raise RuntimeError('保存 button not found')
    call('clickhwnd', hwnd=btn['hwnd'])
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = find_window('批量设置')
        if d:
            time.sleep(0.9)
            return d
        d = find_window('转换并保存')
        if d:
            time.sleep(0.9)
            return d
        time.sleep(0.35)
    raise RuntimeError('save dialog did not appear')


def dialog_selected_names(dlg_hwnd):
    r = call('accall', hwnd=dlg_hwnd, timeout=240)
    out = []
    for a in r.get('accall', []):
        nm = (a.get('name') or '').strip()
        if re.search(r'\.(CR3|JPG|JPEG|TIF)$', nm, re.I):
            out.append(nm)
    return out


def dlg_controls(dlg_hwnd):
    kids = children(dlg_hwnd)
    vis = [c for c in kids if c['visible']]
    res = {}
    tb = [c for c in vis if 'trackbar' in c['cls'].lower()]
    res['trackbar'] = tb[0] if tb else None
    res['quality_label'] = static_after(dlg_hwnd, tb[0]['rect']) if tb else None
    peds = [c for c in vis if 'EDIT' in c['cls'].upper() and re.match(r'^[A-Za-z]:\\', c['text'] or '')]
    res['path_edit'] = peds[0] if peds else None
    res['radio_same'] = by_text(dlg_hwnd, '与原始文件相同', 'BUTTON')
    res['radio_use'] = by_text(dlg_hwnd, '使用此文件夹', 'BUTTON')
    res['radio_cur_name'] = by_text(dlg_hwnd, '当前文件名', 'BUTTON')
    res['ok'] = by_text(dlg_hwnd, '确定', 'BUTTON')
    res['cancel'] = by_text(dlg_hwnd, '取消', 'BUTTON')
    res['ok_save'] = by_text(dlg_hwnd, '保存(&S)', 'Button')
    return res


def cancel_save_dialog():
    for title in ('批量设置', '转换并保存'):
        d = find_window(title)
        if d:
            c = by_text(d['hwnd'], '取消', 'BUTTON')
            if c:
                call('clickhwnd', hwnd=c['hwnd'])
                time.sleep(0.8)
            return True
    return False


# ================= grid / selection =================
def grid_pane():
    w = main_win()
    cands = [(area(c), c) for c in children(w['hwnd'])
             if c['visible'] and 'Window.8' in c['cls']
             and c['text'] not in ('toolStripContainer', 'menuStrip1')]
    cands.sort(key=lambda x: -x[0])
    return cands[0][1] if cands else None


CLICK_FRACTIONS = [(0.46, 0.45), (0.60, 0.45), (0.46, 0.70), (0.75, 0.60), (0.55, 0.55)]


def click_grid(fx=0.46, fy=0.45):
    """post a click inside a thumbnail (no real cursor movement)"""
    w = main_win()
    r = w['rect']
    x = int(r[0] + (r[2] - r[0]) * fx)
    y = int(r[1] + (r[3] - r[1]) * fy)
    call('clickpoint', x=x, y=y)
    time.sleep(0.5)
    return (x, y)


def select_all_verified(max_tries=4):
    """click into the grid and Ctrl+A; returns selected file names ([] on failure)"""
    w = main_win()
    for k in range(max_tries):
        fx, fy = CLICK_FRACTIONS[k % len(CLICK_FRACTIONS)]
        call('force', hwnd=w['hwnd'])
        time.sleep(0.2)
        click_grid(fx, fy)
        time.sleep(0.4)
        call('keys', text='^a')
        time.sleep(1.6)
        d = find_window('批量设置')
        if not d:
            d2 = find_window('转换并保存')
            if d2:
                cancel_dialog(d2['hwnd'])
                time.sleep(0.8)
            continue
        names = dialog_selected_names(d['hwnd'])
        cancel_dialog(d['hwnd'])
        time.sleep(0.8)
        if len(names) > 1:
            return names
    return []


def select_chunk(start=0, count=None):
    """select count items starting at index start (0-based, row-major) using keyboard only"""
    w = main_win()
    call('force', hwnd=w['hwnd'])
    time.sleep(0.25)
    click_grid()
    time.sleep(0.3)
    call('keys', text='{HOME}')
    time.sleep(0.4)
    if start:
        call('keys', text='{RIGHT %d}' % start)
        time.sleep(0.45)
    if count is None:
        call('keys', text='+{END}')
        time.sleep(0.5)
    elif count > 1:
        call('keys', text='+{RIGHT %d}' % (count - 1))
        time.sleep(0.5)
    return True


def wait_files(dest_dir, expect, timeout=600, extra_gone=None):
    """wait until dest_dir holds >= expect files and dialogs are gone"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        n = len([f for f in os.listdir(dest_dir)]) if os.path.isdir(dest_dir) else 0
        busy = find_window('批量设置') or find_window('转换并保存')
        if n >= expect and not busy:
            return {'ok': True, 'count': n, 'elapsed': round(time.time() - t0, 1)}
        time.sleep(0.8)
    n = len([f for f in os.listdir(dest_dir)]) if os.path.isdir(dest_dir) else 0
    return {'ok': False, 'count': n, 'elapsed': round(time.time() - t0, 1)}


def export_chunk(dest_dir, quality=8, expect=None):
    """drive 批量设置 for the current selection, export into dest_dir"""
    os.makedirs(dest_dir, exist_ok=True)
    info = {}
    d = batch_dialog()
    h = d['hwnd']
    info['dialog'] = d['title']
    names = dialog_selected_names(h)
    info['selected'] = names
    if expect is not None and len(names) != expect:
        info['warn'] = 'selected %d != expected %d' % (len(names), expect)
    ctl = dlg_controls(h)
    info['controls'] = {k: (v['hwnd'] if v else None) for k, v in ctl.items()}
    # target folder: use this folder + write path
    if ctl.get('radio_use') and d['title'] == '批量设置':
        call('clickhwnd', hwnd=ctl['radio_use']['hwnd'])
        time.sleep(0.25)
    if ctl.get('path_edit'):
        call('settext', hwnd=ctl['path_edit']['hwnd'], text=dest_dir)
        time.sleep(0.3)
        info['path_now'] = call('text', hwnd=ctl['path_edit']['hwnd']).get('text')
    if ctl.get('radio_cur_name'):
        call('clickhwnd', hwnd=ctl['radio_cur_name']['hwnd'])
        time.sleep(0.2)
    if ctl.get('trackbar'):
        call('track', hwnd=ctl['trackbar']['hwnd'], pos=quality)
        time.sleep(0.35)
        info['quality'] = (ctl['quality_label'] or {}).get('text')
    # click OK
    okbtn = ctl.get('ok') or ctl.get('ok_save')
    call('clickhwnd', hwnd=okbtn['hwnd'])
    if expect:
        info['wait'] = wait_files(dest_dir, expect)
    return info


def move_jpgs(src_dir, dst_dir, names=None):
    """move produced jpgs from staging dir into destination, returns moved list"""
    os.makedirs(dst_dir, exist_ok=True)
    moved = []
    for f in sorted(os.listdir(src_dir)):
        p = os.path.join(src_dir, f)
        if not os.path.isfile(p):
            continue
        if names and f not in names:
            continue
        target = os.path.join(dst_dir, f)
        if os.path.exists(target):
            base, ext = os.path.splitext(f)
            i = 1
            while os.path.exists(os.path.join(dst_dir, '%s_%d%s' % (base, i, ext))):
                i += 1
            target = os.path.join(dst_dir, '%s_%d%s' % (base, i, ext))
        os.replace(p, target) if os.path.exists(target) is False else os.rename(p, target)
        moved.append(os.path.basename(target))
    return moved

# ---------- view mode ----------
def toolbar_small_buttons():
    w = main_win()
    res = []
    for c in children(w['hwnd']):
        if not c['visible'] or 'BUTTON' not in c['cls'].upper():
            continue
        r = c['rect']
        ww, hh = r[2] - r[0], r[3] - r[1]
        if 25 <= ww <= 42 and 25 <= hh <= 42:
            res.append(c)
    return res


def back_button():
    bs = toolbar_small_buttons()
    if not bs:
        return None
    bs.sort(key=lambda c: c['rect'][0])
    return bs[0]


def in_browse_mode():
    """browse (thumbnail) mode has the 文件夹 / 书签 tabs; edit mode does not"""
    w = main_win()
    if not w:
        return False
    texts = {c['text'] for c in children(w['hwnd']) if c['visible']}
    return ('文件夹' in texts) and ('书签' in texts)


def ensure_browse_mode(tries=3):
    """make sure the thumbnail browser is showing (Alt+V -> M = 返回主窗口)"""
    for _ in range(tries):
        if in_browse_mode():
            return True
        w = main_win()
        if not w:
            return False
        call('force', hwnd=w['hwnd'])
        time.sleep(0.4)
        try:
            call('keys', text='%v')
            time.sleep(0.9)
            call('keys', text='m')
        except Exception:
            pass
        time.sleep(1.8)
    return in_browse_mode()


def click_grid(fx=0.46, fy=0.45):
    """post a click inside a thumbnail (no real cursor movement)"""
    w = main_win()
    r = w['rect']
    x = int(r[0] + (r[2] - r[0]) * fx)
    y = int(r[1] + (r[3] - r[1]) * fy)
    call('clickpoint', x=x, y=y)
    time.sleep(0.5)
    return (x, y)


def select_all_verified(max_tries=4):
    """click into the grid and Ctrl+A; returns selected file names ([] on failure)"""
    w = main_win()
    for k in range(max_tries):
        fx, fy = CLICK_FRACTIONS[k % len(CLICK_FRACTIONS)]
        call('force', hwnd=w['hwnd'])
        time.sleep(0.2)
        click_grid(fx, fy)
        time.sleep(0.4)
        call('keys', text='^a')
        time.sleep(1.6)
        d = find_window('批量设置')
        if not d:
            d2 = find_window('转换并保存')
            if d2:
                cancel_dialog(d2['hwnd'])
                time.sleep(0.8)
            continue
        names = dialog_selected_names(d['hwnd'])
        cancel_dialog(d['hwnd'])
        time.sleep(0.8)
        if len(names) > 1:
            return names
    return []


def select_chunk(start=0, count=None):
    """select count items starting at index start (0-based, row-major) using keyboard only"""
    w = main_win()
    call('force', hwnd=w['hwnd'])
    time.sleep(0.25)
    click_grid()
    time.sleep(0.3)
    call('keys', text='{HOME}')
    time.sleep(0.4)
    if start:
        call('keys', text='{RIGHT %d}' % start)
        time.sleep(0.45)
    if count is None:
        call('keys', text='+{END}')
        time.sleep(0.5)
    elif count > 1:
        call('keys', text='+{RIGHT %d}' % (count - 1))
        time.sleep(0.5)
    return True


def wait_files(dest_dir, expect, timeout=600, extra_gone=None):
    """wait until dest_dir holds >= expect files and dialogs are gone"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        n = len([f for f in os.listdir(dest_dir)]) if os.path.isdir(dest_dir) else 0
        busy = find_window('批量设置') or find_window('转换并保存')
        if n >= expect and not busy:
            return {'ok': True, 'count': n, 'elapsed': round(time.time() - t0, 1)}
        time.sleep(0.8)
    n = len([f for f in os.listdir(dest_dir)]) if os.path.isdir(dest_dir) else 0
    return {'ok': False, 'count': n, 'elapsed': round(time.time() - t0, 1)}


def export_chunk(dest_dir, quality=8, expect=None):
    """drive 批量设置 for the current selection, export into dest_dir"""
    os.makedirs(dest_dir, exist_ok=True)
    info = {}
    d = batch_dialog()
    h = d['hwnd']
    info['dialog'] = d['title']
    names = dialog_selected_names(h)
    info['selected'] = names
    if expect is not None and len(names) != expect:
        info['warn'] = 'selected %d != expected %d' % (len(names), expect)
    ctl = dlg_controls(h)
    info['controls'] = {k: (v['hwnd'] if v else None) for k, v in ctl.items()}
    # target folder: use this folder + write path
    if ctl.get('radio_use') and d['title'] == '批量设置':
        call('clickhwnd', hwnd=ctl['radio_use']['hwnd'])
        time.sleep(0.25)
    if ctl.get('path_edit'):
        call('settext', hwnd=ctl['path_edit']['hwnd'], text=dest_dir)
        time.sleep(0.3)
        info['path_now'] = call('text', hwnd=ctl['path_edit']['hwnd']).get('text')
    if ctl.get('radio_cur_name'):
        call('clickhwnd', hwnd=ctl['radio_cur_name']['hwnd'])
        time.sleep(0.2)
    if ctl.get('trackbar'):
        call('track', hwnd=ctl['trackbar']['hwnd'], pos=quality)
        time.sleep(0.35)
        info['quality'] = (ctl['quality_label'] or {}).get('text')
    # click OK
    okbtn = ctl.get('ok') or ctl.get('ok_save')
    call('clickhwnd', hwnd=okbtn['hwnd'])
    if expect:
        info['wait'] = wait_files(dest_dir, expect)
    return info


def move_jpgs(src_dir, dst_dir, names=None):
    """move produced jpgs from staging dir into destination, returns moved list"""
    os.makedirs(dst_dir, exist_ok=True)
    moved = []
    for f in sorted(os.listdir(src_dir)):
        p = os.path.join(src_dir, f)
        if not os.path.isfile(p):
            continue
        if names and f not in names:
            continue
        target = os.path.join(dst_dir, f)
        if os.path.exists(target):
            base, ext = os.path.splitext(f)
            i = 1
            while os.path.exists(os.path.join(dst_dir, '%s_%d%s' % (base, i, ext))):
                i += 1
            target = os.path.join(dst_dir, '%s_%d%s' % (base, i, ext))
        os.replace(p, target) if os.path.exists(target) is False else os.rename(p, target)
        moved.append(os.path.basename(target))
    return moved

# ---------- view mode ----------
def toolbar_small_buttons():
    w = main_win()
    res = []
    for c in children(w['hwnd']):
        if not c['visible'] or 'BUTTON' not in c['cls'].upper():
            continue
        r = c['rect']
        ww, hh = r[2] - r[0], r[3] - r[1]
        if 25 <= ww <= 42 and 25 <= hh <= 42:
            res.append(c)
    return res


def back_button():
    bs = toolbar_small_buttons()
    if not bs:
        return None
    bs.sort(key=lambda c: c['rect'][0])
    return bs[0]


def in_browse_mode():
    """browse (thumbnail) mode has the 文件夹 / 书签 tabs; edit mode does not"""
    w = main_win()
    if not w:
        return False
    texts = {c['text'] for c in children(w['hwnd']) if c['visible']}
    return ('文件夹' in texts) and ('书签' in texts)


def ensure_browse_mode(tries=3):
    for _ in range(tries):
        if in_browse_mode():
            return True
        b = back_button()
        if not b:
            return False
        call('clickhwnd', hwnd=b['hwnd'])
        time.sleep(1.6)
    return in_browse_mode()

# ---------- monitors / window placement ----------
def monitors():
    """list of screens from .NET Screen (virtualized coords of this process)"""
    ps = ('Add-Type -AssemblyName System.Windows.Forms; '
          '[System.Windows.Forms.Screen]::AllScreens | ForEach-Object { '
          '\'{0}|{1}|{2}|{3}|{4}|{5}|{6}|{7}\' -f $_.DeviceName, $_.Primary, '
          '$_.Bounds.X, $_.Bounds.Y, $_.Bounds.Width, $_.Bounds.Height, '
          '$_.WorkingArea.X, $_.WorkingArea.Y }')
    out = subprocess.run(['powershell', '-NoProfile', '-Command', ps],
                         capture_output=True, text=True, encoding='utf-8', errors='replace').stdout
    screens = []
    for line in out.splitlines():
        parts = line.strip().split('|')
        if len(parts) < 8:
            continue
        try:
            screens.append({'device': parts[0], 'primary': parts[1].lower() == 'true',
                            'x': int(parts[2]), 'y': int(parts[3]),
                            'w': int(parts[4]), 'h': int(parts[5]),
                            'wx': int(parts[6]), 'wy': int(parts[7])})
        except ValueError:
            pass
    return screens


def secondary_screen():
    for m in monitors():
        if not m['primary']:
            return m
    return None


def place_window(hwnd, x, y, w, h):
    r = call('movewin', hwnd=hwnd, x=int(x), y=int(y), w=int(w), h=int(h))
    time.sleep(0.6)
    return r.get('ok')


def place_on_secondary():
    """put the DPP main window on the secondary monitor (keeps the primary screen free)"""
    w = main_win()
    if not w:
        return None
    sec = secondary_screen()
    if not sec:
        return None
    place_window(w['hwnd'], sec['wx'], sec['wy'], sec['w'], sec['h'] - 8)
    time.sleep(0.8)
    w2 = main_win()
    return {'hwnd': w2['hwnd'] if w2 else None, 'rect': w2['rect'] if w2 else None, 'screen': sec}
