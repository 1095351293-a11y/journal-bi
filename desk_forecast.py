"""资金计划逐笔预测。输入为已分类的流水，不写账本。"""
from collections import defaultdict
from difflib import SequenceMatcher
import re
from statistics import median
import unicodedata


def month_number(value):
    return int(value[:4]) * 12 + int(value[5:7]) - 1


def history_start(month):
    year, index = divmod(month_number(month) - 24, 12)
    return f'{max(year, 1):04d}-{index + 1:02d}'


def clean(text):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', text).casefold())


def subject(text):
    # 只去掉账期，保留房号、楼座、项目号等业务标识。
    text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'(?<!\d)(?:19|20)\d{2}[./-](?:1[0-2]|0?[1-9])(?![\d月./-])', '', text)
    text = re.sub(r'(?<!\d)(?:19|20)\d{2}(?:年度?|[./-](?=\d))', '', text)
    text = re.sub(r'(?<!\d)\d{1,2}(?:[./-]\d{1,2})?月(?:份)?|\d{1,2}日|第?[一二三四1-4]季度', '', text)
    text = re.sub(r'^(?:支付|付给|付款|付|收到|收取|收|缴纳|缴交|交)(?!款)', '', text.strip())
    text = re.sub(r'\d+(?:\.\d+)?元', '', text)
    return clean(text.replace('薪金', '工资').replace('粵', '粤').replace('企业年金', '年金'))


def similarity(old, now):
    """同公司、科目、方向、币种内匹配，不凭金额相同认定为同一业务。"""
    a, b = old['subject'], now['subject']
    places = r'(?:\d+|[a-z]+)(?:室|座|栋|楼|号|期)'
    left, right = re.findall(places, a), re.findall(places, b)
    if left and right and left != right:
        return 0
    if old['party'] and now['party'] and old['party'] != now['party']:
        # 只有同一具名场地、等额租金才允许跨经办人，需在界面提示核对。
        if (old['amount'] == now['amount'] and min(len(a),len(b)) >= 7
                and '大厦' in a and '租金' in a and (a in b or b in a)):
            return 1
        return 0
    same_party = bool(old['party'] and old['party'] == now['party'])
    if a == b and (same_party or a not in ('', '无摘要', '其他', '转账')):
        return 5 if same_party else 4
    if not a or not b:
        return 0
    if same_party and old['amount'] == now['amount'] and '合作分成' in a and '合作分成' in b:
        return 3
    if left != right and not (a in b or b in a):
        return 0
    if a.replace("水电费", "水费") == b.replace("水电费", "水费") and "水电费" in a+b:
        return 2
    if same_party and '税' in a and '税' in b and (
            '税务' in a or '税务' in b) and abs(old['amount']-now['amount']) <= abs(old['amount'])*.1:
        return 2
    # 允许摘要多写付款单位或附带手续费，避免单凭同一收款人合并不同项目。
    if min(len(a), len(b)) >= 4 and (a in b or b in a):
        return 3
    if same_party and min(len(a),len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= .85:
        return 2
    return 0


def cycle(ages):
    """季度和半年需要连续两个相等间隔，年度需在相隔一年的两个月份出现。"""
    if len(ages) >= 3:
        gap = ages[1] - ages[0]
        if gap in (3, 6) and ages[2] - ages[1] == gap:
            return gap
    if len(ages) == 2 and ages[1] - ages[0] == 12:
        return 12
    return 0


def candidates(history, coverage):
    ages = sorted(history)
    last = ages[0]
    period = cycle(ages)
    recent = [age for age in ages if age <= 12]
    monthly = sum(age <= 5 for age in recent) >= 3
    if last != 1 and not (period and last == period or monthly and last == 2):
        return
    batch = history[last]
    for index, row in enumerate(batch):
        estimate = row['amount']
        reason = '沿用上月'
        review = False
        if period:
            reason = {3: '季度', 6: '半年', 12: '年度'}[period]
            if last != period:
                reason += '未到期'
                estimate = 0
            else:
                reason += '到期'
        elif '季度' in row['text'] and not monthly:
            reason = '摘要含季度，暂不逐月延续'
            estimate = 0
            review = True
        elif len(recent) == 1 and len(batch) == 1:
            if coverage >= 6 and not re.search('工资|社保|公积金|年金|租金|月租|水费|电费|水电|网费|物业管理费', row['subject']):
                estimate = 0
                review = True
                reason = f'疑似一次性 · {coverage} 个有账月仅见一次'
            else:
                reason = '样本少，沿用上月'
        elif monthly:
            # 同组同月多笔时，只比较笔数相同月份的对应序位，避免整月中位数计入多次。
            samples = [history[a][index]['amount'] for a in recent[:6] if len(history[a]) == len(batch)]
            reason = '月度规律' if last == 1 else '上月缺项，按月度规律补计'
            if len(samples) >= 3 and max(samples) - min(samples) > abs(median(samples)) * .1:
                estimate = round(median(samples))
                reason = f'浮动 · 近 {len(samples)} 次中位数'
                if abs(row['amount']) > abs(estimate) * 3:
                    review = True
                    reason += '，上次金额偏高'
        yield dict(row, estimate=estimate, reason=reason, review=review)


def learned(rows, rules, target, out_rows):
    """每条确认规律对应每月一笔，优先用来源流水，其余同名流水继续独立预测。"""
    selected = set()
    predictions = defaultdict(list)
    for rule in rules:
        code = rule['code']
        key = (code, rule['cur'], rule['income'])
        samples = {}
        for row in rows:
            age = target - month_number(row['date'])
            if not 1 <= age <= 24 or row['kind'] not in ('计入', '一次性'):
                continue
            if (row['code'], row['cur'], row['value'] >= 0) != key:
                continue
            if clean(row['party']) != clean(rule['party']) or subject(row['text']) != rule['subject']:
                continue
            amount = round(row['converted'] * (-100 if code in out_rows else 100))
            rank = (row['id'] != rule['entry'], abs(amount-rule['reference']), row['id'])
            if age not in samples or rank < samples[age][0]:
                samples[age] = (rank, row, amount)
        selected.update(r['id'] for _, r, _ in samples.values())
        recent = [samples[a] for a in sorted(samples)[:3]]
        source = recent[0][1] if recent else dict(id=rule['entry'], date=rule['date'],
                                                 text=rule['text'], party=rule['party'])
        amount = recent[0][2] if recent else rule['reference']
        estimate = rule['fixed'] or (round(median(r[2] for r in recent)) if recent else amount)
        step = rule['step']
        elapsed = target - month_number(rule['anchor'])
        due = step and elapsed >= 0 and elapsed % step == 0
        reason = '确认一次性' if not step else f'确认每 {step} 个月'
        if step:
            reason += ' · 未到期' if not due else (' · 指定金额' if rule['fixed'] else
                       f' · 近 {len(recent)} 次中位数' if recent else ' · 来源金额')
        if recent:
            values = [sample[2]/100 for sample in recent]
            day = round(median(int(sample[1]['date'][-2:]) for sample in recent))
            reason += f'（通常 {day} 日，{min(values):,.2f} 至 {max(values):,.2f}）'
        predictions[key].append(dict(id=source['id'], date=source['date'], text=source['text'],
            name=source['party'], party=clean(rule['party']), subject=rule['subject'], amount=amount,
            estimate=estimate if due else 0, reason=reason, review=False, rule=rule['id']))
    return selected, predictions


def forecast(rows, month, out_rows, coverage, rules=()):
    """每家公司单独调用，返回每科目尚未发生的金额及逐笔预测依据。"""
    target = month_number(month)
    selected, confirmed = learned(rows, rules, target, out_rows)
    groups = defaultdict(lambda: defaultdict(list))
    for key in confirmed:
        groups[key] = defaultdict(list)
    current = defaultdict(list)
    result = defaultdict(list)
    for r in rows:
        age = target - month_number(r['date'])
        code = r['code']
        if not isinstance(code, int) or not 0 <= age <= 24:
            continue
        if r['id'] in selected or age and r['kind'] == '未兑付支票':
            continue
        key = (code, r['cur'], r['value'] >= 0)
        row = dict(id=r['id'], date=r['date'], text=r['text'], name=r['party'],
                   party=clean(r['party']), subject=subject(r['text']),
                   amount=round(r['converted'] * (-100 if code in out_rows else 100)))
        if not age:
            current[key].append(row)
        elif r['kind'] == '一次性':
            if age == 1:
                result[code].append(dict(row, estimate=0, reason='一次性规则', review=False))
        elif r['kind'] == '计入':
            groups[key][row['party'], row['subject']].append((age, row))

    for key, series in groups.items():
        code = key[0]
        predictions = confirmed[key]
        has_previous = any(age == 1 for entries in series.values() for age, _ in entries)
        for entries in series.values():
            history = defaultdict(list)
            for age, row in sorted(entries, key=lambda pair: (pair[1]['amount'], pair[1]['id'])):
                history[age].append(row)
            # 摘要换写法时，隔月补计可能把上月已有的工资、租金等再算一遍。
            if has_previous and min(history) == 2:
                continue
            predictions.extend(candidates(history, coverage))

        # 先认摘要和对方一致的项，再按金额差和日期差配对。每笔流水仅用一次。
        pairs = []
        for old in predictions:
            for now in current[key]:
                score = similarity(old, now)
                if old.get('rule') and now['party']==old['party'] and now['subject']==old['subject']:
                    score = 6
                if score:
                    pairs.append((-score, abs(old['amount'] - now['amount']),
                                  abs(int(old['date'][-2:]) - int(now['date'][-2:])),
                                  old['id'], now['id'], old, now))
        used = set()
        for rank, *_, old, now in sorted(pairs):
            if old.get('matched') or now['id'] in used:
                continue
            old.update(matched=now['id'], replacement=now['amount'], estimate=0,
                       reason='已匹配本月' if rank != -1 else '同址等额租金，对方变化', review=rank == -1)
            if old['amount'] and abs(now['amount']) >= abs(old['amount']) * 3:
                old.update(review=True, spike=True, reason='本月为历史金额的 %.2f 倍' % abs(now['amount']/old['amount']))
            if old.get('rule'):
                old['reason'] = '人工确认 · ' + old['reason']
            used.add(now['id'])
        if predictions:
            result[code].extend(predictions)

    for lines in result.values():
        for line in lines:
            del line['party'], line['subject']
            for field in ('amount', 'estimate', 'replacement'):
                if field in line:
                    line[field] /= 100
    return result
