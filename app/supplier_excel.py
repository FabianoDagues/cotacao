"""Planilha individual de proposta; sem dados de concorrentes."""
import io
from zipfile import ZipFile
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
from .quote_pricing import validate_quote_price

HEADERS = ['ID item','Código','Produto','Quantidade solicitada','Unidade base','Tipo de embalagem','Unidades por embalagem','Preço por UNIDADE BASE','Observação','Preço anterior por unidade (consulta)']

def literal(cell, value):
    cell.value = str(value or '')
    cell.data_type = 's'

def export_supplier(quote, supplier, responses):
    wb = Workbook(); ws = wb.active; ws.title = 'Cotação'
    meta = wb.create_sheet('Identificação'); meta.append(['ONLINE-V742', quote.id, supplier.id]); meta.append(['Cotação', quote.title]); meta.append(['Fornecedor', supplier.company_name or supplier.name]); meta.append(['Prazo', quote.deadline.strftime('%d/%m/%Y %H:%M')]); meta.append(['Instruções', 'Preencha somente F até I. Informe sempre o preço por unidade base (coluna E), nunca por caixa. Para venda na unidade base, informe a própria unidade e fator 1. Deixe H vazio para não alterar o item. A coluna J mostra o preço anterior apenas para consulta.'])
    literal(meta['B2'], quote.title); literal(meta['B3'], supplier.company_name or supplier.name)
    meta.column_dimensions['A'].width=22; meta.column_dimensions['B'].width=110; meta['B5'].alignment=Alignment(wrap_text=True); meta.row_dimensions[5].height=60
    ws.append(HEADERS)
    for item in sorted(quote.items,key=lambda i:i.id):
        r=responses.get(item.id)
        ws.append([item.id, None, None, float(item.requested_qty), None, None, None, None, None])
        n=ws.max_row
        for col,val in [(2,item.code),(3,item.description),(5,item.base_unit),(6,r.offered_unit if r else item.base_unit),(9,r.notes if r else '')]: literal(ws.cell(n,col),val)
        ws.cell(n,7,float(r.base_units_per_offered_unit) if r else 1)
        # Existing price is left blank: never round or overwrite a historical offer on reimport.
        ws.cell(n,8).number_format='0.0000'
        if r and r.normalized_price is not None: ws.cell(n,10,float(r.normalized_price)).number_format='0.000000'
        for col in range(6,10): ws.cell(n,col).fill=PatternFill('solid',fgColor='E8F4FF')
    for c in ws[1]: c.fill=PatternFill('solid',fgColor='24476A'); c.font=Font(color='FFFFFF',bold=True); c.alignment=Alignment(wrap_text=True)
    ws.row_dimensions[1].height=32
    for i,w in enumerate([12,23,48,20,16,22,24,27,45,30],1): ws.column_dimensions[get_column_letter(i)].width=w
    ws.column_dimensions['A'].hidden=True; ws.freeze_panes='F2'; ws.auto_filter.ref=ws.dimensions
    dv=DataValidation(type='decimal',operator='greaterThanOrEqual',formula1=0,allow_blank=True); dv.showErrorMessage=True; dv.error='Informe um preço não negativo.'; ws.add_data_validation(dv); dv.add(f'H2:H{max(2,ws.max_row)}')
    out=io.BytesIO(); wb.save(out); out.seek(0); return out

def read_supplier(raw, quote, supplier_id, parse_decimal):
    with ZipFile(io.BytesIO(raw)) as archive:
        if sum(i.file_size for i in archive.infolist()) > 50 * 1024 * 1024:
            raise ValueError('Planilha descompactada excede o limite de 50 MB.')
    wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
    try:
        if list(next(wb['Identificação'].values))[:3] != ['ONLINE-V742',quote.id,supplier_id]: raise ValueError('Planilha pertence a outra cotação ou fornecedor.')
        rows=iter(wb['Cotação'].iter_rows(min_col=1,max_col=10)); header=next(rows)
        if [c.value for c in header]!=HEADERS: raise ValueError('Cabeçalho alterado. Utilize o modelo exportado.')
        items={i.id:i for i in quote.items}; seen=set(); results=[]
        for n,cells in enumerate(rows,2):
            vals=[c.value for c in cells]
            if all(v is None for v in vals): continue
            if any(c.data_type=='f' for c in cells): raise ValueError(f'Linha {n}: fórmulas não são aceitas; informe valores.')
            ident,code,desc,qty,base,unit,factor,price,notes,previous=vals
            item=items.get(ident)
            if not item or ident in seen: raise ValueError(f'Linha {n}: item inválido ou repetido.')
            seen.add(ident)
            if (str(code or '')!=str(item.code or '') or desc!=item.description or base!=item.base_unit or parse_decimal(qty)!=item.requested_qty): raise ValueError(f'Linha {n}: dados do produto alterados; exporte novamente.')
            if price is None or str(price).strip()=='': continue
            unit=str(unit or '').strip().upper(); f=parse_decimal(factor); mode='base' if unit==item.base_unit.upper() else 'package'
            if mode=='base' and f!=1: raise ValueError(f'Linha {n}: unidade base exige fator 1.')
            form={f'{k}_{ident}':v for k,v in dict(sale=mode,basis='base',unit=unit,factor=str(f),price=str(price)).items()}
            try: u,f,p=validate_quote_price(form,item,parse_decimal)
            except ValueError as e: raise ValueError(f'Linha {n}: {e}') from e
            results.append((ident,u,f,p,str(notes or '').strip() or None))
        if not results: raise ValueError('Nenhum preço preenchido.')
        return results
    finally: wb.close()
