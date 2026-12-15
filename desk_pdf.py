"""网银文本 PDF 对账。在筛选月份前校验整份对账单，不写账本。"""
import re
import unicodedata
from datetime import date
from threading import Lock

from agent_write import _parse_date
from desk_bank import cents

_pdf_lock = Lock()
_COLUMNS = {
    'date': '交易日期|交易时间|交易日期时间|记账日期|入账日期|日期|date|transactiondate',
    'credit': '收入|收入金额|存入|存入金额|贷方金额|贷方发生额|贷方|credit|deposit|deposits',
    'debit': '支出|支出金额|取出|取款|支取金额|借方金额|借方发生额|借方|debit|withdrawal|withdrawals',
    'amount': '金额|发生额|交易金额|交易发生额|amount',
    'flag': '收支方向|借贷标志|收付标志|收支|方向|借贷|dr/cr',
    'balance': '余额|账户余额|交易后余额|账户结余|结余|balance',
    'party': '对方户名|对方账户名称|对方单位|对手户名|交易对手|对方名称|counterparty',
    'desc': '摘要|交易摘要|业务摘要|交易类型|交易说明|description|details|particulars',
    'note': '用途|附言|备注',
    'currency': '币种|币别|货币|currency',
    'account': '本方账号|账号|账户号码|accountno',
}
_CURRENCY = {'人民币':'CNY', 'RMB':'CNY', '澳门币':'MOP', '澳门元':'MOP',
             '港币':'HKD', '港元':'HKD', '美元':'USD'}
_TRAD = str.maketrans('賬帳戶餘額幣種貸對時間記發標誌轉說類別匯門澳圓銀單號內備註現國萬華',
                      '账账户余额币种贷对时间记发标志转说类别汇门澳圆银单号内备注现国万华')


def compact(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s or '').translate(_TRAD))


def columns(row):
    fields = {}
    for i, cell in enumerate(row):
        label = re.sub(r'\((?:人民币)?元\)$', '', compact(cell).lower())
        for key, pattern in _COLUMNS.items():
            if re.fullmatch(pattern, label):
                fields.setdefault(key, i)
    if 'date' in fields and ('amount' in fields or {'credit', 'debit'} <= fields.keys()):
        return fields


def money(text):
    text = compact(text).replace('−', '-')
    if text in ('', '-', '—', '--'):
        return 0
    if re.fullmatch(r'\([\d,.]+\)', text):
        text = '-' + text[1:-1]
    if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?', text):
        raise ValueError('金额格式不明确')
    return cents(text)


def check_account(account, number, currency):
    target = re.sub(r'\D', '', account['account_no'] or '')
    number = re.sub(r'[- ]', '', number)
    if number and target and number != target:
        raise ValueError('PDF 本方账号与所选账户不符，请切换账户')
    currency = currency.upper()
    if currency and _CURRENCY.get(currency, currency) != account['currency']:
        raise ValueError('PDF 币种与所选账户不符')


def amount(row, sign):
    if 'credit' in row and 'debit' in row:
        income, expense = money(row['credit']), money(row['debit'])
        if bool(income) == bool(expense):
            raise ValueError('收入、支出两列不能同时有金额或同时为空')
        return income, expense
    value = money(row['amount'])
    flag = row.get('flag', '').lower()
    if not value:
        raise ValueError('交易金额为空或零')
    if flag in ('借', '借方', '支出', '付', '付款', '出', 'd', 'dr', 'debit'):
        return 0, value
    if flag in ('贷', '贷方', '收入', '收', '收款', '入', 'c', 'cr', 'credit'):
        return value, 0
    if flag:
        raise ValueError('无法确认收支标志')
    if sign == 'in':
        return abs(value), 0
    if sign == 'out':
        return 0, abs(value)
    if sign == 'signed' or value < 0 or row['amount'].startswith('+'):
        return max(value, 0), max(-value, 0)
    raise ValueError('单金额列请指定收支口径')


def validate(rows, header):
    totals = [('本期总笔数|记录数|交易总笔数', len(rows)),
              ('收入总笔数', sum(bool(r['sourceIn']) for r in rows)),
              ('支出总笔数', sum(bool(r['sourceOut']) for r in rows)),
              ('本期总收入金额|收入总金额', sum(r['sourceIn'] for r in rows)),
              ('本期总支出金额|支出总金额', sum(r['sourceOut'] for r in rows))]
    for i, (label, expected) in enumerate(totals):
        found = re.search('('+label+r')\s*:?\s*([+-]?[\d,]+(?:\.\d{1,2})?)', header)
        if found and money(found[2]) != expected * (100 if i < 3 else 1):
            raise ValueError('PDF '+found[1]+'与明细不符，请核对原件或改用 Excel')
    if all(r['balance'] is not None for r in rows):
        def consistent(seq):
            return all(x['balance']+y['value']==y['balance'] for x,y in zip(seq,seq[1:]))
        if not consistent(rows) and not consistent(rows[::-1]):
            raise ValueError('PDF 逐笔余额与收支不衔接，请核对原件或改用 Excel')


def extract(doc, account, month, sign, detect):
    if doc.needs_pass:
        raise ValueError('PDF 已加密，请先在本机解密再上传')
    if len(doc)>150:
        raise ValueError('PDF 超过 150 页，请按较短期间重新导出')
    rows, fields, width, header = [], None, 0, ''
    for page in doc:
        p = page.number+1
        text = unicodedata.normalize('NFKC', page.get_text()).translate(_TRAD)
        if not text.strip():
            raise ValueError(f'第 {p} 页没有文字层，扫描件请先进行 OCR 或改用网银表格')
        head = re.split(r'交易时间|交易日期|流水号|记账日期',text,1)[0]
        if p == 1:
            header = head
        account_no = re.search(r'(?:^|\n)\s*(?:活期|本方|银行)?账号\s*:?\s*([\d-]{6,})', head)
        currency = re.search(r'(?:^|\n)\s*币种\s*:?\s*(人民币|[A-Za-z]{3}|澳门币|澳门元|港币|港元|美元)',head)
        if p == 1 and detect and account_no:
            cur = currency[1].upper() if currency else ''
            account = detect(account_no[1], _CURRENCY.get(cur,cur))
        check_account(account, account_no[1] if account_no else '', currency[1] if currency else '')
        tables = [t.extract() for t in page.find_tables().tables]
        if not any(any(columns(r) or fields and len(r)==width for r in table) for table in tables):
            tables = [t.extract() for t in page.find_tables(strategy='text').tables]
        seen = False
        for table in tables:
            for line, cells in enumerate(table,1):
                spec = columns(cells)
                if spec:
                    fields, width = spec, len(cells)
                    continue
                if not fields or len(cells)!=width:
                    continue
                row = {k:compact(cells[i]) for k,i in fields.items()}
                for k in ('desc','note','party'):
                    if k in fields:
                        row[k] = (cells[fields[k]] or '').replace('\n','').strip()
                raw_date = row['date']
                if re.match(r'^(本页|本期|小计|合计|总计|期初|期末|上页|承前|total)',raw_date,re.I):
                    continue
                if not any(row.get(k,'') for k in ('credit','debit','amount','balance')) and (
                        not raw_date or re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?',raw_date)):
                    if rows and row.get('note'):
                        rows[-1]['description']+=row['note']
                    continue
                source = f'第 {p} 页第 {line} 行'
                try:
                    raw_date = re.sub(r'\s+\d{1,2}:\d{2}.*$', '', cells[fields['date']].strip())
                    day = _parse_date(compact(raw_date), int(month[:4]))
                    if not day:
                        raise ValueError('交易日期无法识别')
                    date.fromisoformat(day)
                    check_account(account, row.get('account',''),row.get('currency',''))
                    inc, exp = amount(row, sign)
                    bal = money(row['balance']) if row.get('balance') not in (None,'','-','—') else None
                except ValueError as exc:
                    raise ValueError(source+' · '+str(exc)) from exc
                desc = ' · '.join(x for x in (row.get('desc'),row.get('note')) if x)
                if exp<0 or inc<0:
                    desc = ('支出冲账' if exp<0 else '收入冲账')+' · '+desc
                rows.append(dict(id=len(rows)+1, date=day, value=inc-exp, balance=bal,
                                 source=source, sourceIn=inc, sourceOut=exp,
                                 description=desc, party=row.get('party','')))
                seen = True
        if not seen:
            raise ValueError(f'第 {p} 页未识别到交易明细，请提供带日期和收支表头的文本 PDF 或网银表格')
    if not rows:
        raise ValueError('PDF 中没有交易明细')
    validate(rows, header)
    return rows, []


def read_pdf(path, account, month, sign, detect=None):
    try:
        import pymupdf
    except ImportError:
        raise ValueError('请先安装 PyMuPDF 以读取 PDF 对账单') from None
    try:
        with _pdf_lock, pymupdf.open(path, filetype='pdf') as doc:
            return extract(doc,account,month,sign,detect)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('PDF 无法解析，请检查文件是否完整或改用网银表格') from exc
