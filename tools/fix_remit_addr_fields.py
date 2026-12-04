# -*- coding: utf-8 -*-
"""一次性：整理两张汇款单的「汇款人地址」栏位（坐标按底图实测线位定的）。

实测（用 PIL 扫底图暗线）：
  华人银行汇款单  汇款人信息框：勾选行 152.06~157.87mm，地址框 157.87~169.08mm，
                  内容格左边界 x=24.85mm；电话行 169.08~174.62mm
  中银汇款单      匯款人地址格 60.90~69.84mm、x 29.9~105.7mm，整格被
                  「按賬戶留存地址 As same as the A/C address」提示占满（x 54.6~81.4），
                  没有空白可写 —— 所以不加栏位，档案里的地址中银单不印

处理：
  1. 华人单原「匯款人地址①」（x=27 y=156.6，落在勾选行上，值一直是 ✔）改名为
     「按賬戶留存地址（勾選）」，免得被当成地址栏
  2. 华人单地址框里补两行：匯款人地址1 / 匯款人地址2
  3. 清掉之前误加的「匯款人地址②」（华人单）与「匯款人地址」（中银单）

用法：python tools/fix_remit_addr_fields.py [--dry-run]    幂等，可重复跑
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get('JOURNAL_DATA_DIR') or os.path.join(BASE, 'data')
TPL_DIR = os.path.join(DATA_DIR, 'print', 'templates')
DRY = '--dry-run' in sys.argv

# 模板 id → 动作
RENAME = {
    'tmwbhxefvu92ae': [('rm_addr', '按賬戶留存地址（勾選）')],
}
ADD = {
    'tmwbhxefvu92ae': [
        {'id': 'rm_addr_l1', 'name': '匯款人地址1', 'x': 27.0, 'y': 161.8, 'size': 2.8},
        {'id': 'rm_addr_l2', 'name': '匯款人地址2', 'x': 27.0, 'y': 166.0, 'size': 2.8},
    ],
}
# 挪位置：id → (x, y)。
# 勾选框方块实测（扫底图暗线）x 27.14~30.39mm、y 153.55~156.66mm，
# 原来 (27.0, 156.6) 正好落在框里 —— 之前误以为它压在印刷字上，挪到 (16.8,151.9) 是错的，
# 这里挪回去。量坐标别靠肉眼估渲染图，用 PIL 扫暗线才准。
MOVE = {
    'tmwbhxefvu92ae': [('rm_addr', 27.0, 156.6)],
}
# 之前误加的，按 id 删掉
DROP = {
    'tmwbhxefvu92ae': ['rm_addr2'],
    'tmwvqb53k4lbp5': ['fmwvqremitaddr'],
}


def main():
    n = 0
    for tid in sorted(set(list(RENAME) + list(ADD) + list(DROP))):
        p = os.path.join(TPL_DIR, tid + '.json')
        if not os.path.isfile(p):
            print('缺模板文件：', p)
            continue
        t = json.load(open(p, encoding='utf-8'))
        fields = t['fields']
        changed = False

        for fid, newname in RENAME.get(tid, []):
            for f in fields:
                if f.get('id') == fid and f.get('name') != newname:
                    print('  改名 %s：%s → %s' % (t['name'], f['name'], newname))
                    f['name'] = newname
                    changed = True
                    n += 1

        for fid, nx, ny in MOVE.get(tid, []):
            for f in fields:
                if f.get('id') == fid and (f.get('x') != nx or f.get('y') != ny):
                    print('  挪位 %s / %s：(%s, %s) → (%s, %s)'
                          % (t['name'], f['name'], f.get('x'), f.get('y'), nx, ny))
                    f['x'], f['y'] = nx, ny
                    f['dx'], f['dy'] = nx, ny
                    changed = True
                    n += 1

        drop = set(DROP.get(tid, []))
        if drop:
            keep = [f for f in fields if f.get('id') not in drop]
            if len(keep) != len(fields):
                print('  删除 %s：%s' % (t['name'], '、'.join(
                    f['name'] for f in fields if f.get('id') in drop)))
                fields = keep
                t['fields'] = fields
                changed = True
                n += 1

        have = {f.get('id') for f in fields}
        names = {f.get('name') for f in fields}
        for a in ADD.get(tid, []):
            if a['id'] in have or a['name'] in names:
                continue
            f = {
                'id': a['id'], 'name': a['name'],
                'x': a['x'], 'y': a['y'], 'size': a['size'],
                'on': True, 'auto': None, 'autoSrc': False, 'kind': None,
                'dx': a['x'], 'dy': a['y'], 'dsize': a['size'],
                'def': '', 'font': '', 'bold': False,
                'color': '#111111', 'spacing': 0.0, 'map': '-',
            }
            # 插到「按賬戶留存地址（勾選）」/已有地址行后面，字段列表顺序才顺
            idx = len(fields)
            for i, old in enumerate(fields):
                nm = str(old.get('name') or '')
                if nm.startswith('按賬戶留存地址') or nm.startswith('匯款人地址'):
                    idx = i + 1
            fields.insert(idx, f)
            changed = True
            n += 1
            print('  + %s / %s  x=%s y=%s' % (t['name'], f['name'], f['x'], f['y']))

        if changed and not DRY:
            json.dump(t, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('完成：改动 %d 处%s' % (n, '（dry-run，未落盘）' if DRY else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
