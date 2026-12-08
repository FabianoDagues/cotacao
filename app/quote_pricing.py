"""Validação explícita de preço da cotação, sem alterar o modelo persistido."""
from decimal import Decimal, InvalidOperation


def validate_quote_price(form, item, parse_decimal):
    i = item.id
    def get(name):
        return str(form.get(f'{name}_{i}') or '').strip()
    try:
        mode = get('sale')
        basis = get('basis')
        price = parse_decimal(get('price'))
        if not price.is_finite() or price < 0 or price != price.quantize(Decimal('0.0001')):
            raise ValueError('Informe um preço válido com até 4 casas decimais.')
        if mode == 'base':
            unit, factor = item.base_unit, Decimal(1)
            if basis != 'base':
                raise ValueError('Selecione preço por unidade-base.')
        elif mode == 'package':
            unit = get('unit').upper()
            factor = parse_decimal(get('factor'))
            if not unit or len(unit) > 40 or unit == item.base_unit.upper() or not factor.is_finite() or factor <= 0 or factor >= Decimal('100000000') or factor != factor.quantize(Decimal('0.000001')):
                raise ValueError('Informe a embalagem e a quantidade de unidades-base por embalagem.')
            if basis == 'base':
                price *= factor
            elif basis != 'package':
                raise ValueError('Escolha se o preço informado é por unidade-base ou embalagem.')
        else:
            raise ValueError('Escolha como o produto é vendido.')
        if price >= Decimal('10000000000') or price != price.quantize(Decimal('0.0001')):
            raise ValueError('Preço da embalagem fora do limite ou com mais de 4 casas decimais.')
        return unit, factor, price
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f'{item.description}: {exc}') from exc
