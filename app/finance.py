import hashlib
import io
import json
import os
import re
import unicodedata
import uuid
import secrets
import hmac
from collections import defaultdict, Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Depends, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func, delete, text, and_, or_, not_
from sqlalchemy.orm import Session, aliased
from openpyxl import load_workbook

from .db import get_db, SessionLocal
from .bank_pdf import read_pdf, PDF_IMPORT_VERSION
from .bank_ofx import read_ofx, confirm_manual_balances
from .security import verify_password
from .closing import finance_lines, finance_pending
from .models import (
    User,
    CashGroup,
    FinancialAccount,
    BankStatementImport,
    CashTransaction,
    CashClassificationRule,
    BankImportReset,
    GrantedLoan, LoanRepayment,
)

try:
    import xlrd
except Exception:  # pragma: no cover - no Railway será instalado pelo requirements
    xlrd = None

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=BASE_DIR / "templates")
router = APIRouter()
APP_TIMEZONE = os.getenv("APP_TIMEZONE", "America/Sao_Paulo")


def now_local() -> datetime:
    return datetime.now(ZoneInfo(APP_TIMEZONE)).replace(tzinfo=None)


def current_user(request: Request, db: Session) -> Optional[User]:
    uid = request.session.get("user_id")
    return db.get(User, uid) if uid else None


def require_admin(request: Request, db: Session) -> User:
    user = current_user(request, db)
    if not user or not user.active or user.role != "admin":
        raise HTTPException(status_code=403, detail="Acesso negado")
    return user


def parse_money(value, default="0") -> Decimal:
    if value is None or value == "":
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    raw = str(value).strip().replace("R$", "").replace(" ", "")
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()")
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    raw = re.sub(r"[^0-9.\-]", "", raw)
    if not raw or raw in {"-", ".", "-."}:
        return Decimal(default)
    out = Decimal(raw)
    return -out if negative else out


def norm_text(value) -> str:
    s = str(value or "").strip().lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)


def parse_date_value(value) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and 20000 < float(value) < 80000:
        return (datetime(1899, 12, 30) + timedelta(days=float(value))).date()
    s = str(value).strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None


def tx_sign(transaction_type: str) -> Decimal:
    return Decimal("1") if transaction_type in {"income", "transfer_in", "loan_in"} else Decimal("-1")


def account_balance(db: Session, account: FinancialAccount, until: Optional[date] = None) -> Decimal:
    q = select(CashTransaction.transaction_type, CashTransaction.amount).where(CashTransaction.account_id == account.id)
    if until:
        q = q.where(CashTransaction.transaction_date <= until)
    total = Decimal(account.opening_balance or 0)
    for tx_type, amount in db.execute(q).all():
        total += tx_sign(tx_type) * Decimal(amount or 0)
    return total


def total_balance_before(db: Session, before_date: date, account_id: Optional[int] = None) -> Decimal:
    total = Decimal("0")
    q = select(FinancialAccount).where(FinancialAccount.active.is_(True))
    if account_id:
        q = q.where(FinancialAccount.id == account_id)
    accounts = db.scalars(q).all()
    for acc in accounts:
        total += account_balance(db, acc, before_date - timedelta(days=1))
    return total


def parse_optional_int_query(value: Optional[str], field_name: str = "filtro") -> Optional[int]:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise HTTPException(400, f"{field_name.capitalize()} inválido.")


def safe_finance_return_url(return_to: Optional[str], message: Optional[str] = None) -> str:
    target = return_to or "/admin/financeiro"
    parts = urlsplit(target)
    # Só permite retorno para a tela principal do financeiro neste próprio sistema.
    if parts.scheme or parts.netloc or parts.path != "/admin/financeiro":
        parts = urlsplit("/admin/financeiro")
    params = list(parse_qsl(parts.query, keep_blank_values=False))
    if message:
        params = [(k, v) for k, v in params if k != "msg"]
        params.append(("msg", message))
    query = urlencode(params)
    return parts.path + (("?" + query) if query else "")


def seed_finance_defaults():
    defaults = [
        ("Receitas", "income", None),
        ("Dinheiro", "income", "Receitas"),
        ("Cartões recebimento", "income", "Receitas"),
        ("Pix / recebimentos diversos", "income", "Receitas"),
        ("Pagamento de mercadorias", "expense", None),
        ("Fornecedores / mercadorias", "expense", "Pagamento de mercadorias"),
        ("Despesas de pessoal", "expense", None),
        ("Folha de pagamento", "expense", "Despesas de pessoal"),
        ("Colaboradores extras", "expense", "Despesas de pessoal"),
        ("Pró-labore", "expense", "Despesas de pessoal"),
        ("Diárias", "expense", "Despesas de pessoal"),
        ("FGTS", "expense", "Despesas de pessoal"),
        ("GPS / INSS", "expense", "Despesas de pessoal"),
        ("Férias", "expense", "Despesas de pessoal"),
        ("Rescisões", "expense", "Despesas de pessoal"),
        ("Benefícios", "expense", "Despesas de pessoal"),
        ("Despesas operacionais", "expense", None),
        ("Aluguel", "expense", "Despesas operacionais"),
        ("Energia", "expense", "Despesas operacionais"),
        ("Água", "expense", "Despesas operacionais"),
        ("Gás", "expense", "Despesas operacionais"),
        ("Insumos", "expense", "Despesas operacionais"),
        ("Embalagens", "expense", "Despesas operacionais"),
        ("Manutenção", "expense", "Despesas operacionais"),
        ("Logística", "expense", "Despesas operacionais"),
        ("Combustível", "expense", "Despesas operacionais"),
        ("Veículos", "expense", "Despesas operacionais"),
        ("Telefone", "expense", "Despesas operacionais"),
        ("Internet", "expense", "Despesas operacionais"),
        ("Limpeza", "expense", "Despesas operacionais"),
        ("Material de limpeza", "expense", "Despesas operacionais"),
        ("Segurança", "expense", "Despesas operacionais"),
        ("Serviços", "expense", "Despesas operacionais"),
        ("Despesas de marketing", "expense", None),
        ("Publicidade", "expense", "Despesas de marketing"),
        ("Cartaz / Panfleto", "expense", "Despesas de marketing"),
        ("Redes sociais", "expense", "Despesas de marketing"),
        ("Despesas administrativas", "expense", None),
        ("Software", "expense", "Despesas administrativas"),
        ("Sistemas", "expense", "Despesas administrativas"),
        ("Contabilidade", "expense", "Despesas administrativas"),
        ("Jurídico", "expense", "Despesas administrativas"),
        ("Associações", "expense", "Despesas administrativas"),
        ("Material de escritório", "expense", "Despesas administrativas"),
        ("TI", "expense", "Despesas administrativas"),
        ("Impostos / tributos", "expense", None),
        ("ICMS", "expense", "Impostos / tributos"),
        ("PIS", "expense", "Impostos / tributos"),
        ("COFINS", "expense", "Impostos / tributos"),
        ("IRPJ", "expense", "Impostos / tributos"),
        ("CSLL", "expense", "Impostos / tributos"),
        ("ISS", "expense", "Impostos / tributos"),
        ("DAS", "expense", "Impostos / tributos"),
        ("Investimentos", "expense", None),
        ("Consórcio", "expense", "Investimentos"),
        ("Máquinas / equipamentos", "expense", "Investimentos"),
        ("Energia solar", "expense", "Investimentos"),
        ("Aplicações financeiras", "expense", "Investimentos"),
        ("Empréstimos", "expense", "Investimentos"),
        ("Sócios", "expense", None),
        ("Retiradas / adiantamentos", "expense", "Sócios"),
        ("Despesas financeiras", "expense", None),
        ("Taxas de cartões", "expense", "Despesas financeiras"),
        ("Tarifas bancárias", "expense", "Despesas financeiras"),
        ("Juros bancários", "expense", "Despesas financeiras"),
        ("Perdas", "expense", None),
        ("Quebras / perdas", "expense", "Perdas"),
        ("Transferências entre contas", "transfer", None),
        ("A classificar - Receitas", "income", None),
        ("A classificar - Despesas", "expense", None),
    ]
    deprecated_combined = {
        "Colaboradores extras / pró-labore / diárias",
        "Férias / rescisões / benefícios",
        "Energia / água / gás",
        "Insumos / embalagens",
        "Logística / combustível / veículos",
        "Telefone / Internet",
        "Limpeza / segurança / serviços",
        "Publicidade / cartaz / panfleto / redes sociais",
        "Software / sistemas",
        "Contabilidade / jurídico / associações",
        "Material de escritório / TI",
        "PIS / COFINS / IRPJ / CSLL / ISS / DAS",
        "Consórcio / máquinas / energia solar",
        "Tarifas bancárias / juros",
    }
    with SessionLocal() as db:
        existing = {g.name: g for g in db.scalars(select(CashGroup)).all()}
        for name, nature, parent_name in defaults:
            if name in existing:
                continue
            parent = existing.get(parent_name) if parent_name else None
            g = CashGroup(name=name, nature=nature, parent_id=parent.id if parent else None, active=True)
            db.add(g)
            db.flush()
            existing[name] = g
        # Grupos combinados antigos continuam preservados para o histórico,
        # mas saem das novas seleções para evitar lançamentos pouco detalhados.
        for name in deprecated_combined:
            if name in existing:
                existing[name].active = False
        if not db.scalar(select(FinancialAccount.id).limit(1)):
            db.add(FinancialAccount(name="Caixa físico", account_type="cash", opening_balance=Decimal("0"), active=True))
        db.commit()


def finance_context(db: Session):
    accounts = db.scalars(select(FinancialAccount).order_by(FinancialAccount.account_type, FinancialAccount.name)).all()
    groups = db.scalars(select(CashGroup).order_by(CashGroup.nature, CashGroup.name)).all()
    balances = {a.id: account_balance(db, a) for a in accounts}
    bank_total = sum((balances[a.id] for a in accounts if a.account_type == "bank" and a.active), Decimal("0"))
    cash_total = sum((balances[a.id] for a in accounts if a.account_type == "cash" and a.active), Decimal("0"))
    return accounts, groups, balances, bank_total, cash_total


def group_hierarchy(groups):
    group_map = {g.id: g for g in groups}
    parents = [g for g in groups if not g.parent_id]
    children_by_parent = defaultdict(list)
    for g in groups:
        if g.parent_id:
            children_by_parent[g.parent_id].append(g)
    for values in children_by_parent.values():
        values.sort(key=lambda x: x.name.lower())
    return group_map, parents, children_by_parent


def group_parts(group_id: Optional[int], group_map):
    if not group_id or group_id not in group_map:
        return None, None
    g = group_map[group_id]
    if g.parent_id and g.parent_id in group_map:
        return group_map[g.parent_id], g
    return g, None


def resolve_group_selection(db: Session, parent_id: Optional[int], subgroup_id: Optional[int], expected_nature: str) -> Optional[CashGroup]:
    """Compatibilidade com versões antigas: prioriza sempre o subgrupo."""
    if subgroup_id:
        return resolve_subgroup_selection(db, subgroup_id, expected_nature)
    if not parent_id:
        return None
    parent = db.get(CashGroup, parent_id)
    if not parent or not parent.active or parent.parent_id:
        raise ValueError("Grupo principal inválido ou inativo.")
    if parent.nature != expected_nature:
        raise ValueError("O grupo não corresponde ao tipo do lançamento.")
    has_children = db.scalar(select(CashGroup.id).where(CashGroup.parent_id == parent.id, CashGroup.active.is_(True)).limit(1))
    if has_children and not parent.name.startswith("A classificar"):
        raise ValueError("Selecione uma categoria/subgrupo. O grupo será definido automaticamente.")
    return parent


def resolve_subgroup_selection(db: Session, subgroup_id: Optional[int], expected_nature: str) -> Optional[CashGroup]:
    if not subgroup_id:
        raise ValueError("Selecione uma categoria/subgrupo.")
    subgroup = db.get(CashGroup, subgroup_id)
    if not subgroup or not subgroup.active or not subgroup.parent_id:
        raise ValueError("Categoria/subgrupo inválido ou inativo.")
    parent = db.get(CashGroup, subgroup.parent_id)
    if not parent or not parent.active:
        raise ValueError("O grupo desta categoria está inativo.")
    if subgroup.nature != expected_nature or parent.nature != expected_nature:
        raise ValueError("A categoria não corresponde ao tipo do lançamento.")
    return subgroup


def parse_category_filter(value: Optional[str]):
    """Retorna (grupo_id, subgrupo_id) a partir de g:123 ou s:456."""
    if not value:
        return None, None
    try:
        prefix, raw_id = value.split(":", 1)
        ident = int(raw_id)
    except (ValueError, AttributeError):
        return None, None
    if prefix == "g":
        return ident, None
    if prefix == "s":
        return None, ident
    return None, None

def remember_classification_rule(db: Session, tx: CashTransaction, group: CashGroup):
    if tx.source != "bank_import" or tx.transaction_type not in {"income", "expense"}:
        return
    if group.name.startswith("A classificar"):
        return
    key = norm_text(tx.description)[:255]
    if not key:
        return
    rule = db.scalar(select(CashClassificationRule).where(
        CashClassificationRule.account_id == tx.account_id,
        CashClassificationRule.description_key == key,
        CashClassificationRule.transaction_type == tx.transaction_type,
    ))
    if rule:
        rule.group_id = group.id
        rule.active = True
        rule.updated_at = now_local()
    else:
        db.add(CashClassificationRule(
            account_id=tx.account_id, description_key=key, transaction_type=tx.transaction_type,
            group_id=group.id, active=True, hits=0, created_at=now_local(), updated_at=now_local()
        ))


STATUS_LABELS = {"": "Todos", "conciliado": "Conciliados", "pendente": "Pendentes (inclui aguardando contrapartida)", "aguardando": "Aguardando contrapartida"}

def filtered_transactions(
    db: Session, start: date, end: date, account_id: Optional[int],
    group_id: Optional[int], subgroup_id: Optional[int], tx_type: Optional[str], status: Optional[str] = None
):
    q = select(CashTransaction).where(CashTransaction.transaction_date >= start, CashTransaction.transaction_date <= end)
    if account_id:
        q = q.where(CashTransaction.account_id == account_id)
    if subgroup_id:
        q = q.where(CashTransaction.group_id == subgroup_id)
    elif group_id:
        child_ids = list(db.scalars(select(CashGroup.id).where(CashGroup.parent_id == group_id)).all())
        q = q.where(CashTransaction.group_id.in_([group_id] + child_ids))
    if tx_type:
        if tx_type == "transfer":
            q = q.where(CashTransaction.transaction_type.in_(["transfer_in", "transfer_out"]))
        elif tx_type == "loan":
            q = q.where(CashTransaction.transaction_type.in_(["loan_in", "loan_out"]))
        else:
            q = q.where(CashTransaction.transaction_type == tx_type)
    if status:
        if status not in STATUS_LABELS:
            raise HTTPException(400, "Status inválido.")
        peer = aliased(CashTransaction)
        # Mesmo critério da coluna Status, independentemente da conta/período filtrados.
        awaiting = and_(CashTransaction.transfer_ref.is_not(None),
            CashTransaction.transfer_other_account_id.is_not(None),
            ~select(peer.id).where(peer.transfer_ref == CashTransaction.transfer_ref,
                                   peer.id != CashTransaction.id).exists())
        if status == "aguardando":
            q = q.where(awaiting)
        elif status == "pendente":
            q = q.where(or_(CashTransaction.reconciled.is_(False), awaiting))
        else:
            q = q.where(CashTransaction.reconciled.is_(True), not_(awaiting))
    return db.scalars(q.order_by(CashTransaction.transaction_date.desc(), CashTransaction.id.desc())).all()


def summarize_transactions(transactions):
    entries = Decimal("0")
    expenses = Decimal("0")
    transfers_in = Decimal("0")
    transfers_out = Decimal("0")
    daily = defaultdict(lambda: {"income": Decimal("0"), "expense": Decimal("0"), "transfer": Decimal("0")})
    group_totals = defaultdict(lambda: {"income": Decimal("0"), "expense": Decimal("0")})
    for tx in transactions:
        amount = Decimal(tx.amount or 0)
        if tx.transaction_type == "income":
            entries += amount
            daily[tx.transaction_date]["income"] += amount
            if tx.group_id:
                group_totals[tx.group_id]["income"] += amount
        elif tx.transaction_type == "expense":
            expenses += amount
            daily[tx.transaction_date]["expense"] += amount
            if tx.group_id:
                group_totals[tx.group_id]["expense"] += amount
        elif tx.transaction_type == "transfer_in":
            transfers_in += amount
            daily[tx.transaction_date]["transfer"] += amount
        elif tx.transaction_type == "transfer_out":
            transfers_out += amount
            daily[tx.transaction_date]["transfer"] -= amount
        elif tx.transaction_type == "loan_out":
            transfers_out += amount
            daily[tx.transaction_date]["transfer"] -= amount
        elif tx.transaction_type == "loan_in":
            if tx.loan_repayment is None:
                raise ValueError("Devolução sem vínculo de empréstimo; confira o histórico.")
            principal = Decimal(tx.loan_repayment.principal)
            interest = amount - principal
            transfers_in += principal
            daily[tx.transaction_date]["transfer"] += principal
            entries += interest
            daily[tx.transaction_date]["income"] += interest
            if interest and tx.group_id:
                group_totals[tx.group_id]["income"] += interest
    return entries, expenses, transfers_in, transfers_out, daily, group_totals


def period_summary(db, txs, start, end, account_id, filtered):
    entries, expenses, transfer_in, transfer_out, daily, group_totals = summarize_transactions(txs)
    opening = total_balance_before(db, start, account_id)
    # A seleção por categoria/tipo/status muda os totais da consulta, não o saldo da conta.
    all_daily = summarize_transactions(filtered_transactions(db, start, end, account_id, None, None, None))[4] if filtered else daily
    running = opening
    daily_rows = []
    for d in sorted(all_daily):
        actual = all_daily[d]
        running += actual["income"] - actual["expense"] + actual["transfer"]
        if d in daily:
            values = daily[d]
            net = values["income"] - values["expense"]
            daily_rows.append({"date": d, **values, "net": net, "movement": net + values["transfer"], "running": running})
    return entries, expenses, transfer_in, transfer_out, group_totals, opening, daily_rows, running


def build_group_rows(group_totals, group_map):
    rows = []
    for gid, values in group_totals.items():
        if gid not in group_map:
            continue
        parent, subgroup = group_parts(gid, group_map)
        rows.append({
            "group": parent,
            "subgroup": subgroup,
            **values,
            "net": values["income"] - values["expense"],
        })
    rows.sort(key=lambda x: (x["group"].name if x["group"] else "", x["subgroup"].name if x["subgroup"] else ""))
    return rows


@router.get("/admin/financeiro", response_class=HTMLResponse)
def cashflow_page(
    request: Request,
    inicio: Optional[str] = None,
    fim: Optional[str] = None,
    conta: Optional[str] = None,
    categoria: Optional[str] = None,
    grupo: Optional[int] = None,
    subgrupo: Optional[int] = None,
    tipo: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    user = require_admin(request, db)
    today = now_local().date()
    start = parse_date_value(inicio) if inicio else today.replace(day=1)
    end = parse_date_value(fim) if fim else today
    if not start or not end or start > end:
        raise HTTPException(400, "Período inválido")
    account_id = parse_optional_int_query(conta, "conta")
    category_group, category_subgroup = parse_category_filter(categoria)
    if categoria:
        grupo, subgrupo = category_group, category_subgroup
    txs = filtered_transactions(db, start, end, account_id, grupo, subgrupo, tipo, status)
    accounts, groups, balances, bank_total, cash_total = finance_context(db)
    group_map, parent_groups, children_by_parent = group_hierarchy(groups)
    account_map = {a.id: a for a in accounts}
    has_detail_filter = bool(grupo or subgrupo or tipo or status)
    entries, expenses, transfer_in, transfer_out, group_totals, opening, daily_rows, period_end_balance = period_summary(db, txs, start, end, account_id, has_detail_filter)
    period_movement = entries + transfer_in - expenses - transfer_out
    group_rows = build_group_rows(group_totals, group_map)
    loan_in = sum((Decimal(t.loan_repayment.principal) for t in txs if t.transaction_type == "loan_in"), Decimal("0"))
    loan_out = sum((Decimal(t.amount) for t in txs if t.transaction_type == "loan_out"), Decimal("0"))
    loan_interest = sum((Decimal(t.amount)-Decimal(t.loan_repayment.principal) for t in txs if t.transaction_type == "loan_in"), Decimal("0"))
    loan_by_tx = {l.transaction_id:l.id for l in db.scalars(select(GrantedLoan)).all()}
    loan_by_tx.update({r.transaction_id:r.loan_id for r in db.scalars(select(LoanRepayment)).all()})
    return_params = [("inicio", start.isoformat()), ("fim", end.isoformat())]
    if account_id:
        return_params.append(("conta", str(account_id)))
    selected_category_value = categoria or (f"s:{subgrupo}" if subgrupo else (f"g:{grupo}" if grupo else ""))
    if selected_category_value:
        return_params.append(("categoria", selected_category_value))
    if tipo:
        return_params.append(("tipo", tipo))
    if status:
        return_params.append(("status", status))
    return_to = "/admin/financeiro?" + urlencode(return_params)
    print_url = "/admin/financeiro/imprimir?" + urlencode(return_params)
    other_params = [(k,v) for k,v in return_params if k not in ("inicio", "fim")]
    def period_url(first,last):
        return "/admin/financeiro?" + urlencode([("inicio",first.isoformat()),("fim",last.isoformat())] + other_params)
    refs=Counter(db.scalars(select(CashTransaction.transfer_ref).where(CashTransaction.transfer_ref.is_not(None))).all())
    open_transfer_ids={t.id for t in txs if not t.transfer_ref or refs[t.transfer_ref]==1}
    pending_resets=db.scalars(select(BankImportReset).where(BankImportReset.awaiting_opening.is_(True))).all()
    return templates.TemplateResponse(request, "cashflow.html", {
        "open_transfer_ids":open_transfer_ids,
        "reset_accounts": [account_map[r.account_id].name for r in pending_resets if r.account_id in account_map],
        "user": user,
        "transactions": txs,
        "accounts": accounts,
        "groups": groups,
        "parent_groups": parent_groups,
        "children_by_parent": children_by_parent,
        "balances": balances,
        "bank_total": bank_total,
        "cash_total": cash_total,
        "consolidated": bank_total + cash_total,
        "entries": entries,
        "expenses": expenses,
        "transfer_in": transfer_in-loan_in,
        "transfer_out": transfer_out-loan_out, "loan_in":loan_in, "loan_out":loan_out, "loan_interest":loan_interest, "loan_by_tx":loan_by_tx,
        "result": entries - expenses,
        "period_movement": period_movement,
        "opening": opening,
        "period_end_balance": period_end_balance,
        "has_detail_filter": has_detail_filter,
        "daily_rows": daily_rows,
        "group_rows": group_rows,
        "closing_lines": [] if status else finance_lines(db,start,end,account_id,grupo,subgrupo,tipo),
        "closing_pending": [] if status else finance_pending(db,start,end,account_id,tipo),
        "group_map": group_map,
        "account_map": account_map,
        "start": start,
        "end": end,
        "selected_account": account_id,
        "selected_group": grupo,
        "selected_subgroup": subgrupo,
        "selected_category": selected_category_value,
        "selected_type": tipo or "",
        "selected_status": status or "",
        "print_url": print_url,
        "today_url": period_url(today,today),
        "last7_url": period_url(today-timedelta(days=6),today),
        "month_url": period_url(today.replace(day=1),today),
        "return_to": return_to,
        "return_to_encoded": quote(return_to, safe=""),
        "today": today,
        "last7": today - timedelta(days=6),
        "month_start": today.replace(day=1),
        "message": request.query_params.get("msg"),
    })


@router.get("/admin/financeiro/imprimir", response_class=HTMLResponse)
def cashflow_print(
    request: Request,
    inicio: str,
    fim: str,
    conta: Optional[str] = None,
    categoria: Optional[str] = None,
    grupo: Optional[int] = None,
    subgrupo: Optional[int] = None,
    tipo: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    user = require_admin(request, db)
    start, end = parse_date_value(inicio), parse_date_value(fim)
    if not start or not end or start > end:
        raise HTTPException(400, "Período inválido")
    account_id = parse_optional_int_query(conta, "conta")
    category_group, category_subgroup = parse_category_filter(categoria)
    if categoria:
        grupo, subgrupo = category_group, category_subgroup
    txs = filtered_transactions(db, start, end, account_id, grupo, subgrupo, tipo, status)
    accounts, groups, balances, bank_total, cash_total = finance_context(db)
    group_map, _, _ = group_hierarchy(groups)
    account_map = {a.id: a for a in accounts}
    has_detail_filter = bool(grupo or subgrupo or tipo or status)
    entries, expenses, transfer_in, transfer_out, group_totals, opening, daily_rows, period_end_balance = period_summary(db, txs, start, end, account_id, has_detail_filter)
    period_movement = entries + transfer_in - expenses - transfer_out
    group_rows = build_group_rows(group_totals, group_map)
    loan_in = sum((Decimal(t.loan_repayment.principal) for t in txs if t.transaction_type == "loan_in"), Decimal("0"))
    loan_out = sum((Decimal(t.amount) for t in txs if t.transaction_type == "loan_out"), Decimal("0"))
    loan_interest = sum((Decimal(t.amount)-Decimal(t.loan_repayment.principal) for t in txs if t.transaction_type == "loan_in"), Decimal("0"))
    loan_by_tx = {l.transaction_id:l.id for l in db.scalars(select(GrantedLoan)).all()}
    loan_by_tx.update({r.transaction_id:r.loan_id for r in db.scalars(select(LoanRepayment)).all()})
    return templates.TemplateResponse(request, "cashflow_print.html", {
        "user": user, "transactions": txs, "start": start, "end": end,
        "entries": entries, "expenses": expenses, "transfer_in": transfer_in-loan_in, "transfer_out": transfer_out-loan_out, "loan_in":loan_in, "loan_out":loan_out, "loan_interest":loan_interest, "loan_by_tx":loan_by_tx,
        "result": entries-expenses, "period_movement": period_movement,
        "opening": opening, "period_end_balance": period_end_balance,
        "has_detail_filter": has_detail_filter, "selected_status": status or "", "status_label": STATUS_LABELS[status or ""],
        "open_transfer_ids": {t.id for t in txs if is_open_transfer(db,t)},
        "bank_total": bank_total, "cash_total": cash_total, "consolidated": bank_total+cash_total,
        "group_map": group_map, "account_map": account_map, "daily_rows": daily_rows, "group_rows": group_rows,
        "closing_lines": [] if status else finance_lines(db,start,end,account_id,grupo,subgrupo,tipo),
        "closing_pending": [] if status else finance_pending(db,start,end,account_id,tipo),
    })


@router.get("/admin/financeiro/lancamentos/novo", response_class=HTMLResponse)
def cash_transaction_new(request: Request, tipo: Optional[str] = None, return_to: Optional[str] = None, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    accounts, groups, _, _, _ = finance_context(db)
    group_map, parent_groups, _ = group_hierarchy(groups)
    initial_type = tipo if tipo in {"income", "expense", "transfer"} else "expense"
    return templates.TemplateResponse(request, "cash_transaction_form.html", {
        "user": user, "accounts": accounts, "groups": groups, "group_map": group_map,
        "parent_groups": parent_groups, "tx": None, "today": now_local().date(), "error": None,
        "initial_type": initial_type, "selected_parent_id": None, "selected_subgroup_id": None,
        "return_to": safe_finance_return_url(return_to),
        "message": request.query_params.get("msg"),
    })


@router.post("/admin/financeiro/lancamentos/novo", response_class=HTMLResponse)
def cash_transaction_create(
    request: Request,
    transaction_date: str = Form(...),
    transaction_type: str = Form(...),
    account_id: int = Form(...),
    destination_account_id: Optional[int] = Form(None),
    group_id: Optional[int] = Form(None),
    subgroup_id: Optional[int] = Form(None),
    description: str = Form(...),
    amount: str = Form(...),
    counterparty: str = Form(""),
    document_number: str = Form(""),
    notes: str = Form(""),
    save_action: str = Form("close"),
    return_to: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_admin(request, db)
    accounts, groups, _, _, _ = finance_context(db)
    group_map, parent_groups, _ = group_hierarchy(groups)
    try:
        d = parse_date_value(transaction_date)
        value = abs(parse_money(amount))
        if not d or value <= 0:
            raise ValueError("Informe data e valor válidos.")
        if transaction_type == "transfer":
            if not destination_account_id or destination_account_id == account_id:
                raise ValueError("Selecione uma conta de destino diferente da conta de origem.")
            transfer_group = db.scalar(select(CashGroup).where(CashGroup.name == "Transferências entre contas"))
            ref = uuid.uuid4().hex
            common = dict(transaction_date=d, description=description.strip(), amount=value, group_id=transfer_group.id if transfer_group else None, counterparty=counterparty.strip() or None, document_number=document_number.strip() or None, notes=notes.strip() or None, source="transfer", transfer_ref=ref, created_by_user_id=user.id, reconciled=True)
            db.add(CashTransaction(transaction_type="transfer_out", account_id=account_id, **common))
            db.add(CashTransaction(transaction_type="transfer_in", account_id=destination_account_id, **common))
        else:
            if transaction_type not in {"income", "expense"}:
                raise ValueError("Tipo de lançamento inválido.")
            group = resolve_subgroup_selection(db, subgroup_id, transaction_type)
            db.add(CashTransaction(transaction_date=d, description=description.strip(), transaction_type=transaction_type, amount=value, account_id=account_id, group_id=group.id if group else None, counterparty=counterparty.strip() or None, document_number=document_number.strip() or None, notes=notes.strip() or None, source="manual", created_by_user_id=user.id, reconciled=True))
        db.commit()
        if save_action == "new":
            return RedirectResponse("/admin/financeiro/lancamentos/novo?" + urlencode({"tipo": transaction_type, "msg": "Lançamento salvo. Cadastre o próximo.", "return_to": safe_finance_return_url(return_to)}), 303)
        return RedirectResponse(safe_finance_return_url(return_to, "Lançamento salvo"), 303)
    except Exception as exc:
        db.rollback()
        return templates.TemplateResponse(request, "cash_transaction_form.html", {
            "user": user, "accounts": accounts, "groups": groups, "group_map": group_map,
            "parent_groups": parent_groups, "tx": None, "today": now_local().date(), "error": str(exc),
            "initial_type": transaction_type, "selected_parent_id": group_id, "selected_subgroup_id": subgroup_id,
            "return_to": safe_finance_return_url(return_to),
        }, status_code=400)


@router.get("/admin/financeiro/lancamentos/{tx_id}/editar", response_class=HTMLResponse)
def cash_transaction_edit_page(tx_id: int, request: Request, return_to: Optional[str] = None, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    tx = db.get(CashTransaction, tx_id)
    if not tx:
        raise HTTPException(404, "Lançamento não encontrado")
    if tx.transaction_type in {"loan_in", "loan_out"}:
        raise HTTPException(400, "Desvincule o empréstimo antes de editar.")
    if tx.transfer_ref:
        raise HTTPException(400, "Transferências devem ser excluídas e lançadas novamente.")
    accounts, groups, _, _, _ = finance_context(db)
    group_map, parent_groups, _ = group_hierarchy(groups)
    parent, subgroup = group_parts(tx.group_id, group_map)
    return templates.TemplateResponse(request, "cash_transaction_form.html", {
        "user": user, "accounts": accounts, "groups": groups, "group_map": group_map,
        "parent_groups": parent_groups, "tx": tx, "today": now_local().date(), "error": None,
        "initial_type": tx.transaction_type,
        "selected_parent_id": parent.id if parent else None,
        "selected_subgroup_id": subgroup.id if subgroup else None,
        "return_to": safe_finance_return_url(return_to),
    })


@router.post("/admin/financeiro/lancamentos/{tx_id}/editar")
def cash_transaction_edit(
    tx_id: int, request: Request,
    transaction_date: str = Form(...), transaction_type: str = Form(...), account_id: int = Form(...),
    group_id: Optional[int] = Form(None), subgroup_id: Optional[int] = Form(None), description: str = Form(...), amount: str = Form(...),
    counterparty: str = Form(""), document_number: str = Form(""), notes: str = Form(""), reconciled: Optional[str] = Form(None),
    return_to: str = Form(""), db: Session = Depends(get_db),
):
    require_admin(request, db)
    db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()
    tx = db.get(CashTransaction, tx_id)
    if not tx or tx.transfer_ref or tx.transaction_type in {"loan_in", "loan_out"}:
        raise HTTPException(404, "Lançamento não encontrado ou não editável; desvincule empréstimos primeiro.")
    d = parse_date_value(transaction_date); value = abs(parse_money(amount))
    if not d or value <= 0 or transaction_type not in {"income", "expense"}:
        raise HTTPException(400, "Dados inválidos")
    try:
        group = resolve_subgroup_selection(db, subgroup_id, transaction_type)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    tx.transaction_date=d; tx.transaction_type=transaction_type; tx.account_id=account_id; tx.group_id=group.id if group else None
    tx.description=description.strip(); tx.amount=value; tx.counterparty=counterparty.strip() or None
    tx.document_number=document_number.strip() or None; tx.notes=notes.strip() or None; tx.reconciled=reconciled == "1"
    if group:
        remember_classification_rule(db, tx, group)
    db.commit()
    return RedirectResponse(safe_finance_return_url(return_to, "Lançamento alterado"), 303)


@router.post("/admin/financeiro/lancamentos/{tx_id}/classificar")
def cash_transaction_classify(
    tx_id: int, request: Request, subgroup_id: int = Form(...), group_id: Optional[int] = Form(None), return_to: str = Form(""), db: Session = Depends(get_db)
):
    require_admin(request, db)
    db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()
    tx = db.get(CashTransaction, tx_id)
    if not tx or tx.transaction_type not in {"income", "expense"}:
        raise HTTPException(404)
    try:
        group = resolve_subgroup_selection(db, subgroup_id, tx.transaction_type)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not group:
        raise HTTPException(400, "Selecione uma categoria/subgrupo.")
    tx.group_id = group.id; tx.reconciled = True
    remember_classification_rule(db, tx, group)
    db.commit()
    return RedirectResponse(safe_finance_return_url(return_to, "Lançamento classificado e regra lembrada para próximas importações"), 303)


def is_open_transfer(db, tx):
    if not tx or tx.transaction_type not in {"income", "expense", "transfer_in", "transfer_out"}:
        return False
    if not tx.transfer_ref:
        return True
    return not db.scalar(select(CashTransaction.id).where(
        CashTransaction.transfer_ref == tx.transfer_ref, CashTransaction.id != tx.id).limit(1))


def transfer_candidates(db, tx, days=3):
    opposite = ["expense", "transfer_out"] if tx.transaction_type in {"income", "transfer_in"} else ["income", "transfer_in"]
    candidates = db.scalars(select(CashTransaction).where(
        CashTransaction.account_id != tx.account_id,
        CashTransaction.transaction_type.in_(opposite),
        CashTransaction.amount == tx.amount,
        CashTransaction.transaction_date >= tx.transaction_date - timedelta(days=days),
        CashTransaction.transaction_date <= tx.transaction_date + timedelta(days=days),
    ).order_by(CashTransaction.transaction_date, CashTransaction.id)).all()
    return [c for c in candidates if not c.transfer_ref or
        (c.transfer_other_account_id == tx.account_id and is_open_transfer(db,c))]


def pair_transfer(tx, other, group_id):
    ref = tx.transfer_ref or uuid.uuid4().hex
    for leg, peer in ((tx, other), (other, tx)):
        leg.transaction_type = "transfer_in" if leg.transaction_type in {"income", "transfer_in"} else "transfer_out"
        leg.group_id = group_id
        leg.transfer_ref = ref
        leg.transfer_other_account_id = peer.account_id
        leg.reconciled = True


def render_transfer(request, db, user, tx, return_to, error=None, status=200, selected=None, mode="wait"):
    accounts = db.scalars(select(FinancialAccount).where(FinancialAccount.active.is_(True)).order_by(FinancialAccount.name)).all()
    return templates.TemplateResponse(request, "cash_transfer_from_transaction.html", {
        "user":user, "tx":tx, "accounts":accounts, "current_account":db.get(FinancialAccount,tx.account_id),
        "error":error, "return_to":safe_finance_return_url(return_to),
        "selected":selected or tx.transfer_other_account_id, "mode":mode,
        "candidates":transfer_candidates(db,tx), "incoming":tx.transaction_type in {"income","transfer_in"},
        "account_names":{a.id:a.name for a in accounts},
    }, status_code=status)


@router.get("/admin/financeiro/lancamentos/{tx_id}/transferencia", response_class=HTMLResponse)
def cash_transaction_transfer_page(tx_id: int, request: Request, return_to: Optional[str] = None, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    tx = db.get(CashTransaction, tx_id)
    if not is_open_transfer(db,tx):
        raise HTTPException(404, "Lançamento não disponível para conversão em transferência")
    return render_transfer(request,db,user,tx,return_to)


@router.post("/admin/financeiro/lancamentos/{tx_id}/transferencia", response_class=HTMLResponse)
def cash_transaction_transfer_submit(tx_id: int, request: Request, other_account_id: int = Form(...),
    transfer_mode: str = Form("wait"), counterpart_id: str = Form(""), return_to: str = Form(""), db: Session = Depends(get_db)):
    user = require_admin(request, db)
    db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()
    tx = db.get(CashTransaction, tx_id)
    if not is_open_transfer(db,tx):
        raise HTTPException(404, "Lançamento não disponível para conversão em transferência")
    try:
        other = db.get(FinancialAccount, other_account_id)
        if not other or not other.active or other.id == tx.account_id:
            raise ValueError("Selecione outra conta financeira.")
        if transfer_mode not in {"wait","create","link"}:
            raise ValueError("Selecione como tratar a outra conta.")
        candidates = [c for c in transfer_candidates(db,tx) if c.account_id == other.id]
        transfer_group = db.scalar(select(CashGroup).where(CashGroup.name == "Transferências entre contas"))
        gid=transfer_group.id if transfer_group else None
        incoming=tx.transaction_type in {"income","transfer_in"}
        if transfer_mode=="link":
            peer=next((c for c in candidates if str(c.id)==counterpart_id),None)
            if not peer:
                raise ValueError("Escolha um lançamento existente com valor e sentido correspondentes na outra conta.")
            if other.account_type=="bank" and peer.source!="bank_import":
                raise ValueError("Para vincular um banco, escolha o movimento já importado do extrato.")
            pair_transfer(tx,peer,gid)
            msg="Transferência vinculada e conciliada sem criar lançamento."
        else:
            if transfer_mode=="wait" and other.account_type!="bank":
                raise ValueError("O caixa físico não possui extrato. Crie a contrapartida ou vincule um lançamento existente.")
            if transfer_mode=="create" and candidates:
                raise ValueError("Há lançamento de mesmo valor e sentido na outra conta em até 3 dias. Confira e vincule o existente, ou aguarde o extrato. Nenhum lançamento criado.")
            tx.transaction_type="transfer_in" if incoming else "transfer_out"
            tx.group_id=gid; tx.transfer_ref=tx.transfer_ref or uuid.uuid4().hex
            tx.transfer_other_account_id=other.id; tx.reconciled=False
            if transfer_mode=="create":
                peer=CashTransaction(transaction_date=tx.transaction_date,description=tx.description,
                    transaction_type="transfer_out" if incoming else "transfer_in",amount=tx.amount,
                    account_id=other.id,group_id=gid,counterparty=tx.counterparty,document_number=tx.document_number,
                    notes=f"Contrapartida criada pelo lançamento #{tx.id}.",source="transfer",transfer_ref=tx.transfer_ref,
                    transfer_other_account_id=tx.account_id,reconciled=other.account_type=="cash",created_by_user_id=user.id)
                db.add(peer); tx.reconciled=True
                msg="Contrapartida criada. Se for banco, aguarde a confirmação pelo extrato."
            else:
                msg="Transferência registrada. Aguardando contrapartida no extrato, sem criar lançamento na outra conta."
        db.commit()
        return RedirectResponse(safe_finance_return_url(return_to,msg),303)
    except ValueError as exc:
        db.rollback()
        return render_transfer(request,db,user,tx,return_to,str(exc),400,other_account_id,transfer_mode)


@router.post("/admin/financeiro/lancamentos/{tx_id}/excluir")
def cash_transaction_delete(tx_id: int, request: Request, return_to: str = Form(""), db: Session = Depends(get_db)):
    require_admin(request, db)
    db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()
    tx = db.get(CashTransaction, tx_id)
    if not tx:
        raise HTTPException(404)
    if tx.transaction_type in {"loan_in", "loan_out"}:
        raise HTTPException(400, "Desvincule o empréstimo antes de excluir o lançamento.")
    if tx.transfer_ref:
        db.execute(delete(CashTransaction).where(CashTransaction.transfer_ref == tx.transfer_ref))
    else:
        db.delete(tx)
    db.commit()
    return RedirectResponse(safe_finance_return_url(return_to, "Lançamento excluído"), 303)


@router.get("/admin/financeiro/grupos", response_class=HTMLResponse)
def cash_groups_page(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    groups = db.scalars(select(CashGroup).order_by(CashGroup.nature, CashGroup.name)).all()
    group_map, parents, children_by_parent = group_hierarchy(groups)
    return templates.TemplateResponse(request, "cash_groups.html", {
        "user": user, "groups": groups, "group_map": group_map, "parents": parents,
        "children_by_parent": children_by_parent, "error": None,
        "message": request.query_params.get("msg")
    })


@router.post("/admin/financeiro/grupos")
def cash_group_create(
    request: Request, name: str = Form(...), nature: str = Form("expense"),
    parent_id: Optional[int] = Form(None), db: Session = Depends(get_db)
):
    require_admin(request, db)
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(400, "Informe o nome.")
    parent = db.get(CashGroup, parent_id) if parent_id else None
    duplicate_q = select(CashGroup.id).where(func.lower(CashGroup.name) == clean_name.lower())
    if parent_id:
        duplicate_q = duplicate_q.where(CashGroup.parent_id == parent_id)
    else:
        duplicate_q = duplicate_q.where(CashGroup.parent_id.is_(None))
    if db.scalar(duplicate_q):
        raise HTTPException(400, "Já existe um item com esse nome neste grupo")
    if parent_id and (not parent or parent.parent_id):
        raise HTTPException(400, "Grupo principal inválido")
    if parent:
        nature = parent.nature
    elif nature not in {"income", "expense", "transfer"}:
        raise HTTPException(400, "Natureza inválida")
    db.add(CashGroup(name=clean_name, nature=nature, parent_id=parent.id if parent else None, active=True))
    db.commit()
    return RedirectResponse("/admin/financeiro/grupos?msg=Item adicionado", 303)


@router.post("/admin/financeiro/grupos/{group_id}/editar")
def cash_group_edit(
    group_id: int, request: Request, name: str = Form(...), nature: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    require_admin(request, db)
    g = db.get(CashGroup, group_id)
    if not g:
        raise HTTPException(404)
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(400, "Informe o nome")
    duplicate_q = select(CashGroup.id).where(
        CashGroup.id != g.id,
        func.lower(CashGroup.name) == clean_name.lower(),
    )
    if g.parent_id:
        duplicate_q = duplicate_q.where(CashGroup.parent_id == g.parent_id)
    else:
        duplicate_q = duplicate_q.where(CashGroup.parent_id.is_(None))
    if db.scalar(duplicate_q):
        raise HTTPException(400, "Já existe outro item com esse nome neste grupo")
    g.name = clean_name
    if not g.parent_id and nature in {"income", "expense"} and nature != g.nature:
        g.nature = nature
        for child in db.scalars(select(CashGroup).where(CashGroup.parent_id == g.id)).all():
            child.nature = nature
    db.commit()
    return RedirectResponse("/admin/financeiro/grupos?msg=Alteração salva", 303)


@router.post("/admin/financeiro/grupos/{group_id}/status")
def cash_group_status(group_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db); g=db.get(CashGroup, group_id)
    if not g: raise HTTPException(404)
    g.active = not g.active; db.commit(); return RedirectResponse("/admin/financeiro/grupos?msg=Status atualizado", 303)


@router.get("/admin/financeiro/contas", response_class=HTMLResponse)
def financial_accounts_page(request: Request, db: Session = Depends(get_db)):
    user=require_admin(request, db)
    accounts, _, balances, bank_total, cash_total = finance_context(db)
    return templates.TemplateResponse(request, "financial_accounts.html", {"user":user,"accounts":accounts,"balances":balances,"bank_total":bank_total,"cash_total":cash_total,"error":None})


@router.post("/admin/financeiro/contas")
def financial_account_create(request: Request, name: str=Form(...), account_type: str=Form(...), bank_name: str=Form(""), agency: str=Form(""), account_number: str=Form(""), opening_balance: str=Form("0"), db: Session=Depends(get_db)):
    require_admin(request, db)
    if account_type not in {"bank","cash"}: raise HTTPException(400)
    if db.scalar(select(FinancialAccount).where(func.lower(FinancialAccount.name)==name.strip().lower())): raise HTTPException(400,"Já existe uma conta com esse nome")
    db.add(FinancialAccount(name=name.strip(),account_type=account_type,bank_name=bank_name.strip() or None,agency=agency.strip() or None,account_number=account_number.strip() or None,opening_balance=parse_money(opening_balance),active=True)); db.commit()
    return RedirectResponse("/admin/financeiro/contas",303)


@router.post("/admin/financeiro/contas/{account_id}/editar")
def financial_account_edit(account_id:int, request:Request, name:str=Form(...), bank_name:str=Form(""), agency:str=Form(""), account_number:str=Form(""), opening_balance:str=Form("0"), active:Optional[str]=Form(None), db:Session=Depends(get_db)):
    require_admin(request,db); acc=db.get(FinancialAccount,account_id)
    if not acc: raise HTTPException(404)
    acc.name=name.strip(); acc.bank_name=bank_name.strip() or None; acc.agency=agency.strip() or None; acc.account_number=account_number.strip() or None; acc.opening_balance=parse_money(opening_balance); acc.active=active=="1"; db.commit()
    return RedirectResponse("/admin/financeiro/contas",303)


DATE_ALIASES = {"data", "data lancamento", "dt lancamento", "data movimento", "data transacao", "data da transacao"}
DESC_ALIASES = {"historico", "descricao", "lancamento", "memo", "detalhe", "descricao do lancamento", "historico lancamento"}
AMOUNT_ALIASES = {"valor", "valor lancamento", "valor movimento", "amount", "valor da transacao"}
DEBIT_ALIASES = {"debito", "valor debito", "saida", "saidas"}
CREDIT_ALIASES = {"credito", "valor credito", "entrada", "entradas"}
BALANCE_ALIASES = {"saldo", "saldo conta", "saldo atual", "saldo disponivel", "saldo r$", "saldo (r$)"}
DOC_ALIASES = {"documento", "doc", "numero documento", "nro documento", "id transacao", "identificador"}
TYPE_ALIASES = {"d/c", "dc", "tipo", "natureza", "credito/debito", "debito/credito"}
COUNTERPARTY_ALIASES = {"razao social", "favorecido", "beneficiario", "contraparte", "nome favorecido", "nome do favorecido", "pagador", "recebedor"}
TAXID_ALIASES = {"cnpj/cpf", "cpf/cnpj", "cnpj cpf", "cpf cnpj", "cnpj", "cpf"}

BANK_PROFILE_LABELS = {
    "itau": "Itaú",
    "sicoob": "Sicoob",
    "c6": "C6 Bank",
    "nubank": "Nubank",
    "generic": "Genérico",
}

FINANCE_OWN_NAME = norm_text(os.getenv("FINANCE_OWN_NAME", "MERCADO SANENGE"))
FINANCE_OWN_TAX_ID = re.sub(r"\D", "", os.getenv("FINANCE_OWN_TAX_ID", "06030826000180"))



def normalize_tax_id(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def profile_from_bank_name(bank_name: Optional[str]) -> str:
    bank = norm_text(bank_name)
    if "itau" in bank:
        return "itau"
    if "sicoob" in bank:
        return "sicoob"
    if "nubank" in bank or "nu pagamentos" in bank:
        return "nubank"
    if bank == "c6" or "c6 bank" in bank or "c6bank" in bank:
        return "c6"
    return "generic"


def detect_bank_profile(matrix, bank_name: Optional[str] = None) -> str:
    # Primeiro tenta reconhecer pelo conteúdo do arquivo; o nome cadastrado da conta é só fallback.
    sample_parts = []
    for row in matrix[:35]:
        sample_parts.extend(str(v or "") for v in row[:12])
    sample = norm_text(" ".join(sample_parts))
    if "itau" in sample or "saldo total disponivel dia" in sample:
        return "itau"
    if "sicoob" in sample or "sisbr" in sample or "pix receb.outra if" in sample:
        return "sicoob"
    if "c6 bank" in sample:
        return "c6"
    return profile_from_bank_name(bank_name)


def is_balance_description(description: str) -> bool:
    d = norm_text(description)
    return (
        d.startswith("saldo anterior")
        or d.startswith("saldo bloq")
        or d.startswith("saldo do dia")
        or d.startswith("saldo total disponivel dia")
        or d.startswith("saldo em conta corrente")
        or d == "saldo"
    )


def is_own_party(item) -> bool:
    text = norm_text(" ".join([
        item.get("description") or "",
        item.get("counterparty") or "",
        item.get("tax_id") or "",
    ]))
    tax = normalize_tax_id(item.get("tax_id"))
    if FINANCE_OWN_TAX_ID and tax and tax == FINANCE_OWN_TAX_ID:
        return True
    return bool(FINANCE_OWN_NAME and FINANCE_OWN_NAME in text)


def learned_classification_for_item(db: Session, account: FinancialAccount, item: dict):
    signed = Decimal(item["signed_amount"])
    tx_type = "income" if signed > 0 else "expense"
    key = norm_text(item.get("description"))[:255]
    if not key:
        return None
    rule = db.scalar(select(CashClassificationRule).where(
        CashClassificationRule.account_id == account.id,
        CashClassificationRule.description_key == key,
        CashClassificationRule.transaction_type == tx_type,
        CashClassificationRule.active.is_(True),
    ))
    if not rule:
        return None
    group = db.get(CashGroup, rule.group_id)
    if not group or not group.active or group.nature != tx_type:
        return None
    rule.hits = int(rule.hits or 0) + 1
    rule.updated_at = now_local()
    return {
        "transaction_type": tx_type,
        "group_id": group.id,
        "group_name": group.name,
        "reconciled": True,
        "rule": "classificacao_aprendida",
    }


def existing_imported_transaction(db: Session, account_id: int, item: dict):
    signed = Decimal(item["signed_amount"])
    amount = abs(signed)
    candidates = db.scalars(select(CashTransaction).where(
        CashTransaction.account_id == account_id,
        CashTransaction.transaction_date == item["date"],
        CashTransaction.amount == amount,
        CashTransaction.source == "bank_import",
    )).all()
    desc = norm_text(item.get("description"))
    counterparty = norm_text(item.get("counterparty"))
    document = norm_text(item.get("document"))
    tax_id = normalize_tax_id(item.get("tax_id"))
    for tx in candidates:
        if norm_text(tx.description) != desc:
            continue
        if norm_text(tx.counterparty) != counterparty:
            continue
        if norm_text(tx.document_number) != document:
            continue
        if tax_id:
            try:
                raw = json.loads(tx.raw_data or "{}")
            except Exception:
                raw = {}
            existing_tax = normalize_tax_id(raw.get("tax_id"))
            if existing_tax and existing_tax != tax_id:
                continue
        # O sinal precisa coincidir, aceitando transferências já reconhecidas.
        positive_types = {"income", "transfer_in", "loan_in"}
        existing_positive = tx.transaction_type in positive_types
        if existing_positive != (signed > 0):
            continue
        return tx
    return None


def classify_statement_item(profile: str, item: dict) -> dict:
    signed = Decimal(item["signed_amount"])
    desc = norm_text(item.get("description"))
    counterparty = norm_text(item.get("counterparty"))
    full = f"{desc} {counterparty} {norm_text(item.get('tax_id'))}".strip()
    positive = signed > 0

    # Transferências da própria empresa nunca entram como receita/despesa consolidada.
    transfer_words = ("pix", "transf", "ted", "transferencia")
    if is_own_party(item) and any(w in full for w in transfer_words):
        return {
            "transaction_type": "transfer_in" if positive else "transfer_out",
            "group_name": "Transferências entre contas",
            "reconciled": False,
            "rule": "transferencia_conta_propria",
        }

    if profile == "itau":
        if positive and ("recebimento rede" in desc or desc.startswith("cabal caba") or "redecard" in counterparty):
            return {"transaction_type":"income","group_name":"Cartões recebimento","reconciled":True,"rule":"itau_cartoes"}
        if positive and "pix recebido" in desc:
            return {"transaction_type":"income","group_name":"Pix / recebimentos diversos","reconciled":True,"rule":"itau_pix_recebido"}
        if positive and desc == "recebimentos":
            return {"transaction_type":"income","group_name":"Pix / recebimentos diversos","reconciled":True,"rule":"itau_recebimentos"}
        if not positive and "vivo" in full:
            return {"transaction_type":"expense","group_name":"Telefone","reconciled":True,"rule":"itau_vivo"}
        if not positive and any(x in full for x in ("tarifa", "juros", "encargo", "iof")):
            return {"transaction_type":"expense","group_name":"Tarifas bancárias","reconciled":True,"rule":"itau_tarifas"}
        if not positive and ("emprestimo" in full or "financiamento" in full):
            return {"transaction_type":"expense","group_name":"Empréstimos","reconciled":True,"rule":"itau_emprestimo"}
        # BOLETO PAGO pode ser mercadoria, serviço, imposto etc.; não forçar grupo.
        if not positive and "boleto pago" in desc:
            return {"transaction_type":"expense","group_name":"A classificar - Despesas","reconciled":False,"rule":"itau_boleto_generico"}

    if profile == "sicoob":
        card_names = ("alelo", "ticket servicos", "cooper card", "naip", "verocheque")
        if positive and any(name in full for name in card_names):
            return {"transaction_type":"income","group_name":"Cartões recebimento","reconciled":True,"rule":"sicoob_cartoes"}
        if positive and ("cred.ted-str" in desc or "cred.tr.ct.intercre" in desc) and any(name in full for name in card_names):
            return {"transaction_type":"income","group_name":"Cartões recebimento","reconciled":True,"rule":"sicoob_cartoes_credito"}
        if positive and "pix receb" in desc:
            return {"transaction_type":"income","group_name":"Pix / recebimentos diversos","reconciled":True,"rule":"sicoob_pix_recebido"}
        if not positive and ("deb pacote servicos" in desc or "pacote servicos" in desc or "tarifa" in full):
            return {"transaction_type":"expense","group_name":"Tarifas bancárias","reconciled":True,"rule":"sicoob_tarifas"}
        if not positive and "emprestimo" in full:
            return {"transaction_type":"expense","group_name":"Empréstimos","reconciled":True,"rule":"sicoob_emprestimo"}
        if not positive and ("pix.emit" in desc or "pagamento pix" in full):
            return {"transaction_type":"expense","group_name":"A classificar - Despesas","reconciled":False,"rule":"sicoob_pix_pagamento"}

    # Regras seguras, independentes do banco.
    if positive and ("pix receb" in desc or "pix qr code recebido" in desc):
        return {"transaction_type":"income","group_name":"Pix / recebimentos diversos","reconciled":True,"rule":"generic_pix_recebido"}
    if not positive and any(x in full for x in ("tarifa", "juros banc", "pacote servicos")):
        return {"transaction_type":"expense","group_name":"Tarifas bancárias","reconciled":True,"rule":"generic_tarifa"}
    return {
        "transaction_type": "income" if positive else "expense",
        "group_name": "A classificar - Receitas" if positive else "A classificar - Despesas",
        "reconciled": False,
        "rule": "generic",
    }


def link_pending_internal_transfers(db: Session) -> int:
    waiting = db.scalars(select(CashTransaction).where(
        CashTransaction.transfer_other_account_id.is_not(None), CashTransaction.transfer_ref.is_not(None),
        CashTransaction.reconciled.is_(False),
        CashTransaction.transaction_type.in_(["transfer_in", "transfer_out"]),
    )).all()
    waiting = [t for t in waiting if is_open_transfer(db,t)]
    choices = {t.id:[c for c in transfer_candidates(db,t,days=0)
        if c.account_id==t.transfer_other_account_id and c.source=="bank_import"] for t in waiting}
    counts=Counter(c.id for cs in choices.values() for c in cs)
    reserved=set(counts)
    explicit_linked=0
    for t in waiting:
        cs=choices[t.id]
        if len(cs)==1 and counts[cs[0].id]==1 and is_open_transfer(db,t) and is_open_transfer(db,cs[0]):
            pair_transfer(t,cs[0],t.group_id)
            explicit_linked+=1
            db.flush()
    db.flush()
    pending = db.scalars(
        select(CashTransaction).where(
            CashTransaction.source == "bank_import",
            CashTransaction.transaction_type.in_(["transfer_in", "transfer_out"]),
            CashTransaction.transfer_ref.is_(None),
        ).order_by(CashTransaction.transaction_date, CashTransaction.id)
    ).all()
    linked = explicit_linked
    used = reserved
    for tx in pending:
        if tx.id in used:
            continue
        opposite = "transfer_out" if tx.transaction_type == "transfer_in" else "transfer_in"
        candidates = [
            other for other in pending
            if other.id not in used
            and other.id != tx.id
            and other.account_id != tx.account_id
            and other.transaction_type == opposite
            and other.transaction_date == tx.transaction_date
            and Decimal(other.amount or 0) == Decimal(tx.amount or 0)
        ]
        if len(candidates) == 1:
            other = candidates[0]
            reverse = [p for p in pending if p.id not in used and p.account_id != other.account_id
                and p.transaction_type == tx.transaction_type and p.transaction_date == other.transaction_date
                and Decimal(p.amount or 0) == Decimal(other.amount or 0)]
            if len(reverse) != 1:
                continue
            pair_transfer(tx,other,tx.group_id)
            used.update({tx.id, other.id})
            linked += 1
    return linked


def read_statement_matrix(filename: str, content: bytes):
    ext = Path(filename).suffix.lower()
    if ext == ".xlsx":
        book = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        sheet = book[book.sheetnames[0]]
        return [[cell.value for cell in row] for row in sheet.iter_rows()]
    if ext == ".xls":
        if xlrd is None:
            raise ValueError("Suporte a .xls indisponível. Atualize as dependências do servidor.")
        book = xlrd.open_workbook(file_contents=content)
        sheet = book.sheet_by_index(0)
        return [sheet.row_values(i) for i in range(sheet.nrows)]
    raise ValueError("Envie um extrato .xls ou .xlsx")


def find_column(headers, aliases):
    for i, h in enumerate(headers):
        if h in aliases:
            return i
    for i, h in enumerate(headers):
        if any(a in h for a in aliases if len(a) >= 5):
            return i
    return None


def detect_statement_layout(matrix):
    best = None
    for idx, row in enumerate(matrix[:30]):
        headers = [norm_text(v) for v in row]
        date_col = find_column(headers, DATE_ALIASES)
        desc_col = find_column(headers, DESC_ALIASES)
        amount_col = find_column(headers, AMOUNT_ALIASES)
        debit_col = find_column(headers, DEBIT_ALIASES)
        credit_col = find_column(headers, CREDIT_ALIASES)
        if date_col is not None and desc_col is not None and (amount_col is not None or debit_col is not None or credit_col is not None):
            score = 3 + sum(x is not None for x in [amount_col, debit_col, credit_col, find_column(headers,BALANCE_ALIASES), find_column(headers,DOC_ALIASES), find_column(headers,TYPE_ALIASES), find_column(headers,COUNTERPARTY_ALIASES), find_column(headers,TAXID_ALIASES)])
            candidate = {"header_row":idx,"date":date_col,"desc":desc_col,"amount":amount_col,"debit":debit_col,"credit":credit_col,"balance":find_column(headers,BALANCE_ALIASES),"doc":find_column(headers,DOC_ALIASES),"kind":find_column(headers,TYPE_ALIASES),"counterparty":find_column(headers,COUNTERPARTY_ALIASES),"tax_id":find_column(headers,TAXID_ALIASES),"score":score}
            if best is None or score > best["score"]: best=candidate
    if not best:
        raise ValueError("Não consegui reconhecer as colunas do extrato. Envie este modelo de banco para criarmos um importador específico.")
    return best


def row_value(row, idx):
    return row[idx] if idx is not None and idx < len(row) else None


def parse_statement_rows(matrix):
    layout = detect_statement_layout(matrix)
    parsed=[]
    for raw in matrix[layout["header_row"]+1:]:
        d=parse_date_value(row_value(raw,layout["date"])); desc=str(row_value(raw,layout["desc"]) or "").strip()
        if not d or not desc or is_balance_description(desc):
            continue
        amount=Decimal("0")
        if layout["credit"] is not None or layout["debit"] is not None:
            credit=parse_money(row_value(raw,layout["credit"])); debit=parse_money(row_value(raw,layout["debit"])); amount=abs(credit) if credit else -abs(debit)
        else:
            amount=parse_money(row_value(raw,layout["amount"]))
            kind=norm_text(row_value(raw,layout["kind"])) if layout["kind"] is not None else ""
            if amount > 0 and kind in {"d","debito","saida","s"}: amount=-amount
            elif amount < 0 and kind in {"c","credito","entrada","e"}: amount=abs(amount)
        if amount == 0: continue
        bal=row_value(raw,layout["balance"]); balance=parse_money(bal) if bal not in (None,"") else None
        doc=str(row_value(raw,layout["doc"]) or "").strip() or None
        counterparty=str(row_value(raw,layout["counterparty"]) or "").strip() or None
        tax_id=str(row_value(raw,layout["tax_id"]) or "").strip() or None
        parsed.append({"date":d,"description":desc,"signed_amount":amount,"balance":balance,"document":doc,"counterparty":counterparty,"tax_id":tax_id,"raw":raw})
    if not parsed: raise ValueError("Nenhum lançamento válido foi encontrado no extrato.")
    return parsed


@router.get("/admin/financeiro/importar", response_class=HTMLResponse)
def bank_import_page(request:Request, db:Session=Depends(get_db)):
    return render_bank_import(request, db, require_admin(request,db), message=request.query_params.get("msg"))


def render_bank_import(request, db, user, message=None, error=None):
    accounts=db.scalars(select(FinancialAccount).where(FinancialAccount.account_type=="bank").order_by(FinancialAccount.name)).all()
    imports=db.scalars(select(BankStatementImport).order_by(BankStatementImport.imported_at.desc()).limit(20)).all()
    rules=db.scalars(select(CashClassificationRule).where(CashClassificationRule.active.is_(True)).order_by(CashClassificationRule.updated_at.desc()).limit(100)).all()
    groups=db.scalars(select(CashGroup)).all()
    account_map={a.id:a for a in accounts}
    group_map={g.id:g for g in groups}
    account_profiles={a.id:BANK_PROFILE_LABELS.get(profile_from_bank_name(a.bank_name or a.name), "Genérico") for a in accounts}
    return templates.TemplateResponse(request,"bank_import.html",{
        "user":user,"accounts":accounts,"imports":imports,"rules":rules,"account_map":account_map,"group_map":group_map,
        "account_profiles":account_profiles,"error":error,"message":message,"pdf_import_version":PDF_IMPORT_VERSION,"ofx_import_version":"7.30"
    },status_code=400 if error else 200, headers={"Cache-Control":"no-store"})


@router.post("/admin/financeiro/regras/{rule_id}/excluir")
def classification_rule_delete(rule_id:int, request:Request, db:Session=Depends(get_db)):
    require_admin(request,db)
    rule=db.get(CashClassificationRule,rule_id)
    if not rule:
        raise HTTPException(404)
    db.delete(rule); db.commit()
    return RedirectResponse("/admin/financeiro/importar?msg=Regra de classificação removida",303)


def statement_identity(item):
    return {"description":norm_text(item.get("description")),"counterparty":norm_text(item.get("counterparty")),
            "document":norm_text(item.get("document")),"tax_id":normalize_tax_id(item.get("tax_id"))}


def plan_statement_import(db, account, rows, pdf_info):
    start=pdf_info["start"] if pdf_info else min(r["date"] for r in rows)
    end=pdf_info["end"] if pdf_info else max(r["date"] for r in rows)
    c6=profile_from_bank_name(account.bank_name or account.name)=="c6"
    old=db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
        CashTransaction.transaction_date>=start,CashTransaction.transaction_date<=end,
        CashTransaction.source=="bank_import").order_by(CashTransaction.id)).all()
    buckets=defaultdict(list); pdf_ids=set(); old_identity={}

    def metadata(tx):
        try: raw=json.loads(tx.raw_data or "{}")
        except Exception: raw={}
        return raw if isinstance(raw,dict) else {}

    def from_pdf(raw):
        return raw.get("format")=="pdf" or (isinstance(raw.get("row"),list) and raw["row"] and raw["row"][0]=="PDF")

    def identity(tx, raw):
        saved=raw.get("identity")
        return saved if isinstance(saved,dict) else statement_identity({"description":tx.description,"counterparty":tx.counterparty,"document":tx.document_number,"tax_id":raw.get("tax_id")})

    for tx in old:
        raw=metadata(tx)
        if from_pdf(raw): pdf_ids.add(tx.id)
        old_identity[tx.id]=identity(tx,raw)
        buckets[(tx.transaction_date,tx_sign(tx.transaction_type)*Decimal(tx.amount))].append(tx)
    manual_keys=set()
    if pdf_info or pdf_ids:
        manual=db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
            CashTransaction.transaction_date>=start,CashTransaction.transaction_date<=end,
            CashTransaction.source!="bank_import")).all()
        manual_keys={(tx.transaction_date,tx_sign(tx.transaction_type)*Decimal(tx.amount)) for tx in manual
            if not (tx.source=="transfer" and tx.transfer_ref and not tx.reconciled)}
    # PDF uses transaction date, while some spreadsheets use processing date.
    # Only a cross-format date ambiguity needs this conservative check. Two PDFs
    # with different transaction dates are distinct, even with identical PIX text/value.
    near=defaultdict(list)
    if c6:
        for tx in db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
            CashTransaction.transaction_date>=start-timedelta(days=7),CashTransaction.transaction_date<=end+timedelta(days=7),
            CashTransaction.source=="bank_import")).all():
            raw=metadata(tx)
            if bool(pdf_info)!=from_pdf(raw):
                near[(identity(tx,raw).get("description"),tx_sign(tx.transaction_type)*Decimal(tx.amount))].append(tx)
    used=set(); occurrences=Counter(); assigned=set(); issues=[]
    known_keys={tx.import_key for tx in old if tx.import_key}
    entries=[]
    for item in rows:
        signed=Decimal(item["signed_amount"]).quantize(Decimal("0.01")); ident=statement_identity(item)
        key_source=f'{account.id}|{item["date"]}|{ident["description"]}|{ident["counterparty"]}|{ident["tax_id"]}|{signed}|{ident["document"]}'
        occurrences[key_source]+=1; n=occurrences[key_source]
        key=hashlib.sha256((key_source if n==1 else f'{key_source}|occ={n}').encode()).hexdigest()
        entries.append(dict(item=item,signed=signed,ident=ident,key_source=key_source,n=n,key=key,match=None))

    def compatible(entry, tx):
        ident=entry["ident"]; prev=old_identity[tx.id]
        return prev.get("description")==ident["description"] and all(not ident[k] or not prev.get(k) or ident[k]==prev[k] for k in ("counterparty","document","tax_id"))

    def candidates(entry):
        return [tx for tx in buckets[(entry["item"]["date"],entry["signed"])] if tx.id not in used]

    def bind(entry,tx):
        entry["match"]=tx; used.add(tx.id)

    # Reserve exact matches for the entire file first. An incomplete XLS row
    # must not consume the only candidate of a later exact match.
    for entry in entries:
        exact=[tx for tx in candidates(entry) if tx.import_key==entry["key"] and compatible(entry,tx)]
        if exact: bind(entry,exact[0])
    for entry in entries:
        if entry["match"] is not None: continue
        options=[tx for tx in candidates(entry) if compatible(entry,tx)]
        if not options: continue
        if len(options)>1 and (pdf_info or any(tx.id in pdf_ids for tx in options)):
            identities={tuple(sorted(old_identity[tx.id].items())) for tx in options}
            if len(identities)>1:
                issues.append((entry["item"]["date"],entry["signed"],"mais de um lançamento anterior compatível")); continue
        bind(entry,options[0])

    result=[]
    for entry in entries:
        item=entry["item"]; signed=entry["signed"]; ident=entry["ident"]; key=entry["key"]
        if entry["match"] is not None:
            result.append((item,key,True)); continue
        # Distinct new PIX of equal value on the same day are legitimate if all
        # prior rows were matched. Only remaining unmatched rows are conflicts.
        if any(pdf_info or tx.id in pdf_ids for tx in candidates(entry)):
            issues.append((item["date"],signed,"descrição ou documento diferente de um lançamento anterior"))
        if (item["date"],signed) in manual_keys:
            issues.append((item["date"],signed,"possível lançamento manual já registrado"))
        for tx in near[(ident["description"],signed)]:
            if tx.id in used or tx.transaction_date==item["date"] or abs((tx.transaction_date-item["date"]).days)>7:
                continue
            # When the PDF contains both dates, use that evidence instead of
            # assuming every same-value PIX within a week might be a duplicate.
            accounting=parse_date_value(item.get("accounting_date")) if pdf_info else parse_date_value(metadata(tx).get("accounting_date"))
            other_date=tx.transaction_date if pdf_info else item["date"]
            if accounting is None or accounting==other_date:
                issues.append((item["date"],signed,"possível diferença entre data de movimento e processamento em PDF/Excel"))
                break
        n=entry["n"]; key_source=entry["key_source"]
        while key in assigned or key in known_keys:
            n+=1; key=hashlib.sha256(f'{key_source}|occ={n}'.encode()).hexdigest()
        assigned.add(key); result.append((item,key,False))
    # Still fail closed if a previously imported movement is absent from the
    # new overlapping PDF. Never silently discard or replace a saved entry.
    for tx in old:
        if tx.id not in used and (pdf_info or tx.id in pdf_ids):
            issues.append((tx.transaction_date,tx_sign(tx.transaction_type)*Decimal(tx.amount),"lançamento anterior não encontrado no novo extrato"))
    if issues:
        unique=list(dict.fromkeys(issues))
        details="; ".join(f"{d:%d/%m/%Y} — R$ {v:.2f} ({reason})" for d,v,reason in unique[:5])
        more=f"; mais {len(unique)-5} divergência(s)" if len(unique)>5 else ""
        raise ValueError(f"Conferência de sobreposição: nada foi gravado. {len(unique)} divergência(s): {details}{more}. Confira esses movimentos ou exporte somente os dias ainda não importados, de preferência no mesmo formato anterior.")
    return result


def plan_ofx_import(db, account, rows, info):
    history=db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
        CashTransaction.source=="bank_import")).all()
    old=[t for t in history if info["start"]<=t.transaction_date<=info["last"]]
    def raw(tx):
        try: value=json.loads(tx.raw_data or "{}")
        except (ValueError, TypeError): return {}
        return value if isinstance(value,dict) else {}
    def is_ofx(meta):
        original=meta.get("row")
        return meta.get("format")=="ofx" or (isinstance(original,list) and len(original)==8 and original[0]=="OFX")
    if any(not is_ofx(raw(t)) for t in old):
        raise ValueError("Há lançamentos de PDF/Excel nesse período. Use a reinicialização por conta antes da primeira importação OFX, ou escolha um período sem sobreposição.")
    documents=[r.get("checknum") for r in rows]
    if any(not isinstance(d,str) or not d or len(d)>120 for d in documents) or len(set(documents))!=len(documents):
        raise ValueError("OFX: CHECKNUM ausente, inválido ou repetido. Nada gravado.")
    itau=info.get("profile")=="itau"
    # Itaú may renumber documents between exports. New keys include the
    # original bank content; old keys are never rewritten.
    def bank_signature(original):
        if not isinstance(original,list) or len(original)!=8 or original[0]!="OFX": return None
        kind,name,memo=(norm_text(original[j]) for j in (3,4,5))
        return (kind,name,memo) if name or memo else None
    def financial_key(r):
        return (r["date"],Decimal(r["signed_amount"]).quantize(Decimal("0.01")))
    def saved_key(t):
        return (t.transaction_date,(tx_sign(t.transaction_type)*Decimal(t.amount)).quantize(Decimal("0.01")))
    def new_key(r,d):
        if not itau: return hashlib.sha256(f'OFX|CHECKNUM|{account.id}|{d}'.encode()).hexdigest()
        day,value=financial_key(r)
        payload=json.dumps(["OFX", "CHECKNUM", account.id, d, str(day), str(value), bank_signature(r.get("raw"))],ensure_ascii=False)
        return hashlib.sha256(payload.encode()).hexdigest()
    keys=[new_key(r,d) for r,d in zip(rows,documents)]
    by_document=defaultdict(list)
    for t in history:
        meta=raw(t)
        if not is_ofx(meta): continue
        original=meta.get("row")
        # V7.28 saved CHECKNUM or REFNUM in row[7]; do not use editable document_number.
        document=meta.get("checknum") if "checknum" in meta else (
            original[7] if isinstance(original,list) and len(original)==8 and original[0]=="OFX" else None)
        if isinstance(document,str) and document:
            by_document[document].append(t)
    manual=db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
        CashTransaction.transaction_date>=info["start"],CashTransaction.transaction_date<=info["last"],
        CashTransaction.source!="bank_import")).all()
    manual_keys={(t.transaction_date,tx_sign(t.transaction_type)*Decimal(t.amount)) for t in manual
        if not (t.source=="transfer" and t.transfer_ref and not t.reconciled)}
    matched=set(); matches={}
    def bind(i,t):
        matches[i]=t; matched.add(t.id)
    if itau:
        # Reserve exact original-content matches before accepting a document
        # number alone: a shifted sequence may collide with another payment.
        incoming=defaultdict(list); historical=defaultdict(list)
        for i,r in enumerate(rows):
            sig=bank_signature(r.get("raw"))
            if sig: incoming[(financial_key(r),sig)].append(i)
        for t in old:
            sig=bank_signature(raw(t).get("row"))
            if sig: historical[(saved_key(t),sig)].append(t)
        for key,indices in incoming.items():
            candidates=historical.get(key,[])
            if len(indices)==len(candidates)==1:
                bind(indices[0],candidates[0])
        # For identical bank descriptions/amounts, only a unique CHECKNUM
        # match can disambiguate. Never guess a renumbered identical payment.
        for i,r in enumerate(rows):
            if i in matches: continue
            candidates=[t for t in by_document.get(documents[i],[]) if t.id not in matched and saved_key(t)==financial_key(r)]
            if len(candidates)!=1: continue
            t=candidates[0]
            sig=bank_signature(r.get("raw")); prev=bank_signature(raw(t).get("row"))
            if sig and prev and sig!=prev:
                # Text changes alone are accepted only for a unique financial
                # pair when no original-content match competed for either side.
                if len([j for j,x in enumerate(rows) if j not in matches and financial_key(x)==financial_key(r)])!=1: continue
                if len([x for x in old if x.id not in matched and saved_key(x)==financial_key(r)])!=1: continue
            bind(i,t)
    else:
        for i,r in enumerate(rows):
            candidates=by_document.get(documents[i],[])
            if not candidates: continue
            t=candidates[0]
            if len(candidates)!=1 or t.id in matched:
                raise ValueError(f'OFX: CHECKNUM {documents[i]} ambíguo em {r["date"]:%d/%m/%Y}: {len(candidates)} registro(s) no histórico. Nenhum lançamento gravado.')
            saved_amount=tx_sign(t.transaction_type)*Decimal(t.amount)
            if t.transaction_date!=r["date"] or saved_amount!=r["signed_amount"]:
                raise ValueError(f'OFX: CHECKNUM {documents[i]} com dados divergentes. Extrato: {r["date"]:%d/%m/%Y}, R$ {r["signed_amount"]:.2f}; histórico (ID {t.id}): {t.transaction_date:%d/%m/%Y}, R$ {saved_amount:.2f}. Nenhum lançamento gravado.')
            bind(i,t)
    missing=[t for t in old if t.id not in matched]
    if missing:
        details="; ".join(f'{t.transaction_date:%d/%m/%Y} — R$ {tx_sign(t.transaction_type)*Decimal(t.amount):.2f}' for t in missing[:5])
        raise ValueError(f'OFX sobreposto: {len(missing)} lançamento(s) anterior(es) não identificado(s): {details}. Exporte o período completo ou confira os lançamentos anteriores. Nada gravado.')
    plan=[]
    known_keys={t.import_key for t in history if t.import_key}
    for i,(r,k) in enumerate(zip(rows,keys)):
        t=matches.get(i)
        if t is None and (r["date"],r["signed_amount"]) in manual_keys:
            raise ValueError(f'OFX: possível duplicidade com lançamento manual em {r["date"]:%d/%m/%Y}, R$ {r["signed_amount"]:.2f}. Confira no fluxo de caixa.')
        if t is None and k in known_keys:
            raise ValueError("OFX: chave de importação já existente sem correspondência segura. Nada gravado.")
        # Preserve existing IDs, import keys, classifications and transfer links.
        plan.append((r,t.import_key if t else k,t is not None))
    return plan


def plan_synthetic_matches(db, account, plan, info):
    """Reserve each provisional transfer once, identically in preview and import.

    Itaú can post a PIX on the next business day and retain the original
    transaction date (DD/MM) in the memo. Never infer a cross-date match
    from the amount alone. Require an existing imported opposite bank leg.
    """
    pending=db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
        CashTransaction.source=="transfer", CashTransaction.reconciled.is_(False),
        CashTransaction.transfer_ref.is_not(None))).all()
    by_amount=defaultdict(list)
    for t in pending:
        by_amount[(t.transaction_type,Decimal(t.amount))].append(t)
    choices={}; counts=Counter()
    for r,k,dup in plan:
        if dup: continue
        signed=Decimal(r["signed_amount"])
        direction="transfer_in" if signed>0 else "transfer_out"
        memo=norm_text(r.get("description"))
        # Only an explicit original PIX date in the bank's own memo is evidence.
        pix_dates=set(re.findall(r"(?<![0-9])([0-3][0-9]/[01][0-9])(?![0-9/])",memo)) if (
            info.get("profile")=="itau" and info.get("format")=="ofx" and is_own_party(r) and
            memo.startswith("pix recebido" if signed>0 else "pix enviado")) else set()
        candidates=[]
        for t in by_amount[(direction,abs(signed))]:
            if t.transaction_date==r["date"]:
                candidates.append(t); continue
            if not (0<(r["date"]-t.transaction_date).days<=3 and
                    pix_dates=={t.transaction_date.strftime("%d/%m")}):
                continue
            peers=db.scalars(select(CashTransaction).where(CashTransaction.transfer_ref==t.transfer_ref,
                CashTransaction.id!=t.id)).all()
            if len(peers)!=1: continue
            peer=peers[0]
            if (peer.source!="bank_import" or peer.account_id==account.id or
                peer.transaction_type!=("transfer_out" if signed>0 else "transfer_in") or
                Decimal(peer.amount)!=abs(signed) or peer.transaction_date!=t.transaction_date or
                t.transfer_other_account_id not in (None,peer.account_id) or
                peer.transfer_other_account_id not in (None,account.id)):
                continue
            if t.transaction_date<info["start"]:
                raise ValueError(f'Transferência de R$ {abs(signed):.2f} criada em {t.transaction_date:%d/%m/%Y}, contabilizada em {r["date"]:%d/%m/%Y}. Exporte também a data original para conferir o saldo anterior. Nada gravado.')
            candidates.append(t)
        if len(candidates)>1:
            raise ValueError(f'Transferência pendente ambígua em {r["date"]:%d/%m/%Y}, R$ {signed:.2f}. Confira antes de importar.')
        if candidates:
            choices[k]=candidates[0]; counts[candidates[0].id]+=1
    if any(n>1 for n in counts.values()):
        raise ValueError('Transferência pendente corresponde a mais de um movimento do extrato. Confira antes de importar. Nada gravado.')
    return choices


def reset_info(db,account,start):
    imported=db.scalars(select(CashTransaction).where(CashTransaction.account_id==account.id,
        CashTransaction.transaction_date>=start,CashTransaction.source=="bank_import")).all()
    refs={t.transfer_ref for t in imported if t.transfer_ref}
    paired=[]
    for ref in refs:
        paired.extend(db.scalars(select(CashTransaction).where(CashTransaction.transfer_ref==ref)).all())
    all_rows={t.id:t for t in imported+paired}
    preserve=set()
    for t in imported:
        # Keep the bank leg of a previously linked transfer as
        # an unreconciled placeholder; reimport confirms it instead of doubling it.
        if t.transfer_ref and any(o.id!=t.id and o.transfer_ref==t.transfer_ref for o in paired):
            preserve.add(t.id)
    batches=db.scalars(select(BankStatementImport).where(BankStatementImport.financial_account_id==account.id)).all()
    affected={t.bank_import_id for t in imported if t.bank_import_id}
    used=set(db.scalars(select(CashTransaction.bank_import_id).where(CashTransaction.account_id==account.id,CashTransaction.bank_import_id.is_not(None))).all())
    batches=[b for b in batches if b.id in affected or b.id not in used]
    return imported,all_rows,preserve,batches


def serial_row(obj):
    return {c.name:getattr(obj,c.name) for c in obj.__table__.columns}


def reset_page(request,db,user,account_id=None,start=None,error=None):
    accounts=db.scalars(select(FinancialAccount).where(FinancialAccount.account_type=="bank").order_by(FinancialAccount.name)).all()
    resets=db.scalars(select(BankImportReset).order_by(BankImportReset.id.desc()).limit(30)).all()
    account=next((a for a in accounts if a.id==account_id),None)
    start=start or now_local().date().replace(day=1)
    info=reset_info(db,account,start) if account else None
    token=secrets.token_urlsafe(32); request.session["bank_reset_csrf"]=token
    request.session["bank_reset_scope"]=[account_id,str(start)]
    return templates.TemplateResponse(request,"bank_reset.html",dict(user=user,accounts=accounts,account=account,start=start,info=info,resets=resets,token=token,error=error),status_code=400 if error else 200,headers={"Cache-Control":"no-store"})


@router.get("/admin/financeiro/importar/reiniciar",response_class=HTMLResponse)
def bank_reset_page(request:Request,account_id:Optional[int]=None,inicio:Optional[date]=None,db:Session=Depends(get_db)):
    return reset_page(request,db,require_admin(request,db),account_id,inicio)


@router.post("/admin/financeiro/importar/reiniciar",response_class=HTMLResponse)
def bank_reset_submit(request:Request,account_id:int=Form(...),inicio:date=Form(...),password:str=Form(...),confirmacao:str=Form(...),token:str=Form(...),db:Session=Depends(get_db)):
    user=require_admin(request,db)
    try:
        if not hmac.compare_digest(token,request.session.get("bank_reset_csrf","")) or not token or request.session.get("bank_reset_scope")!=[account_id,str(inicio)]:
            raise ValueError('Confirmação expirada. Abra a tela novamente.')
        if confirmacao!="REIMPORTAR" or not verify_password(password,user.password_hash):
            raise ValueError('Confirme digitando REIMPORTAR e informe sua senha de administrador.')
        if inicio>now_local().date(): raise ValueError('A data inicial não pode ser futura.')
        accounts=db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()
        account=next((a for a in accounts if a.id==account_id and a.account_type=="bank"),None)
        if not account: raise ValueError('Selecione uma conta bancária.')
        if db.get_bind().dialect.name=="postgresql":
            db.execute(text("LOCK TABLE cash_transactions, bank_statement_imports IN SHARE ROW EXCLUSIVE MODE"))
        imported,all_rows,preserve,batches=reset_info(db,account,inicio)
        if not imported: raise ValueError('Não há lançamentos importados para remover nesse período.')
        if any(t.transaction_type in {'loan_in','loan_out'} for t in imported):
            raise ValueError('O período contém lançamentos vinculados a empréstimos. Desvincule as devoluções e cancele os empréstimos afetados antes de reiniciar. Nada foi removido.')
        snapshot_rows=dict(all_rows)
        for b in batches:
            snapshot_rows.update({t.id:t for t in db.scalars(select(CashTransaction).where(CashTransaction.bank_import_id==b.id)).all()})
        snapshot=json.dumps(dict(account=serial_row(account),transactions=[serial_row(t) for t in snapshot_rows.values()],imports=[serial_row(b) for b in batches],start=inicio),default=str,ensure_ascii=False)
        reset=BankImportReset(account_id=account.id,start_date=inicio,created_by_user_id=user.id,snapshot=snapshot,awaiting_opening=True)
        db.add(reset)
        removed={t.id for t in imported if t.id not in preserve}
        removed_refs={t.transfer_ref for t in imported if t.id in removed and t.transfer_ref}
        for t in all_rows.values():
            if t.id in removed: db.delete(t)
            elif t.id in preserve:
                t.source="transfer"; t.bank_import_id=None; t.import_key=None; t.raw_data=None; t.reconciled=False
            elif t.transfer_ref in removed_refs:
                t.transfer_ref=None; t.reconciled=False
        db.flush()
        for b in batches:
            # Retained older movements keep their transaction identity; only
            # the file receipt is released so a spanning file can be reread.
            for t in db.scalars(select(CashTransaction).where(CashTransaction.bank_import_id==b.id)).all(): t.bank_import_id=None
            db.flush(); db.delete(b)
        if account.last_statement_date and account.last_statement_date>=inicio:
            account.last_statement_date=None; account.last_statement_balance=None
        # Older resets no longer control the next opening balance.
        for r in db.scalars(select(BankImportReset).where(BankImportReset.account_id==account.id,BankImportReset.awaiting_opening.is_(True))).all():
            if r is not reset: r.awaiting_opening=False
        db.flush(); rid=reset.id; db.commit()
        request.session.pop("bank_reset_csrf",None)
        return RedirectResponse('/admin/financeiro/importar/reiniciar?account_id='+str(account_id)+'&inicio='+str(inicio)+'&msg='+quote(f'{len(removed)} importados removidos; {len(preserve)} contrapartidas preservadas. Backup #{rid}. Importe novamente a partir da data escolhida.'),303)
    except Exception as exc:
        db.rollback(); return reset_page(request,db,user,account_id,inicio,str(exc) if isinstance(exc,ValueError) else 'Não foi possível concluir a limpeza. Nenhuma alteração gravada.')


@router.get("/admin/financeiro/importar/reiniciar/{reset_id}/backup")
def bank_reset_backup(reset_id:int,request:Request,db:Session=Depends(get_db)):
    require_admin(request,db)
    reset=db.get(BankImportReset,reset_id)
    if not reset: raise HTTPException(404)
    return Response(reset.snapshot,media_type="application/json",headers={"Content-Disposition":f'attachment; filename="backup-financeiro-{reset.id}.json"',"Cache-Control":"no-store"})


@router.post("/admin/financeiro/importar", response_class=HTMLResponse)
async def bank_import_submit(request:Request, account_id:int=Form(...), statement:UploadFile=File(...), pdf_password:str=Form(""), mode:str=Form("import"), ofx_start:str=Form(""), ofx_opening:str=Form(""), ofx_closing:str=Form(""), accept_partial:str=Form(""), db:Session=Depends(get_db)):
    user=require_admin(request,db)
    content=await statement.read(12*1024*1024+1); file_hash=hashlib.sha256(content).hexdigest()
    # Serialize imports for the same financial account on PostgreSQL.
    locked=db.scalars(select(FinancialAccount).order_by(FinancialAccount.id).with_for_update()).all()
    account=next((a for a in locked if a.id==account_id),None)
    if not account or account.account_type!="bank": raise HTTPException(400,"Selecione uma conta bancária")
    if mode!="validate" and db.scalar(select(BankStatementImport).where(BankStatementImport.financial_account_id==account.id,BankStatementImport.file_hash==file_hash)):
        return RedirectResponse("/admin/financeiro/importar?msg=Este arquivo de extrato já foi importado. Nenhum lançamento foi duplicado",303)
    try:
        if len(content)>12*1024*1024: raise ValueError("Arquivo superior a 12 MB.")
        account_profile=profile_from_bank_name(account.bank_name or account.name)
        suffix=Path(statement.filename or "").suffix.lower()
        fmt="pdf" if account_profile=="sicoob" else "ofx"
        if suffix!="."+fmt: raise ValueError(f'Esta conta aceita somente {fmt.upper()}.')
        if account_profile not in {"c6","itau","nubank","sicoob"}: raise ValueError('Cadastre o nome do banco corretamente: C6 Bank, Itaú, Nubank ou Sicoob.')
        pdf_info=read_pdf(content,pdf_password) if fmt=="pdf" else read_ofx(content)
        file_profile=pdf_info["profile"]
        if account_profile!=file_profile: raise ValueError("Banco do arquivo não corresponde à conta selecionada. Confira o cadastro.")
        def account_digits(v): return re.sub(r"\D","",str(v or "")).lstrip("0")
        file_account=account_digits(pdf_info["account"])
        configured=account_digits(account.account_number)
        # Itaú OFX can concatenate agency and account (including check digit).
        if fmt=="ofx" and file_profile=="itau" and account.agency and not pdf_info.get("agency"):
            agency_prefix=account_digits(account.agency)
            if agency_prefix and file_account.startswith(agency_prefix) and account_digits(file_account[len(agency_prefix):])==configured:
                file_account=configured
        if not configured or configured!=file_account:
            raise ValueError("Número da conta do extrato não confere. Cadastre o número com o dígito em Contas.")
        if account.agency and pdf_info.get("agency") and account_digits(account.agency)!=account_digits(pdf_info["agency"]):
            raise ValueError("Agência/cooperativa do extrato não confere com o cadastro.")
        rows=pdf_info["rows"]; profile=file_profile
        credits=sum((r["signed_amount"] for r in rows if r["signed_amount"]>0),Decimal("0"))
        debits=-sum((r["signed_amount"] for r in rows if r["signed_amount"]<0),Decimal("0"))
        notice=""
        if pdf_info.get("partial"):
            notice=f' ATENÇÃO: Itaú: saldo diário confirmado até {pdf_info["last"]:%d/%m/%Y}, R$ {pdf_info["closing"]:.2f}; o LEDGERBAL de {pdf_info["reported_ledger_date"]:%d/%m/%Y} informa R$ {pdf_info["reported_ledger"]:.2f}. Diferença R$ {pdf_info["reported_ledger"]-pdf_info["closing"]:.2f}. Somente o trecho conferido poderá ser importado; confira os dias restantes. {pdf_info["ignored_balances"]} linhas de saldo não são lançamentos.'
        if pdf_info.get("needs_manual_balances"):
            if mode=="validate" and not any((ofx_start,ofx_opening,ofx_closing)):
                msg=f'C6: leitura estrutural sem gravação: {len(rows)} movimentos de {pdf_info["start"]:%d/%m/%Y} a {pdf_info["end"]:%d/%m/%Y}; entradas R$ {credits:.2f}; saídas R$ {debits:.2f}; movimento líquido R$ {credits-debits:.2f}. OFX não contém saldo contábil. Informe a data inicial exportada e os saldos anterior/final reais para validar. NÃO reinicie a conta antes da conferência.'
                db.rollback(); return render_bank_import(request,db,user,message=msg)
            pdf_info=confirm_manual_balances(pdf_info,ofx_start,ofx_opening,ofx_closing)
            notice=' C6: saldos fornecidos pelo administrador e conferidos aritmeticamente; não constam no OFX. Confira-os no aplicativo do banco.'
        if mode=="validate":
            source="informado manualmente" if pdf_info.get("manual_balance") else ("inferido" if fmt=="ofx" and profile!="itau" else "informado")
            msg=f'Validação sem gravação e sem comparar o histórico: {fmt.upper()} {BANK_PROFILE_LABELS[profile]}, {pdf_info["start"]:%d/%m/%Y} a {pdf_info["end"]:%d/%m/%Y}; {len(rows)} movimentos; entradas R$ {credits:.2f}; saídas R$ {debits:.2f}; saldo inicial ({source}) R$ {pdf_info["opening"]:.2f}; saldo de referência R$ {pdf_info["closing"]:.2f} em {pdf_info["last"]:%d/%m/%Y}.'+notice+' Compare com o extrato original antes de limpar. Esta validação não garante a conciliação com o histórico.'
            db.rollback(); return render_bank_import(request,db,user,message=msg)
        if mode not in {"preview","import"}: raise ValueError("Operação inválida.")
        if pdf_info.get("partial") and accept_partial!="1":
            raise ValueError(notice+' Marque a confirmação de importação parcial do Itaú para prosseguir.')
        reset=db.scalar(select(BankImportReset).where(BankImportReset.account_id==account.id,BankImportReset.awaiting_opening.is_(True)).order_by(BankImportReset.id.desc()).limit(1))
        if reset and pdf_info["start"]!=reset.start_date:
            raise ValueError(f'Primeira importação após limpeza deve começar em {reset.start_date:%d/%m/%Y}.')
        plan=plan_ofx_import(db,account,rows,pdf_info) if fmt=="ofx" else plan_statement_import(db,account,rows,pdf_info)
        synthetic_matches=plan_synthetic_matches(db,account,plan,pdf_info)
        date_changes=[(synthetic_matches[k].transaction_date,r["date"],abs(r["signed_amount"])) for r,k,dup in plan
            if not dup and k in synthetic_matches and synthetic_matches[k].transaction_date!=r["date"]]
        if date_changes:
            details="; ".join(f"R$ {v:.2f}: {old:%d/%m/%Y} → {new:%d/%m/%Y}" for old,new,v in date_changes[:10])
            notice+=f" Transferências provisórias identificadas com data contábil diferente ({len(date_changes)}): {details}. A data na conta de destino será a do extrato; a conta de origem será preservada."
        before=account_balance(db,account,pdf_info["start"]-timedelta(days=1))
        prior=db.scalar(select(func.count(CashTransaction.id)).where(CashTransaction.account_id==account.id,CashTransaction.transaction_date<pdf_info["start"])) or 0
        existing_count=db.scalar(select(func.count(CashTransaction.id)).where(CashTransaction.account_id==account.id)) or 0
        # Re-anchor only after explicit reset with no older movements, or on a
        # completely empty account with zero initial balance. Never rewrite history.
        anchor=(reset is not None and prior==0) or (existing_count==0 and Decimal(account.opening_balance or 0)==0)
        if not anchor and before!=pdf_info["opening"]:
            raise ValueError(f'Saldo anterior do sistema R$ {before:.2f} difere do saldo inicial inferido/informado no extrato R$ {pdf_info["opening"]:.2f}. Confira lançamentos anteriores e saldo inicial em Bancos e caixa.')
        if mode=="preview":
            projected=account_balance(db,account,pdf_info["last"])
            if anchor: projected+=pdf_info["opening"]-Decimal(account.opening_balance or 0)
            for item,key,duplicate in plan:
                if not duplicate and item["date"]<=pdf_info["last"] and key not in synthetic_matches:
                    projected+=item["signed_amount"]
            if projected!=pdf_info["closing"]:
                raise ValueError(f'Conferência: saldo projetado R$ {projected:.2f} difere do saldo contábil R$ {pdf_info["closing"]:.2f}. Nenhum lançamento gravado.')
            n=sum(not duplicate for _,_,duplicate in plan)
            msg=f"Conferência sem gravação: {len(rows)} movimentos; {n-len(synthetic_matches)} novos lançamentos; {len(synthetic_matches)} contrapartidas provisórias a conciliar; {len(rows)-n} já importados."
            if pdf_info:
                msg+=f" {fmt.upper()} {BANK_PROFILE_LABELS[file_profile]}: saldo projetado R$ {projected:.2f}; saldo inicial R$ {pdf_info['opening']:.2f}; saldo de referência em {pdf_info['last']:%d/%m/%Y}: R$ {pdf_info['closing']:.2f}."
                if pdf_info.get("pending_count"):
                    msg+=f" {pdf_info['pending_count']} movimento(s) com processamento posterior ao período (até {pdf_info['pending_until']:%d/%m/%Y}); serão registrados na data da transação. Saldo calculado até {pdf_info['end']:%d/%m/%Y}: R$ {pdf_info['projected_closing']:.2f}, provisório, sem confirmação contábil do banco."
            db.rollback()
            return render_bank_import(request,db,user,message=msg+notice+" Se estiver correto, selecione novamente o arquivo, repita as confirmações necessárias e clique em Importar.")
        groups_by_name={g.name:g for g in db.scalars(select(CashGroup)).all()}
        batch=BankStatementImport(
            financial_account_id=account.id,
            filename=statement.filename or "extrato",
            file_hash=file_hash,
            imported_by_user_id=user.id,
            rows_count=0,
            detected_bank=BANK_PROFILE_LABELS.get(profile, profile),
        )
        db.add(batch); db.flush()
        existing_tx_count=db.scalar(select(func.count(CashTransaction.id)).where(CashTransaction.account_id==account.id)) or 0
        imported=0; auto_classified=0; learned_count=0; duplicates=0; matched_transfers=0
        signed_sum=Decimal("0"); last_balance=None; last_balance_date=None
        for item,import_key,duplicate in plan:
            signed=Decimal(item["signed_amount"]); balance=item["balance"]
            if duplicate:
                duplicates += 1
                if balance is not None and (last_balance_date is None or item["date"]>=last_balance_date):
                    last_balance=balance; last_balance_date=item["date"]
                continue

            raw_payload={"profile":profile,"format":fmt,"fitid":item.get("fitid"),"identity":statement_identity(item),"tax_id":item.get("tax_id"),"row":item["raw"],"accounting_date":item.get("accounting_date")}

            if fmt=="ofx":
                raw_payload["checknum"]=item["checknum"]
            if pdf_info.get("manual_balance"):
                raw_payload["manual_balance_reference"]={"start":str(pdf_info["start"]),"opening":str(pdf_info["opening"]),"end":str(pdf_info["last"]),"closing":str(pdf_info["closing"])}
            # Se uma transferência foi criada manualmente pelo outro lado, concilia em vez de duplicar.
            synthetic=synthetic_matches.get(import_key)
            if synthetic:
                if synthetic.transaction_date!=item["date"]:
                    raw_payload["previous_provisional_date"]=str(synthetic.transaction_date)
                    synthetic.transaction_date=item["date"]
                synthetic.description=item["description"]
                synthetic.counterparty=item.get("counterparty")
                synthetic.document_number=item["document"]
                synthetic.source="bank_import"
                synthetic.bank_import_id=batch.id
                synthetic.import_key=import_key
                synthetic.reconciled=True
                raw_payload["rule"]="contrapartida_transferencia_manual"
                synthetic.raw_data=json.dumps(raw_payload,default=str,ensure_ascii=False)
                db.flush()
                matched_transfers += 1
                if balance is not None and (last_balance_date is None or item["date"]>=last_balance_date):
                    last_balance=balance; last_balance_date=item["date"]
                continue

            learned=learned_classification_for_item(db, account, item)
            cls=learned or classify_statement_item(profile,item)
            group=db.get(CashGroup,cls.get("group_id")) if cls.get("group_id") else groups_by_name.get(cls["group_name"])
            raw_payload["rule"]=cls["rule"]
            tx=CashTransaction(
                transaction_date=item["date"],
                description=item["description"],
                transaction_type=cls["transaction_type"],
                amount=abs(signed),
                account_id=account.id,
                group_id=group.id if group else None,
                counterparty=item.get("counterparty"),
                document_number=item["document"],
                source="bank_import",
                bank_import_id=batch.id,
                import_key=import_key,
                reconciled=bool(cls["reconciled"]),
                raw_data=json.dumps(raw_payload,default=str,ensure_ascii=False),
                created_by_user_id=user.id,
            )
            db.add(tx)
            imported+=1; signed_sum+=signed
            if learned:
                learned_count += 1
            if cls["reconciled"]:
                auto_classified+=1
            if balance is not None and (last_balance_date is None or item["date"]>=last_balance_date): last_balance=balance; last_balance_date=item["date"]
        db.flush()
        linked=link_pending_internal_transfers(db)
        batch.rows_count=imported + matched_transfers
        if pdf_info:
            last_balance=pdf_info["closing"]; last_balance_date=pdf_info["last"]
        if last_balance is not None:
            if not pdf_info.get("manual_balance") and (account.last_statement_date is None or last_balance_date>=account.last_statement_date):
                account.last_statement_balance=last_balance; account.last_statement_date=last_balance_date
            if anchor:
                account.opening_balance=pdf_info["opening"]
        difference=account_balance(db,account,last_balance_date)-last_balance if pdf_info else Decimal("0")
        if difference:
            raise ValueError(f'Saldo final do sistema R$ {last_balance+difference:.2f} não confere com o saldo contábil R$ {last_balance:.2f}. Nenhum lançamento gravado. Confira lançamentos manuais e transferências.')
        if reset: reset.awaiting_opening=False
        db.commit()
        profile_label=BANK_PROFILE_LABELS.get(profile,profile)
        msg=f"{imported} novos lançamentos importados ({profile_label})"
        if auto_classified:
            msg += f"; {auto_classified} classificados automaticamente"
        if learned_count:
            msg += f" ({learned_count} pela memória de classificação)"
        if duplicates:
            msg += f"; {duplicates} duplicado(s) ignorado(s)"
        if matched_transfers:
            msg += f"; {matched_transfers} contrapartida(s) de transferência conciliada(s)"
        if linked:
            msg += f"; {linked} transferência(s) entre contas vinculada(s)"
        if pdf_info and pdf_info.get("pending_count"):
            msg+=f"; {pdf_info['pending_count']} movimento(s) do arquivo com processamento posterior ao período. Último saldo contábil informado: {pdf_info['last']:%d/%m/%Y}, R$ {pdf_info['closing']:.2f}. Saldo calculado até {pdf_info['end']:%d/%m/%Y}: R$ {pdf_info['projected_closing']:.2f} (provisório; confira após o processamento)."
        if pdf_info and difference:
            msg+="; atenção: saldo registrado difere do saldo do extrato. Confira o saldo inicial e lançamentos anteriores; nenhum ajuste artificial foi criado."
        return RedirectResponse("/admin/financeiro/importar?"+urlencode({"msg":msg+notice}),303)
    except Exception as exc:
        db.rollback()
        return render_bank_import(request,db,user,error=(str(exc) if isinstance(exc,ValueError) else "Não foi possível concluir a importação. Nenhum lançamento foi gravado.") + (f" [Importador PDF V{PDF_IMPORT_VERSION}]" if locals().get("fmt")=="pdf" else " [Importador OFX V7.31]"))
