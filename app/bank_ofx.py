"""Read a single BRL bank-account OFX statement (SGML 1.x or XML 2.x)."""
import re
import html
from datetime import datetime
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
    ledger=block(stmt,'LEDGERBAL'); last=dt(field(ledger,'DTASOF')); closing=amount(field(ledger,'BALAMT'))
    if not start<=last<=end:
        raise ValueError('OFX: saldo contábil fora do período exportado. Exporte até a data do saldo contábil para conferir com segurança.')
    rows=[]; seen=set()
    transactions=blocks(listing,'STMTTRN')
    if len(transactions)!=len(re.findall(r'<STMTTRN\s*>',listing,re.I)):
        raise ValueError('OFX: lançamento incompleto.')
    for tx in transactions:
        fitid=field(tx,'FITID')
        if len(fitid)>255 or fitid in seen: raise ValueError('OFX: identificador FITID repetido ou inválido no arquivo.')
        seen.add(fitid)
        d=dt(field(tx,'DTPOSTED')); signed=amount(field(tx,'TRNAMT'))
        if not start<=d<=last: raise ValueError(f'OFX: movimento de {d:%d/%m/%Y} fora do período confirmado pelo saldo.')
        if signed==0: raise ValueError('OFX: lançamento de valor zero. Confira o arquivo.')
        kind=field(tx,'TRNTYPE'); memo=field(tx,'MEMO',False); name=field(tx,'NAME',False)
        desc=memo or name or kind
        if len(desc)>255 or len(name)>180: raise ValueError('OFX: descrição ou favorecido muito longo.')
        doc=field(tx,'CHECKNUM',False) or field(tx,'REFNUM',False) or None
        if len(doc or '')>120: raise ValueError('OFX: documento muito longo.')
        rows.append(dict(date=d,signed_amount=signed,description=desc,counterparty=name if name and name!=desc else None,document=doc,tax_id=None,balance=None,fitid=fitid,raw=['OFX',str(d),fitid,kind,name,memo,str(signed),doc]))
    opening=closing-sum((r['signed_amount'] for r in rows),Decimal('0'))
    return dict(profile=profile,rows=rows,account=account,agency=agency,opening=opening,closing=closing,last=last,start=start,end=end,format='ofx')
