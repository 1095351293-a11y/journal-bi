"""Synthetic local benchmark. Optional pinned model; no actual accounting input."""
import os
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import agent_vectors as v
items=[
dict(cat="common",key="交通费",value="出租车和网约车按用途分类"),
dict(cat="common",key="办公用品",value="文具、复印纸统一汇总"),
dict(cat="common",key="差旅报销",value="外地公干住宿支出单列"),
dict(cat="common",key="租金",value="每月房屋租赁支出"),
dict(cat="common",key="供应商甲",value="测试A"),
dict(cat="common",key="供应商乙",value="测试B")]
with tempfile.TemporaryDirectory() as tmp:
    with patch.dict(os.environ,JOURNAL_AGENT_ONNX_DIR=tmp):
        assert v.scores('差旅',items)=={}
        assert v.recall_scores('供应商乙付款',items)=={}
        fake=Path(tmp)/'weights'; fake.mkdir()
        (fake/'tokenizer.json').write_text('{}')
        (fake/'model_int8.onnx').write_bytes(b'unverified')
        assert not v._verify(Path(tmp)) and v.scores('差旅',items)=={}
with patch.object(socket.socket,'connect',side_effect=AssertionError('network must not be used')):
    root=v.root_dir()
    if root is None or not root.exists():
        print('SKIP pinned local model unavailable; fallback verified')
    else:
        assert v._verify(root)
        raw=v.scores('房屋出租的每月费用',items)
        assert raw and raw['租金'][1]>raw['租金'][0]
        assert list(v.recall_scores('赴外地出差住宿需要单列',items))==['差旅报销']
        assert list(v.recall_scores('房屋出租的每月费用',items))==['租金']
        for q in ['项目资金余额','供应商乙付款','现金盘点','这笔货款何时到账','甲公司借款','乙公司租金业务']:
            assert v.recall_scores(q,items)=={},q
        developed=[dict(cat='common',key=k,value=val) for k,val in [
            ('仓储费','用于存货保管的成本，按仓库列示'),
            ('餐费','员工外出就餐凭证按项目归集'),
            ('设备折旧','固定资产在使用期内耗损的分摊'),
            ('银行手续费','金融机构办理汇款扣除的服务费'),
            ('客户欠款','出售商品后尚未收到买方款项'),
            ('应付账款','还未付给供货商的款项'),
            ('银行存款收益','存入金融机构取得的孳息')]]
        for q,k in [
           ('保管货品所发生的成本','仓储费'),
           ('公司人员出外用餐单据','餐费'),
           ('金融机构代办理汇款所扣费用','银行手续费'),
           ('卖出的货还没有收到对方款项','客户欠款'),
           ('欠供应商尚待支付的货款','应付账款'),
           ('把钱存入金融机构产生的利息','银行存款收益')]:
            assert list(v.recall_scores(q,developed))==[k],q
        for q in ('甲公司欠款','中国银行手续费','现金盘点','业务贷款','我要删除账本','查询欠款'):
            assert v.recall_scores(q,developed)=={},q
        assert all(not v.is_entity(k) for k in ('银行手续费','客户欠款','银行存款收益'))
        assert all(v.is_entity(k) for k in ('中国银行手续费','供应商甲','乙公司','甲项目'))
        assert not v.can_fuzzy('应付货款','客户欠款')
        assert not v.can_fuzzy('这笔欠款','应付账款')
        assert not v.can_fuzzy('应收款还有多少','应付账款')
        print('Offline pinned model: 8 positive paraphrases, 12 negatives, named-entity guard, key+value and no-network test passed.')
