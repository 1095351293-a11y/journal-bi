"""学习偏好回归，只使用内存数据库。"""
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desk_learning as learn


class LearningTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
        create table companies(id);insert into companies values(2),(10),(13);
        create table accounts(id,company_id);insert into accounts values(1,2),(2,10),(3,13);
        create table entries(id integer primary key, description,party,project,pay_method,
            account_id,date,debit,credit,transfer_id default '',group_in default 0,group_link default 0);
        create table entry_items(entry_id);
        create table entry_tags(entry_id,tag_id);
        create table desk_rule(id integer primary key,company_id,direction,keyword,code,method,tag_id,account_id);
        """)
        conf=SimpleNamespace(EXCL='EXCL',EXCL_DEC={},COMPANIES={i:dict(cur='MOP',
             rules_in=[],rules_out=[('换汇','EXCL')]) for i in (2,10)})
        codes={n:dict(id=n,hasChildren=False,direction='in' if n==15 else 'out') for n in (15,50,52)}
        mock=patch.object(learn.subjects,'catalog',return_value=(conf,codes))
        mock.start()
        self.addCleanup(mock.stop)

    def save(self,n=3,party='某单位',auto=False,account=1):
        for i in range(1,n+1):
            eid=self.db.execute("""insert into entries(description,party,project,pay_method,account_id,date,debit,credit)
                    values(?,?,'【计划50】物业','check',?,'2026-12-01',0,?)""",
                    (f'支付园区3号楼2026年{i}月物业管理费',party,account,100*i)).lastrowid
            learn.remember(self.db,eid,dict(learning={k:auto for k in learn.FIELDS}))
        return eid

    def query(self,cid=2,**kwargs):
        d=dict(text='付园区3号楼2027年01月物业管理服务费',party='',direction='out')
        return learn.match(self.db,cid,dict(d,**kwargs))

    def test_confidence_and_isolation(self):
        self.save(2)
        self.assertFalse(self.query()['fields']['project']['auto'])
        self.save(4,auto=True)
        self.assertEqual(self.query()['fields']['project']['total'],2)
        self.save(1)
        self.assertTrue(self.query()['fields']['pay_method']['auto'])
        self.assertEqual(self.query()['items'][0]['code'],50)
        self.assertFalse(self.query(10)['fields'])
        self.assertFalse(self.query(direction='in')['fields'])
        self.assertFalse(self.query(party='其他单位')['fields'])
        self.assertFalse(self.query(text='付园区4号楼物业管理费')['fields'])
        self.assertFalse(self.query(text='付园区3号楼物业管理费用')['fields']['project']['auto'])
        self.assertFalse(self.query(preserve=True)['fields']['project']['auto'])

    def test_feedback(self):
        self.save()
        row=self.db.execute('select * from entries where id=1').fetchone()
        self.db.execute("update entries set project='【计划52】办公',pay_method='remit' where id=1")
        learn.remember(self.db,1,dict(learning={}),row)
        item=self.query()['fields']
        self.assertEqual(item['project']['value'],52)
        self.assertEqual(item['pay_method']['value'],'remit')
        self.assertFalse(item['project']['auto'])
        self.assertFalse(self.query(entry=1)['fields']['project']['auto'])
        self.assertEqual(self.query(entry=1)['fields']['project']['total'],2)

    def test_management(self):
        self.save()
        snap=self.db.execute('select * from entries').fetchall()
        token=learn.groups(self.db,2)[0][0]['token']
        data=dict(token=token,op='correct',project=52,pay_method='remit')
        for bad in [dict(project=15),dict(pay_method='other'),dict(token='bad')]:
            with self.assertRaises(ValueError):
                learn.manage(self.db,2,dict(data,**bad))
        with self.assertRaises(ValueError):
            learn.manage(self.db,10,data)
        learn.manage(self.db,2,data)
        self.assertEqual(self.query()['items'][0]['code'],52)
        learn.manage(self.db,2,dict(token=token,op='ignore'))
        self.assertFalse(self.query()['fields'])
        learn.manage(self.db,2,dict(token=token,op='reset'))
        self.assertEqual(self.query()['items'][0]['code'],50)
        self.assertEqual(snap,self.db.execute('select * from entries').fetchall())

    def test_manual_rules_win(self):
        self.save()
        self.db.execute("insert into desk_rule values(1,2,'out','物业',52,'remit',null,null)")
        d=self.query()
        self.assertEqual(d['items'][0]['code'],52)
        self.assertEqual(d['fields']['pay_method']['value'],'remit')
        self.assertFalse(d['fields']['pay_method']['auto'])

    def test_exceptions(self):
        self.save()
        self.save(1,'其他单位')
        self.assertFalse(self.query()['fields'])
        self.assertTrue(self.query(party='某单位')['fields']['party']['auto'])
        self.db.execute('insert into entry_items values(1)')
        self.db.execute('update entries set group_in=1 where id=2')
        self.db.execute("update entries set transfer_id='t' where id>=3")
        self.assertFalse(self.query()['fields'])
        self.save(account=3)
        self.assertNotIn('project',self.query(13)['fields'])
        self.assertTrue(self.query(13)['fields']['pay_method']['auto'])

    def test_entry_outside_monthly_report(self):
        data=self.query(13,text='付办公费')
        self.assertTrue(data['generic'])
        self.assertEqual(data['items'][0]['code'],52)
        self.assertIsNone(self.query(13,text='付办公费',direction='in')['items'][0]['code'])
        self.assertIsNone(self.query(13,text='办公费和物业费')['items'][0]['code'])

    def test_party_rule_and_tags(self):
        self.save()
        self.db.executemany('insert into entry_tags values(?,9)',[(1,),(2,),(3,)])
        self.db.execute("insert into desk_rule values(1,2,'out','某单位',52,null,null,null)")
        info=self.query(fillParty=True)
        self.assertEqual(info['items'][0]['code'],52)
        self.assertEqual(info['fields']['tag_id'],dict(value=9,auto=False))
        self.assertEqual(self.query(fillParty=False)['items'][0]['code'],50)

    def test_normalize(self):
        self.assertEqual(learn.normalize('付2026年11月租金1,200.00元'),learn.normalize('支付1月租金800元'))
        self.assertNotEqual(learn.normalize('交19楼租金'),learn.normalize('交20楼租金'))


if __name__=='__main__':
    unittest.main()
