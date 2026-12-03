"""Read a single BRL bank-account OFX statement (SGML 1.x or XML 2.x)."""
import re
import html
from datetime import datetime, timedelta
import unicodedata
from decimal import Decimal, InvalidOperation

BANK_CODES={"336":"c6", "341":"itau", "260":"nubank"}


def blocks(text, tag):
    return re.findall(r'<'+tag+r'\s*>\s*(.*?)</'+tag+r'\s*>',text,re.I|re.S)


def block(text, tag):
    values=blocks(text,tag)
    if len(values)!=1:
        raise ValueError(f'OFX: seção {tag} ausente ou repetida.')
    return values[0]


def field(text,tag,required=True):
    values=re.findall(r'<'+tag+r'\s*>([^<]*)',text,re.I)
    if len(values)>1 or (required and not values):
        raise ValueError(f'OFX: campo {tag} ausente ou repetido.')
    result=html.unescape(values[0].strip()) if values else ''
    if required and not result:
        raise ValueError(f'OFX: campo {tag} vazio.')
    return result


def dt(value):
    if not re.fullmatch(r'\d{8}(?:\d{6}(?:\.\d+)?(?:\[[^\]\r\n]+\])?)?',value):
        raise ValueError('OFX: data inválida.')
    return datetime.strptime(value[:8],'%Y%m%d').date()


def amount(value):
    if not re.fullmatch(r'[+-]?\d{1,14}(?:\.\d{1,2})?',value):
        raise ValueError('OFX: valor monetário inválido (esperado decimal com ponto).')
    try: return Decimal(value).quantize(Decimal('0.01'))
    except InvalidOperation: raise ValueError('OFX: valor monetário inválido.') from None


def read_ofx(content):
    if not content or len(content)>12*1024*1024: raise ValueError('OFX vazio ou superior a 12 MB.')
    text=None
    for enc in ('utf-8-sig','cp1252','latin-1'):
        try: text=content.decode(enc); break
        except UnicodeDecodeError: pass
    if not text or '\x00' in text or re.search(r'<!\s*(?:DOCTYPE|ENTITY)',text,re.I):
        raise ValueError('OFX inválido ou com estrutura não permitida.')
    root=block(text,'OFX')
    if re.search(r'<(?:CCSTMTRS|INVSTMTRS|CORRECTFITID|CORRECTACTION|REVERSALFITID)\s*>',root,re.I):
        raise ValueError('OFX de cartão/investimentos ou com correção de transação não suportada. Confira com o banco.')
    stmt=block(root,'STMTRS')
    if field(stmt,'CURDEF').upper()!='BRL': raise ValueError('Somente contas em reais (BRL) são aceitas.')
    acc=block(stmt,'BANKACCTFROM')
    bank=field(acc,'BANKID')
    if not bank.isdigit() or str(int(bank)) not in BANK_CODES: raise ValueError('OFX: código do banco não reconhecido. Confira o arquivo original.')
    profile=BANK_CODES[str(int(bank))]
    account=field(acc,'ACCTID'); agency=field(acc,'BRANCHID',False)
    if not re.fullmatch(r'[\d.\- /]+',account) or (agency and not re.fullmatch(r'[\d.\- /]+',agency)):
        raise ValueError('OFX: número da conta/agência inválido.')
    listing=block(stmt,'BANKTRANLIST')
    start,end=dt(field(listing,'DTSTART')),dt(field(listing,'DTEND'))
    if start>end: raise ValueError('OFX: período inválido.')
    ledger_list=blocks(stmt,'LEDGERBAL')
    if len(ledger_list)>1 or len(ledger_list)!=len(re.findall(r'<LEDGERBAL\s*>',stmt,re.I)):
        raise ValueError('OFX: seção LEDGERBAL repetida ou incompleta.')
    if not ledger_list and profile!='c6': raise ValueError('OFX: saldo contábil ausente.')
    last=dt(field(ledger_list[0],'DTASOF')) if ledger_list else end
    closing=amount(field(ledger_list[0],'BALAMT')) if ledger_list else None
    if not start<=last<=end: raise ValueError('OFX: saldo contábil fora do período exportado.')
    rows=[]; seen=set(); daily={}; opening_reported=None; ignored=0
    transactions=blocks(listing,'STMTTRN')
    if len(transactions)!=len(re.findall(r'<STMTTRN\s*>',listing,re.I)):
        raise ValueError('OFX: lançamento incompleto.')
    for tx in transactions:
        fitid=field(tx,'FITID',False)
        d=dt(field(tx,'DTPOSTED')); signed=amount(field(tx,'TRNAMT'))
        kind=field(tx,'TRNTYPE'); memo=field(tx,'MEMO',False); name=field(tx,'NAME',False)
        desc=memo or name or kind
        normalized=' '.join(''.join(c for c in unicodedata.normalize('NFKD',desc) if not unicodedata.combining(c)).upper().split())
        if profile=='itau' and normalized in {'SALDO ANTERIOR','SALDO TOTAL DISPONIVEL DIA'}:
            if normalized=='SALDO ANTERIOR':
                if opening_reported is not None or d!=start-timedelta(days=1): raise ValueError('OFX Itaú: saldo anterior fora da data esperada ou repetido.')
                opening_reported=signed
            else:
                if not start<=d<=last or d in daily: raise ValueError('OFX Itaú: saldo diário fora do período ou repetido.')
                daily[d]=signed
            ignored+=1; continue
        if not (profile=='c6' and not ledger_list and start==end) and not start<=d<=last:
            raise ValueError(f'OFX: movimento de {d:%d/%m/%Y} fora do período confirmado pelo saldo.')
        if d>last: raise ValueError('OFX: movimento posterior à data final.')
        if signed==0: raise ValueError('OFX: lançamento de valor zero. Confira o arquivo.')
        if (kind.upper()=='CREDIT' and signed<0) or (kind.upper()=='DEBIT' and signed>0): raise ValueError('OFX: natureza e sinal do lançamento não conferem.')
        if len(desc)>255 or len(name)>180: raise ValueError('OFX: descrição ou favorecido muito longo.')
        doc=field(tx,'CHECKNUM',False)
        if not doc or len(doc)>120:
            raise ValueError(f'OFX: CHECKNUM ausente ou inválido em {d:%d/%m/%Y}. Nada gravado.')
        if doc in seen:
            raise ValueError(f'OFX: CHECKNUM repetido no arquivo ({doc}). Nada gravado. Confira os movimentos.')
        seen.add(doc)
        rows.append(dict(date=d,signed_amount=signed,description=desc,counterparty=name if name and name!=desc else None,document=doc,tax_id=None,balance=None,fitid=fitid,checknum=doc,raw=['OFX',str(d),fitid,kind,name,memo,str(signed),doc]))
    if not rows: raise ValueError('OFX sem movimentos válidos.')
    net=sum((r['signed_amount'] for r in rows),Decimal('0'))
    info=dict(profile=profile,rows=rows,account=account,agency=agency,closing=closing,last=last,start=start,end=end,format='ofx',ignored_balances=ignored)
    if not ledger_list:
        # C6 exports can place the export timestamp in both DTSTART and DTEND.
        # Never infer the opening balance from zero or invent a bank balance.
        info.update(start=min(r['date'] for r in rows) if start==end else start, opening=None, needs_manual_balances=True, header_start=start)
        return info
    if daily:
        if opening_reported is None: raise ValueError('OFX Itaú: saldo anterior não informado.')
        running=opening_reported
        for d in sorted({r['date'] for r in rows}|set(daily)):
            running+=sum((r['signed_amount'] for r in rows if r['date']==d),Decimal('0'))
            if d in daily and running!=daily[d]: raise ValueError(f'OFX Itaú: saldo diário não confere em {d:%d/%m/%Y}.')
        last_daily=max(daily)
        if opening_reported+net!=closing:
            if last_daily>=last or any(r['date']>last_daily for r in rows) or running!=daily[last_daily]:
                raise ValueError('OFX Itaú: saldo contábil diverge dos movimentos; não há trecho final seguro.')
            # Only the interval covered by the reconciled daily balances is usable.
            info.update(partial=True, reported_ledger=closing, reported_ledger_date=last, requested_end=end, closing=daily[last_daily], last=last_daily, end=last_daily)
        info['opening']=opening_reported
    else:
        info['opening']=closing-net
        if opening_reported is not None and info['opening']!=opening_reported: raise ValueError('OFX: saldo anterior não confere.')
    return info


def confirm_manual_balances(info, start_text, opening_text, closing_text):
    if not info.get('needs_manual_balances'): return info
    if not start_text or not opening_text or not closing_text:
        raise ValueError('C6: OFX sem saldo contábil. Informe a data inicial exportada, o saldo anterior e o saldo final real do banco no formulário. Não use limite de crédito.')
    try: start=datetime.strptime(start_text,'%Y-%m-%d').date()
    except ValueError: raise ValueError('C6: data inicial inválida.') from None
    if start>info['start'] or start>info['end'] or (info['header_start']!=info['end'] and start!=info['header_start']):
        raise ValueError('C6: data inicial informada não corresponde ao arquivo.')
    def manual_money(v):
        v=v.strip()
        if re.fullmatch(r'[+-]?\d+(?:,\d{1,2})?',v): v=v.replace(',','.')
        elif re.fullmatch(r'[+-]?\d{1,3}(?:\.\d{3})+,\d{2}',v): v=v.replace('.','').replace(',','.')
        return amount(v)
    opening,closing=manual_money(opening_text),manual_money(closing_text)
    net=sum((r['signed_amount'] for r in info['rows']),Decimal('0'))
    if opening+net!=closing:
        raise ValueError(f'C6: saldo anterior + movimentos = R$ {opening+net:.2f}, diferente do saldo final informado R$ {closing:.2f}. Nada gravado.')
    return dict(info,start=start,opening=opening,closing=closing,manual_balance=True)
