import hashlib
import json
import unittest
from datetime import date
from decimal import Decimal
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.db import Base
from app.models import FinancialAccount, CashTransaction
from app.bank_ofx import read_ofx
from app.finance import plan_ofx_import, statement_identity


def statement(bank='260', movements=(('A','001'),)):
    txs=''.join(f'<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261201<TRNAMT>10.00<FITID>{f}' + (f'<CHECKNUM>{c}' if c is not None else '<REFNUM>REF') + '<MEMO>PIX</STMTTRN>' for f,c in movements)
    return read_ofx(f'<OFX><STMTRS><CURDEF>BRL<BANKACCTFROM><BANKID>{bank}<ACCTID>123</BANKACCTFROM><BANKTRANLIST><DTSTART>20261201<DTEND>20261201{txs}</BANKTRANLIST><LEDGERBAL><BALAMT>{10*len(movements)}.00<DTASOF>20261201</LEDGERBAL></STMTRS></OFX>'.encode())

class ChecknumTest(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://'); Base.metadata.create_all(self.engine)
        self.db=Session(self.engine); self.account=FinancialAccount(name='Banco'); self.db.add(self.account); self.db.flush()
    def tearDown(self):
        self.db.close(); self.engine.dispose()
    def plan(self,info): return plan_ofx_import(self.db,self.account,info['rows'],info)
    def save(self,info,legacy=False):
        r,k,_=self.plan(info)[0]
        if legacy: k=hashlib.sha256(f'OFX|{self.account.id}|{r["fitid"]}'.encode()).hexdigest()
        meta=dict(format='ofx',profile=info['profile'],fitid=r['fitid'],row=r['raw'],identity=statement_identity(r))
        if not legacy: meta['checknum']=r['checknum']
        t=CashTransaction(account_id=self.account.id,transaction_date=r['date'],description=r['description'],transaction_type='income',amount=r['signed_amount'],source='bank_import',import_key=k,raw_data=json.dumps(meta),document_number='editado')
        self.db.add(t); self.db.flush(); return k
    def test_changed_fitid_legacy_all_banks(self):
        for bank in ('260','341','336'):
            with self.subTest(bank=bank):
                self.db.query(CashTransaction).delete(); self.db.flush()
                k=self.save(statement(bank),True)
                self.assertEqual(self.plan(statement(bank,(('B','001'),)))[0][1:],(k,True))
    def test_new_key_and_reimport(self):
        k=self.save(statement()); self.assertEqual(k,hashlib.sha256(f'OFX|CHECKNUM|{self.account.id}|001'.encode()).hexdigest())
        self.assertEqual(self.plan(statement(movements=(('B','001'),)))[0][1:],(k,True))
    def test_same_fitid_distinct_checknum(self):
        p=self.plan(statement(movements=(('A','001'),('A','01')))); self.assertEqual(len({k for _,k,_ in p}),2); self.assertFalse(any(d for _,_,d in p))
    def test_missing_or_repeated(self):
        for moves in ((('A',None),),(('A','001'),('B','001'))):
            with self.assertRaisesRegex(ValueError,'CHECKNUM'): statement(movements=moves)
    def test_conflict(self):
        self.save(statement()); info=statement(movements=(('B','001'),)); info['rows'][0]['signed_amount']=Decimal('11')
        with self.assertRaisesRegex(ValueError,'CHECKNUM'): self.plan(info)
    def test_changed_description(self):
        k=self.save(statement(),True)
        info=statement(movements=(('B','001'),))
        info['rows'][0]['description']='Descrição bancária alterada'
        self.assertEqual(self.plan(info)[0][1:],(k,True))
    def test_real_statement(self):
        import os
        path=os.environ.get('OFX_TEST_FILE')
        if not path: self.skipTest('OFX privado não incluído no pacote')
        with open(path,'rb') as f: info=read_ofx(f.read())
        self.assertEqual(len(info['rows']),49)
        self.assertEqual(info['opening']+sum(r['signed_amount'] for r in info['rows']),info['closing'])
        for r,k,_ in self.plan(info):
            if r['date']!=info['start']: continue
            meta=dict(format='ofx',row=r['raw'],identity=dict(description='Texto anterior'))
            self.db.add(CashTransaction(account_id=self.account.id,transaction_date=r['date'],description='Texto anterior',transaction_type='income' if r['signed_amount']>0 else 'expense',amount=abs(r['signed_amount']),source='bank_import',import_key=k,raw_data=json.dumps(meta)))
        self.db.flush()
        plan=self.plan(info)
        self.assertEqual(sum(d for _,_,d in plan),14)
        self.assertEqual(sum(not d for _,_,d in plan),35)
    def test_itau_renumbered_real_collision(self):
        import os
        path=os.environ.get('OFX_TEST_FILE')
        if not path: self.skipTest('OFX privado não incluído no pacote')
        with open(path,'rb') as f: info=read_ofx(f.read())
        target=next(r for r in info['rows'] if r['checknum']=='20261201014')
        previous=list(target['raw']); previous[2]=previous[7]='20261201001'
        k=hashlib.sha256(f'OFX|CHECKNUM|{self.account.id}|20261201001'.encode()).hexdigest()
        t=CashTransaction(account_id=self.account.id,transaction_date=target['date'],description='Descrição editada',transaction_type='income',amount=Decimal('1363.61'),source='bank_import',import_key=k,raw_data=json.dumps(dict(format='ofx',row=previous,checknum='20261201001')))
        self.db.add(t); self.db.flush()
        plan=self.plan(info); by_doc={r['checknum']:(key,dup) for r,key,dup in plan}
        self.assertEqual(by_doc['20261201014'],(k,True))
        self.assertFalse(by_doc['20261201001'][1]); self.assertNotEqual(by_doc['20261201001'][0],k)
        self.assertEqual(sum(d for _,_,d in plan),1)
        for r,key,dup in plan:
            if not dup:
                self.db.add(CashTransaction(account_id=self.account.id,transaction_date=r['date'],description=r['description'],transaction_type='income' if r['signed_amount']>0 else 'expense',amount=abs(r['signed_amount']),source='bank_import',import_key=key,raw_data=json.dumps(dict(format='ofx',row=r['raw'],checknum=r['checknum']))))
        self.db.flush()
        self.assertTrue(all(d for _,_,d in self.plan(info)))
    def test_itau_unresolved_amount(self):
        self.save(statement('341'))
        info=statement('341'); info['rows'][0]['signed_amount']=Decimal('11')
        with self.assertRaisesRegex(ValueError,'sobreposto'): self.plan(info)
    def test_itau_ambiguous_renumbering(self):
        self.save(statement('341'))
        info=statement('341',(('B','002'),('C','003')))
        with self.assertRaisesRegex(ValueError,'sobreposto'): self.plan(info)
    def test_overlap_missing(self):
        self.save(statement());
        with self.assertRaisesRegex(ValueError,'sobreposto'): self.plan(statement(movements=(('B','002'),)))
    def test_other_account(self):
        self.save(statement()); self.account=FinancialAccount(name='Outro banco'); self.db.add(self.account); self.db.flush()
        self.assertFalse(self.plan(statement())[0][2])

if __name__=='__main__': unittest.main()
