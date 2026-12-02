# V7.27 — Conciliação de PIX com data contábil diferente no Itaú

- O Itaú pode registrar PIX em dia posterior e informar a data original DD/MM na descrição. A importação reaproveita a contrapartida provisória vinculada em vez de criar outra. Exige mesmo valor e sentido, referência à data original no texto do PIX da própria empresa, diferença de até três dias, outra perna importada e correspondência única. Não associa por valor sozinho. Se houver ambiguidade, bloqueia. Se a data provisória preceder o período, solicita extrato mais abrangente.
- A data da entrada é atualizada conforme o extrato, com data provisória preservada nos metadados de auditoria. A saída original não é alterada. A conferência de saldo continua obrigatória. Prévia e importação usam o mesmo plano de correspondências.
- Teste SQLite local com OFX reais do Itaú de 01/11 a 29/11 e 01/11 a 01/12 e contrapartida pendente simulada com valor e data da transferência real do C6: 373 anteriores, 43 novos, 1 contrapartida reaproveitada, saldo final -9334,42. Prévia sem gravação, reimportação idempotente, ausência de evidência e ambiguidade testadas. Não houve acesso à base de produção.

## Instalação
Extraia em pasta nova, envie na raiz do GitHub (branch main) sem criar app/app. Arquivos de código alterados: app/finance.py, app/bank_pdf.py, app/templates/base.html. Não altere o banco, Dockerfile ou requirements.txt. Confira Versão V7.27 no menu e Importador bancário V7.27 na tela.

## Uso
Selecione Itaú e o novo OFX. Clique em Conferir sem gravar. Se o histórico for igual ao simulado, deverá reconhecer 373 movimentos, 43 novos e uma contrapartida. Confira a data e o saldo. Reenvie o arquivo e clique em Importar extrato. Não apague movimentos nem reinicie a conta. Se ainda divergir, confira os registros pendentes e manuais no fluxo de caixa antes de qualquer alteração.
