# V7.26 — OFX C6 com FITIDs regenerados

- Corrige sobreposição OFX C6: reserva primeiro FITIDs exatos, depois compara a referência original do documento, data, valor com sinal e identidade original gravada na importação. Exige correspondência única e não altera o lançamento existente, seu identificador, classificação ou vínculo de transferência.
- Se faltar um movimento anterior no intervalo, houver referência ambígua ou dados divergentes, bloqueia a importação. Itaú e Nubank permanecem com FITID; Sicoob permanece com PDF.
- Não altera esquema do banco ou dependências. Não reinicie importações para corrigir este erro.
- Teste local com os dois OFX reais: 1.050 anteriores, 96 adicionais (55 em 30/11 e 41 em 01/12), 1.146 no total. Terceira exportação simulada com FITIDs diferentes: 1.146 reconhecidos. Saldos de teste simulados, pois o OFX C6 não informa saldo. Produção não testada.

## Instalar
Extraia em pasta nova. Faça upload do conteúdo na RAIZ do repositório cotacao, branch main. Não entre na pasta app antes de enviar a pasta app. Se preferir enviar arquivos individualmente, substitua app/finance.py, app/bank_pdf.py, app/templates/base.html e app/templates/bank_import.html nos seus respectivos diretórios. Verifique no GitHub e no Railway o último commit. No sistema, confira Versão V7.26 no menu e Importador bancário V7.26 na tela de importação.

## Importar
Selecione C6, o novo OFX e a data inicial exportada 01/11/2026; informe os saldos reais de 31/10 e no horário final da exportação de 01/12. Clique em Conferir sem gravar. Se o histórico real contiver os mesmos 1.050 movimentos, a previsão é 96 novos e 1.050 reconhecidos. Se divergir, não confirme antes de conferir. Não há necessidade de apagar lançamentos ou limpar PostgreSQL.
