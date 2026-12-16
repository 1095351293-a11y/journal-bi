"""预测规律只使用内存库和构造流水。"""
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desk_bank import cents
from desk_forecast import forecast
from desk_patterns import applicable, change, rules, revisions


class PatternTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            create table entries(id,account_id,description,party,date,debit,credit);
            create table accounts(id,company_id,currency);
            create table desk_log(id integer primary key,at,batch,source,path,entity,op,before_json,after_json);
            insert into accounts values(1,2,'CNY');
            insert into entries values(1,1,'11月物业费','甲','2098-11-06',0,100);
        """)
        self.data = dict(step=3, month='2098-12', anchor='2098-11', amount='105.25', remember=True,
                         entry=1, text='11月物业费', party='甲', date='2098-11-06', code=50,
                         label='租赁', currency='CNY', reference=100)

    def save(self, **kwargs):
        return change(self.db, 2, {**self.data, **kwargs}, 'test', cents)['item']

    def run_plan(self, month, *rows):
        return forecast(rows,month,{50},5,applicable(self.db,2,month))[50]

    @staticmethod
    def row(i, month, amount, kind='计入'):
        return dict(id=i, date=month+'-06', text=month[-2:]+'月物业费', party='甲',
                    code=50, cur='CNY', value=-amount, converted=-amount, kind=kind)

    def test_periods(self):
        for step, due in [(1,'2098-12'),(2,'2099-01'),(3,'2099-02'),(6,'2099-05'),(12,'2099-11')]:
            r=self.save(step=step)
            self.assertEqual(self.run_plan(due)[0]['estimate'],105.25)
            if step>1:
                self.assertEqual(self.run_plan('2098-12')[0]['estimate'],0)
            self.save(id=r['id'],version=1,op='delete')

    def test_exception_and_history(self):
        r=self.save(step=1)
        args=dict(id=r['id'],version=1)
        self.save(**args,op='exception',step=0,remember=False)
        self.assertEqual(self.run_plan('2098-12')[0]['estimate'],0)
        self.assertEqual(self.run_plan('2099-01')[0]['estimate'],105.25)
        self.assertEqual(applicable(self.db,10,'2099-01'),[])
        self.save(**args,op='toggle')
        self.assertEqual(applicable(self.db,2,'2099-01'),[])
        with self.assertRaises(ValueError):
            self.save(**args,op='delete')
        self.save(id=r['id'],version=2,op='toggle')
        self.save(id=r['id'],version=3,step=1,amount='12.30')
        self.assertEqual(self.run_plan('2099-01')[0]['estimate'],12.30)
        self.assertEqual(len(revisions(self.db,2,r['id'])),4)
        self.assertEqual(revisions(self.db,10,r['id']),[])

    def test_median_and_paid(self):
        self.save(step=1,amount='')
        rows=[self.row(1,'2098-11',100,'一次性'),self.row(2,'2098-10',120),self.row(3,'2098-09',95)]
        self.assertEqual(self.run_plan('2098-12',*rows)[0]['estimate'],100)
        for kind in ('计入','未兑付支票'):
            data=self.run_plan('2098-12',*rows,self.row(4,'2098-12',70,kind))
            self.assertEqual((data[0]['matched'],data[0]['estimate']),(4,0))
        data=self.run_plan('2098-12',*rows,self.row(5,'2098-11',10))
        self.assertEqual(sum(x['estimate'] for x in data),110)

    def test_validation(self):
        for bad in [dict(step=121),dict(step=-1),dict(anchor='2098-13'),dict(amount=-1),dict(entry=42)]:
            with self.assertRaises(ValueError):
                self.save(**bad)
        with self.assertRaises(ValueError):
            change(self.db,10,self.data,'test',cents)
        self.assertEqual(rules(self.db,2),[])
        self.save()
        with self.assertRaises(ValueError):
            self.save()


if __name__=='__main__':
    unittest.main()
