"""Granted loans: reclassify actual cash movements, never fabricate bank receipts."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
import secrets
from urllib.parse import quote
from fastapi import Request, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from .db import get_db
from .models import CashTransaction, FinancialAccount, GrantedLoan, LoanRepayment, CashGroup
from .finance import router, templates, require_admin, safe_finance_return_url, now_local

ZERO=Decimal('0.00')
ROOT='/admin/financeiro/emprestimos'

def money(value):
    s=value.strip().replace('R$','').replace(' ','')
    if ',' in s: s=s.replace('.','').replace(',','.')
    if not re.fullmatch(r'\d{1,14}(?:\.\d{1,2})?',s): raise ValueError('Informe um valor válido, com até duas casas decimais.')
    return Decimal(s).quantize(Decimal('.01'))

def token(request):
    if not request.session.get('loans_csrf'): request.session['loans_csrf']=secrets.token_urlsafe(32)
    return request.session['loans_csrf']

def check(request, supplied):
    if not supplied or not secrets.compare_digest(supplied,request.session.get('loans_csrf','')):
        raise HTTPException(403,'Abra novamente a tela para confirmar a operação.')

def lock(db):
    db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()

def outstanding(loan):
    return Decimal(loan.transaction.amount)-sum((Decimal(r.principal) for r in loan.repayments),ZERO)

def eligible(tx, kind):
    return tx is not None and tx.transaction_type==kind and not tx.transfer_ref

def detail(request,db,user,loan,return_to=None,error=None,selected=None):
    accounts=db.scalars(select(FinancialAccount).order_by(FinancialAccount.name)).all()
    candidates=db.scalars(select(CashTransaction).join(FinancialAccount, FinancialAccount.id==CashTransaction.account_id).where(CashTransaction.transaction_type=='income',CashTransaction.transfer_ref.is_(None),CashTransaction.transaction_date>=loan.transaction.transaction_date, CashTransaction.transaction_date<=now_local().date(), ((FinancialAccount.account_type=='cash') | (CashTransaction.source=='bank_import'))).order_by(CashTransaction.transaction_date.desc(),CashTransaction.id.desc())).all()
    # All eligible receipts remain selectable, no automatic matching by amount.
    return templates.TemplateResponse(request,'loan_detail.html',dict(user=user,loan=loan,remaining=outstanding(loan),accounts=accounts,account_map={a.id:a.name for a in accounts},candidates=candidates,selected=selected,token=token(request),today=now_local().date(),return_to=safe_finance_return_url(return_to),return_encoded=quote(safe_finance_return_url(return_to),safe=''),error=error,message=request.query_params.get('msg')),status_code=400 if error else 200)

@router.get(ROOT,response_class=HTMLResponse)
def loans_page(request:Request,tx_id:int|None=None,return_to:str='',db:Session=Depends(get_db)):
    user=require_admin(request,db)
    loans=db.scalars(select(GrantedLoan).order_by(GrantedLoan.id.desc())).all()
    tx=db.get(CashTransaction,tx_id) if tx_id else None
    if tx_id and not eligible(tx,'income'): raise HTTPException(400,'Entrada não disponível para devolução.')
    return templates.TemplateResponse(request,'loans.html',dict(user=user,loans=loans,remaining={l.id:outstanding(l) for l in loans},account_map={a.id:a.name for a in db.scalars(select(FinancialAccount)).all()},tx=tx,return_to=safe_finance_return_url(return_to),return_encoded=quote(safe_finance_return_url(return_to),safe=''),message=request.query_params.get('msg')))

@router.get(ROOT+'/novo/{tx_id}',response_class=HTMLResponse)
def loan_new(tx_id:int,request:Request,return_to:str='',db:Session=Depends(get_db)):
    user=require_admin(request,db); tx=db.get(CashTransaction,tx_id)
    if not eligible(tx,'expense'): raise HTTPException(400,'Selecione uma saída que não esteja vinculada a transferência ou empréstimo.')
    return templates.TemplateResponse(request,'loan_new.html',dict(user=user,tx=tx,account=db.get(FinancialAccount,tx.account_id),token=token(request),return_to=safe_finance_return_url(return_to)))

@router.post(ROOT+'/novo/{tx_id}')
def loan_create(tx_id:int,request:Request,borrower:str=Form(...),notes:str=Form(''),csrf:str=Form(...),return_to:str=Form(''),db:Session=Depends(get_db)):
    user=require_admin(request,db);check(request,csrf);lock(db)
    tx=db.get(CashTransaction,tx_id,with_for_update=True)
    if not eligible(tx,'expense') or tx.transaction_date>now_local().date() or tx.amount<=ZERO: raise HTTPException(400,'Saída já vinculada ou inválida.')
    borrower=borrower.strip()
    if not borrower or len(borrower)>180 or len(notes)>4000: raise HTTPException(400,'Informe o nome de quem recebeu o empréstimo e observação válida.')
    loan=GrantedLoan(transaction_id=tx.id,borrower=borrower,notes=notes.strip() or None,original_group_id=tx.group_id,original_reconciled=tx.reconciled,created_by_user_id=user.id)
    tx.transaction_type='loan_out';tx.group_id=None;tx.reconciled=True
    db.add(loan);db.flush();lid=loan.id;db.commit()
    return RedirectResponse(f'{ROOT}/{lid}?return_to='+quote(safe_finance_return_url(return_to),safe=''),303)

@router.get(ROOT+'/{loan_id}',response_class=HTMLResponse)
def loan_page(loan_id:int,request:Request,return_to:str='',tx_id:int|None=None,db:Session=Depends(get_db)):
    user=require_admin(request,db);loan=db.get(GrantedLoan,loan_id)
    if not loan: raise HTTPException(404)
    return detail(request,db,user,loan,return_to,selected=tx_id)

@router.post(ROOT+'/{loan_id}/receber')
def loan_receive(loan_id:int,request:Request,csrf:str=Form(...),mode:str=Form(...),principal:str=Form(...),tx_id:str=Form(''),account_id:str=Form(''),received_date:str=Form(''),amount:str=Form(''),return_to:str=Form(''),db:Session=Depends(get_db)):
    user=require_admin(request,db);check(request,csrf);lock(db);loan=db.get(GrantedLoan,loan_id,with_for_update=True)
    if not loan: raise HTTPException(404)
    try:
        p=money(principal);remaining=outstanding(loan)
        if p>remaining: raise ValueError('O principal recebido não pode ultrapassar o saldo a receber.')
        if mode=='link':
            tx=db.get(CashTransaction,int(tx_id),with_for_update=True)
            if not eligible(tx,'income'): raise ValueError('Selecione uma entrada ainda não vinculada.')
            acc=db.get(FinancialAccount,tx.account_id)
            if acc.account_type=='bank' and tx.source!='bank_import': raise ValueError('Para banco, vincule uma entrada importada do extrato.')
            value=Decimal(tx.amount)
        elif mode=='cash':
            acc=db.get(FinancialAccount,int(account_id)); d=date.fromisoformat(received_date);value=money(amount)
            if not acc or not acc.active or acc.account_type!='cash': raise ValueError('Criação permitida apenas no caixa físico.')
            if d<loan.transaction.transaction_date or d>now_local().date(): raise ValueError('Data de devolução inválida.')
            # Prefer explicit linking to an already recorded cash receipt.
            if db.scalar(select(CashTransaction.id).where(CashTransaction.account_id==acc.id,CashTransaction.transaction_date==d,CashTransaction.transaction_type.in_(['income','loan_in','transfer_in']),CashTransaction.amount==value).limit(1)):
                raise ValueError('Existe uma entrada de mesmo valor e data no caixa. Confira e vincule o lançamento existente.')
            tx=CashTransaction(transaction_date=d,description=f'Devolução de empréstimo #{loan.id} - {loan.borrower}'[:255],amount=value,account_id=acc.id,transaction_type='income',source='manual',reconciled=False,created_by_user_id=user.id)
            db.add(tx);db.flush()
        else: raise ValueError('Escolha como registrar a devolução.')
        if tx.transaction_date<loan.transaction.transaction_date or tx.transaction_date>now_local().date(): raise ValueError('Data de devolução inválida.')
        if value<=ZERO or p>value: raise ValueError('O principal não pode ser superior ao valor recebido.')
        repayment=LoanRepayment(loan_id=loan.id,transaction_id=tx.id,principal=p,original_group_id=tx.group_id,original_reconciled=tx.reconciled,created_by_user_id=user.id)
        tx.transaction_type='loan_in';tx.reconciled=True;tx.group_id=None
        if value>p:
            group=db.scalar(select(CashGroup).where(CashGroup.name=='Juros de empréstimos concedidos',CashGroup.nature=='income'))
            if not group:
                group=CashGroup(name='Juros de empréstimos concedidos',nature='income',active=True);db.add(group);db.flush()
            tx.group_id=group.id
        db.add(repayment);db.commit()
    except (ValueError,InvalidOperation) as e:
        db.rollback();return detail(request,db,user,loan,return_to,error=str(e))
    return RedirectResponse(f'{ROOT}/{loan_id}?msg='+quote('Devolução registrada sem duplicar movimentos.')+'&return_to='+quote(safe_finance_return_url(return_to),safe=''),303)

@router.post(ROOT+'/{loan_id}/desvincular/{repayment_id}')
def loan_unlink(loan_id:int,repayment_id:int,request:Request,csrf:str=Form(...),return_to:str=Form(''),db:Session=Depends(get_db)):
    require_admin(request,db);check(request,csrf);lock(db)
    r=db.get(LoanRepayment,repayment_id,with_for_update=True)
    if not r or r.loan_id!=loan_id: raise HTTPException(404)
    t=r.transaction;t.transaction_type='income';t.group_id=r.original_group_id;t.reconciled=r.original_reconciled
    db.delete(r);db.commit()
    return RedirectResponse(f'{ROOT}/{loan_id}?msg='+quote('Vínculo removido. A entrada foi preservada.')+'&return_to='+quote(safe_finance_return_url(return_to),safe=''),303)

@router.post(ROOT+'/{loan_id}/cancelar')
def loan_cancel(loan_id:int,request:Request,csrf:str=Form(...),return_to:str=Form(''),db:Session=Depends(get_db)):
    require_admin(request,db);check(request,csrf);lock(db);loan=db.get(GrantedLoan,loan_id,with_for_update=True)
    if not loan or loan.repayments: raise HTTPException(400,'Desvincule as devoluções antes de cancelar o empréstimo.')
    t=loan.transaction;t.transaction_type='expense';t.group_id=loan.original_group_id;t.reconciled=loan.original_reconciled
    db.delete(loan);db.commit()
    return RedirectResponse(safe_finance_return_url(return_to,'Empréstimo cancelado; saída original preservada.'),303)
