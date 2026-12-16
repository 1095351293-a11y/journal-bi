"""资金计划输入、逐笔去重与预览，使用合成数据和临时工作簿。"""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from desk_bank import cents
import desk_subjects as s


class PlanToolsTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
          create table desk_rule(id integer primary key,company_id,direction,keyword,code);
          insert into desk_rule values(1,2,'out','特别项目',50);
        """)
        conf=SimpleNamespace(EXCL='EXCL',EXCL_DEC={},COMPANIES={2:dict(cur='MOP',
            rules_in=[('租金',15)],rules_out=[('租金',50),('换汇','EXCL')])})
        codes={n:dict(id=n,direction='in' if n==15 else 'out') for n in (15,40,50,52)}
        mocked=patch.object(s,'catalog',return_value=(conf,codes))
        mocked.start()
        self.addCleanup(mocked.stop)

    def test_classify(self):
        rows=[dict(text='付工资',direction='out'),dict(text='租金',direction='in'),
              dict(text='租金',direction='out'),dict(text='特别项目',direction='out'),
              dict(text='工资',direction='out',project='【计划52】 办公费'),
              dict(text='换汇',direction='out'),dict(text='未知',direction='out')]
        self.assertEqual([x['code'] for x in s.suggest(self.db,2,rows)['items']],[40,15,50,50,52,None,None])
        self.assertIsNone(s.explicit('【计划40】 工资','in',s.catalog()[1]))

    def test_extra_scope(self):
        data=dict(text='租金',code=50,direction='out',amount='12.34')
        s.save_extra(self.db,2,'2026-12',data,cents)
        self.assertEqual(s.extras(self.db,10,'2026-12'),[])
        self.assertEqual(s.extras(self.db,2,'2027-01'),[])
        self.assertEqual(s.extras(self.db,2,'2026-12')[0]['amount'],1234)
        for bad in [dict(direction='in'),dict(amount=0),dict(code=99),dict(text='')]:
            with self.assertRaises(ValueError):
                s.save_extra(self.db,2,'2026-12',{**data,**bad},cents)

    def test_match_each_once(self):
        lines={50:[dict(estimate=10,text='付11月租金'),dict(estimate=88,text='物业管理费')]}
        items=[dict(amount=1200,text='12月租金',code=50,additional=i==3) for i in range(4)]
        rows=[dict(date='2026-12-05',text='租金',code=50,id=7,converted=-11)]
        s.supplement(lines,items,rows,'2026-12')
        self.assertEqual([a['estimate'] for a in items],[0,12,12,12])
        self.assertEqual([x['estimate'] for x in lines[50]],[0,88])

    def test_sheet_cells(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'sample.xlsx'
            wb=openpyxl.Workbook()
            ws=wb.active
            ws['D8']=0
            ws['E140']=-12.34
            wb.save(path)
            wb.close()
            rows=s.sheet_data(path)['rows']
            self.assertEqual(len(rows),133)
            self.assertEqual(rows[0]['values'][2:],[0,None])
            self.assertEqual(rows[-1]['values'][2:],[None,-12.34])


if __name__=='__main__':
    unittest.main()
