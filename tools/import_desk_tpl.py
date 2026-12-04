# -*- coding: utf-8 -*-
"""把桌面版《打印模板.html》里存着的模板（localStorage 导出）搬进服务端。

桌面版把模板和底图整个塞在 localStorage：
    checkPrintTemplate_index_v2         -> [{id,name}...]
    checkPrintTemplate_tpl_<id>         -> {id,name,bg(dataURL),fields,records,settings,...}

这里只认 `tools/_desk_tpl/` 下已经导出好的中间文件（<id>.json + 同名图片），
不碰浏览器：导出那步见 tools/_dump2.mjs（puppeteer 读 edgeprof 的 localStorage）。

用法：
    python tools/import_desk_tpl.py            # 先备份，再导入，旧模板移到 templates_old_<ts>/
    python tools/import_desk_tpl.py --dry-run  # 只看会做什么
"""
import glob
import json
import os
import re
import shutil
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import print_tpl                                  # noqa: E402
from print_ai import _guess_map                   # noqa: E402  联动语义：按字段名猜

SRC = os.path.join(BASE, 'tools', '_desk_tpl')
if '--src' in sys.argv:
    _i = sys.argv.index('--src')
    if _i + 1 < len(sys.argv):
        SRC = os.path.join(BASE, sys.argv[_i + 1])
DRY = '--dry-run' in sys.argv
STAMP = time.strftime('%Y%m%d_%H%M%S')

TPL_DIR = print_tpl.TPL_DIR
BG_DIR = print_tpl.BG_DIR
PRINT_DIR = print_tpl.PRINT_DIR


def backup():
    dst = os.path.join(print_tpl.DATA_DIR, 'backups', 'print_' + STAMP)
    if DRY:
        print('[dry] 会备份到', dst)
        return dst
    shutil.copytree(PRINT_DIR, dst)
    print('已备份 data/print →', dst)
    return dst


def old_map_index():
    """旧模板里人工校准过的 map，按「模板名 + 字段名」索引，导入时继承。

    否则新导入的字段 map 全空，前端 guessMap 会按名字一股脑地猜，
    汇款单上四五个「附言」会被同时填上同一个摘要。
    """
    idx = {}
    for f in glob.glob(os.path.join(TPL_DIR, '*.json')):
        try:
            t = json.load(open(f, encoding='utf-8'))
        except Exception:
            continue
        for fd in t.get('fields') or []:
            mp = (fd.get('map') or '').strip()
            if mp:
                idx.setdefault(t.get('name', ''), {})[fd.get('name', '')] = mp
    return idx


def _bg_path(name):
    """_bgFile 里的名字是相对导出目录的文件名（tools/_desk_tpl*/xxx.jpeg）。"""
    if not name:
        return ''
    if os.path.isabs(name):
        return name
    for base in (SRC, os.path.join(BASE, 'tools')):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return ''


def _place_bg(bg_file, out_name):
    """把底图复制进 data/print/bg，返回服务端前缀路径。"""
    if not bg_file or not os.path.exists(bg_file):
        return ''
    ext = os.path.splitext(bg_file)[1] or '.jpg'
    name = out_name + ext
    if not DRY:
        shutil.copyfile(bg_file, os.path.join(BG_DIR, name))
    return print_tpl.BG_PREFIX_FILE + name


def convert(src_json, inherited):
    """桌面版模板 JSON → 服务端模板 dict（底图从 dataURL 落成文件）。"""
    t = json.load(open(src_json, encoding='utf-8'))
    bg_file = _bg_path(t.pop('_bgFile', ''))
    t.pop('_bgBytes', None)
    t['bg'] = _place_bg(bg_file, 'desk_%s' % t['id'])
    # 多页模板：第 2 页起的底图同样落盘，否则 normalize 会把整页丢掉
    for i, pg in enumerate(t.get('extraPages') or []):
        bf = _bg_path(pg.pop('_bgFile', ''))
        if bf:
            pg['bg'] = _place_bg(bf, 'desk_%s_p%d' % (t['id'], i + 1))
    # map 三级兜底：桌面版已有 → 同名旧模板继承 → 按字段名猜（猜不准留空）
    same = inherited.get(t.get('name', ''), {})
    for f in t.get('fields') or []:
        if f.get('map'):
            continue
        f['map'] = same.get(f.get('name', '')) or _guess_map(f)
    for pg in t.get('extraPages') or []:
        for f in pg.get('fields') or []:
            if f.get('map'):
                continue
            f['map'] = _guess_map(f)
    return print_tpl.normalize(t)


def main():
    srcs = [p for p in sorted(glob.glob(os.path.join(SRC, '*.json')))
            if not os.path.basename(p).startswith('_')]
    if not srcs:
        print('没有可导入的模板：', SRC)
        return 1
    backup()

    inherited = old_map_index()
    old = sorted(glob.glob(os.path.join(TPL_DIR, '*.json')))
    dest_old = os.path.join(PRINT_DIR, 'templates_old_' + STAMP)
    if old:
        if not DRY:
            os.makedirs(dest_old, exist_ok=True)
            for f in old:
                shutil.move(f, os.path.join(dest_old, os.path.basename(f)))
        print('旧模板 %d 份 → %s' % (len(old), dest_old))

    print('\n导入：')
    for s in srcs:
        t = convert(s, inherited)
        out = os.path.join(TPL_DIR, t['id'] + '.json')
        if not DRY:
            json.dump(t, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        n_map = sum(1 for f in t['fields'] if f.get('map') and f['map'] != '-')
        print('  %-18s %-18s 字段 %2d（可联动 %d）| 记录 %2d | 附加页 %d | 底图 %s'
              % (t['id'], t['name'], len(t['fields']), n_map,
                 len(t['records']), len(t.get('extraPages') or []), t['bg']))
    print('\n完成：%d 套' % len(srcs))
    return 0


if __name__ == '__main__':
    sys.exit(main())
