"""Offline BAAI bge-small-zh-v1.5 (verified public INT8 ONNX conversion).

No downloads, pickle weights, remote code, telemetry or remote API at runtime.
Only verified model and tokenizer bytes. Missing dependency/model falls back.
Embeddings remain in process memory and are never written to disk.
"""
import hashlib
import math
import os
import re
import sys
import threading
from pathlib import Path

MODEL_REVISION='75c43b069aac4d136ba6bc1122f995fedcfd2781'
MODEL_SHA='b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5'
TOKEN_SHA='48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26'
TOKEN_BLOB='cdb3043fc938fc918c06e66cf704c2ba58f88747'
LOCK=threading.RLock()
_ENGINE=None
_LAST=None
_MAX=48
# Names/identifiers are deliberately not fuzzy matched. Do not confuse similar entities.
_GENERIC=re.compile(r'银行(?:手续费|服务费|存款(?:收益|利息)?|利息|结算费|转账费)|客户(?:欠款|应收款|回款|预收款)|供应商(?:应付款|欠款|预付款)|账户(?:余额|管理费)|公司(?:总体|合计|余额|支出|收入|费用|人员|员工)')
_ENTITY=re.compile(r'公司|集团|有限|银行|商户|客户|供应商|承包商|项目[甲乙丙丁\dA-Z]|账号|卡号|账户|编号|合同号|[甲乙丙丁](?:\s*$|项目|单位)|\d{2,}|[A-Z]{2,}\d',re.I)
_RECEIVE=re.compile(r'应收|客户欠款|别人欠|对方欠|尚未收|赊销|收不回|客户还没付|客户还没给|客户尚未支付|收回货款|未收款|没有收到|尚未收到|还没收到|未收到')
_PAY=re.compile(r'应付|欠供应商|欠对方|待付|未付货款|尚需支付|需付给|还没付给|还未付给|供应商还没收到|需支付给|尚待支付|还没有付款|还没有支付')
def _polarity(s):
    a,b=bool(_RECEIVE.search(s)),bool(_PAY.search(s))
    return 1 if a and not b else -1 if b and not a else 0


def is_entity(key):
    value=str(key or "")
    return bool(_ENTITY.search(value) and not _GENERIC.fullmatch(value))

def _query_has_entity(q):
    if re.search(r'(?:中国|工商|建设|交通|农业|招商|澳门|香港|大新|汇丰|中银|甲|乙|丙|丁|测试)银行|(?:客户|供应商|商户|账户|项目)[甲乙丙丁A-Z\d]',q,re.I):
        return True
    generic=_GENERIC.sub("",q)
    generic=re.sub(r'(?:客户|供应商|银行)(?=还|尚|没|未|扣|收|给|的|有|怎样|如何|是否|什么|汇|转|要)', '',generic)
    return bool(_ENTITY.search(generic))


def can_fuzzy(question,key):
    q=str(question or "")
    k=str(key or "")
    if is_entity(k):
        return False
    if _polarity(k) and (_RECEIVE.search(q) and _PAY.search(q) or _polarity(q)*_polarity(k)==-1):
        return False
    if _polarity(k) and not _polarity(q) and re.search(r'欠款|往来款|挂账|货款|债务',q):
        return False
    return True


def root_dir():
    configured=os.environ.get('JOURNAL_AGENT_ONNX_DIR')
    if configured:
        p=Path(configured)
        return p if p.is_absolute() else None
    local=os.environ.get('LOCALAPPDATA')
    return Path(local)/'JournalBI'/'agent-encoder-v1' if local else None


def _verify(folder):
    model=folder/'weights'/'model_int8.onnx'
    token=folder/'weights'/'tokenizer.json'
    if not model.is_file() or not token.is_file():
        return None
    if model.stat().st_size>26000000 or token.stat().st_size>3000000:
        return None
    if hashlib.sha256(model.read_bytes()).hexdigest()!=MODEL_SHA:
        return None
    raw=token.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=TOKEN_SHA:
        return None
    if hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()!=TOKEN_BLOB:
        return None
    return model,token


class _Encoder:
    def __init__(self,folder):
        paths=_verify(folder)
        if not paths:
            raise ValueError('model integrity mismatch')
        dep=folder/'deps'
        if dep.is_dir() and str(dep) not in sys.path:
            sys.path.insert(0,str(dep))
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np=np
        self.tokenizer=Tokenizer.from_file(str(paths[1]))
        self.tokenizer.enable_truncation(max_length=160)
        self.tokenizer.enable_padding()
        options=ort.SessionOptions()
        options.intra_op_num_threads=2
        options.inter_op_num_threads=1
        options.log_severity_level=3
        self.session=ort.InferenceSession(str(paths[0]),sess_options=options,providers=['CPUExecutionProvider'])
        self.names={i.name for i in self.session.get_inputs()}
        if not self.names.issubset({'input_ids','attention_mask','token_type_ids'}) or 'input_ids' not in self.names:
            raise ValueError('unsupported inputs')

    def encode(self,texts):
        np=self.np
        batch=self.tokenizer.encode_batch([str(t)[:640] for t in texts])
        data={
            'input_ids': np.asarray([e.ids for e in batch],dtype=np.int64),
            'attention_mask':np.asarray([e.attention_mask for e in batch],dtype=np.int64),
            'token_type_ids':np.asarray([e.type_ids for e in batch],dtype=np.int64),
        }
        values=self.session.run(None,{k:v for k,v in data.items() if k in self.names})[0]
        if values.ndim!=3 or values.shape[0]!=len(texts):
            raise ValueError('unsupported model output')
        vec=values[:,0,:] # BGE CLS pooling
        norms=np.linalg.norm(vec,axis=1,keepdims=True)
        if not np.all(np.isfinite(norms)) or np.any(norms<=0):
            raise ValueError('invalid norms')
        return vec/norms


def scores(question, items):
    """Return per key raw cosine scores. No auto-recall permissions; caller sets selection."""
    global _ENGINE,_LAST
    folder=root_dir()
    if folder is None or not folder.is_dir() or not items:
        return {}
    if len(items)>_MAX:
        items=items[:_MAX]
    key_list=[str(x.get('key') or '')[:120].casefold() for x in items]
    value_list=[str(x.get('value') or '')[:300] for x in items]
    try:
        with LOCK:
            # Integrity checked each session; restart after replacing model.
            if _LAST!=folder:
                _ENGINE=None
                _LAST=folder
            if _ENGINE is None:
                _ENGINE=_Encoder(folder)
            nodes=key_list+[f'{k}：{v}' for k,v in zip(key_list,value_list)]
            vecs=_ENGINE.encode([question[:640],*nodes])
            sims=vecs[1:]@vecs[0]
            n=len(key_list)
            result={}
            for i,key in enumerate(key_list):
                a=float(sims[i]);b=float(sims[n+i])
                if math.isfinite(a) and math.isfinite(b):
                    result[key]=(a,b,a*0.65+b*0.35)
            return result
    except Exception:
        # Optional local runtime cannot disable ordinary memory or operations.
        return {}


def recall_scores(question, items):
    """Only common preferences with clear semantic evidence. No fuzzy named keys.

    Full key+value participates in scoring, but a shared value never by itself
    overrides a semantically different key. One distinct candidate is promoted
    only with a separation margin; otherwise existing lexical/concept recall wins.
    """
    q=question.casefold()
    if _query_has_entity(q):
        return {}
    candidates=[x for x in items if x.get('cat')=='common' and can_fuzzy(q,x.get('key'))]
    if not candidates:
        return {}
    raw=scores(q,candidates)
    ranked=sorted(((key,s) for key,s in raw.items() if key and key not in q),key=lambda x:x[1][2],reverse=True)
    if not ranked:
        return {}
    key,(ks,combined,total)=ranked[0]
    second=ranked[1][1][2] if len(ranked)>1 else 0.
    if ((ks>=.52 and combined>=.55 and total>=.59 and total-second>=.09)
            or (ks>=.44 and combined>=.73 and combined-ks>=.15 and total>=.55 and total-second>=.055)):
        return {key:total}
    return {}


if __name__=='__main__':
    print('Offline encoder ready' if scores('公干费用',[{'key':'差旅费','value':'按项目展示'}]) else 'Offline encoder unavailable; use deterministic recall.')
