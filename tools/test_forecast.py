"""逐笔资金预测回归用例，仅使用构造流水。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desk_forecast import forecast, month_number, history_start


def entry(i, age, amount, text='办公室租金', party='甲', kind='计入', code=50, cur='CNY'):
    y, m = divmod(month_number('2026-01') - age, 12)
    return dict(id=i, date=f'{y}-{m+1:02d}-05', text=text, party=party,
                value=-amount, converted=-amount, kind=kind, code=code, cur=cur)


def lines(*rows, coverage=2):
    return forecast(rows, '2026-01', {50}, coverage).get(50, [])


class ForecastTest(unittest.TestCase):
    def test_replace_only_matching_entry(self):
        data = lines(entry(1, 1, 100, '2025年12月租金'), entry(2, 1, 70, party='乙'),
                     entry(3, 0, 80, '支付2026年1月租金'), entry(4, 0, 12, party='丙'))
        self.assertEqual([(x['id'], x.get('matched'), x['estimate']) for x in data],
                         [(1, 3, 0), (2, None, 70)])
        self.assertEqual(80 + 12 + sum(x['estimate'] for x in data), 162)

    def test_duplicate_amounts_and_pending(self):
        data = lines(entry(1, 1, 100), entry(2, 1, 100), entry(3, 1, 50),
                     entry(4, 0, 51, kind='未兑付支票'), entry(5, 0, 100),
                     entry(6, 1, 200, kind='未兑付支票'))
        self.assertEqual(sum(x['estimate'] for x in data), 100)
        self.assertEqual({x['matched'] for x in data if x.get('matched')}, {4, 5})
        self.assertEqual(next(x['matched'] for x in data if x['id']==3), 4)

    def test_isolate_unrelated(self):
        for row in (entry(2, 0, 100, party='乙'), entry(2, 0, 100, cur='HKD'),
                    entry(2, 0, 100, code=52), entry(2, 0, -100), entry(2, 0, 100, '设备费')):
            self.assertEqual(lines(entry(1, 1, 100), row)[0]['estimate'], 100)
        self.assertEqual(lines(entry(1, 1, 100, 'A座101室租金'), entry(2, 0, 100, 'A座102室租金'))[0]['estimate'], 100)

    def test_suspected_and_explicit_oneoff(self):
        row = entry(1, 1, 150, '屋顶整修')
        self.assertEqual(lines(row)[0]['estimate'], 150)
        check = lines(row, coverage=9)[0]
        self.assertTrue(check['review'])
        self.assertEqual(check['estimate'], 0)
        self.assertEqual(lines(entry(2, 1, 150, kind='一次性'))[0]['estimate'], 0)
        self.assertEqual(lines(entry(3, 0, 50, kind='一次性')), [])

    def test_periods_and_horizon(self):
        self.assertEqual(history_start('2026-01'), '2024-01')
        for period in (3, 6, 12):
            ages = range(period, 25, period)
            self.assertEqual(lines(*(entry(a, a, 10) for a in ages))[0]['estimate'], 10)
            self.assertEqual(lines(*(entry(a, a, 10) for a in range(1, 25, period)))[0]['estimate'], 0)
        self.assertEqual(lines(entry(1, 25, 100), entry(2, -1, 100)), [])

    def test_variable_missing_and_spike(self):
        history = [entry(i, i, v) for i, v in enumerate((1000, 120, 100), 1)]
        self.assertEqual(lines(*history)[0]['estimate'], 120)
        self.assertEqual(lines(*(entry(i, i, 90) for i in (2,3,4)))[0]['estimate'], 90)
        alert = lines(entry(1, 1, 100), entry(2, 0, 1000))[0]
        self.assertTrue(alert['spike'])
        self.assertEqual((alert['replacement'], alert['estimate']), (1000, 0))


if __name__ == '__main__':
    unittest.main()
