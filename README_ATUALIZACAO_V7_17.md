# Sistema de Cotação V7.17 — extrato C6 com processamento posterior

Base: V7.16. Substitua os três arquivos `app/bank_pdf.py`, `app/finance.py` e `app/templates/bank_import.html` nos mesmos caminhos do repositório GitHub. Aguarde o deploy normal do Railway. Não há alteração de esquema de banco, dependências ou Dockerfile. Faça backup do banco antes de atualizar.

## Regra
- A data do lançamento no fluxo continua sendo a data da transação, dentro do período exportado. A data de processamento continua guardada no JSON do lançamento. Aceita até sete dias posteriores à transação (inclusive mudança de mês/ano).
- Os totais de entradas/saídas do PDF são conferidos integralmente. Os saldos contábeis impressos são conferidos usando as datas de processamento. Se houver movimentos no final do período ainda sem saldo contábil, a exceção só é aceita quando todos os movimentos dessa parte são posteriores ao último dia com saldo contábil e têm processamento após o fim do período. É necessário haver ao menos um saldo contábil confirmado com movimentos reconhecidos. Se necessário, exporte incluindo um dia anterior processado.
- Os movimentos dessa parte são registrados pela data da transação, mas o saldo ao final do período é calculado e informado como provisório. O campo de último saldo informado pelo banco continua com o último saldo contábil impresso, não o saldo provisório nem o saldo da data de exportação fora do período.
- A conferência de duplicidades, os bloqueios por banco/conta e as classificações anteriores permanecem. Se a posição no banco de dados divergir do saldo confirmado, o aviso existente permanece; nenhum ajuste artificial é criado. A conferência sem gravar deve ser usada antes da importação definitiva.
- Após processamento, importe um novo extrato que inclua as datas das transações e os saldos contábeis posteriores, para confirmar o saldo atualizado.

## Testes locais
PDF de 24 a 28/11: 209 movimentos, entradas R$ 6.899,09, saídas R$ 7.031,16; saldo inicial inferido R$ 132,07; último saldo contábil 27/11 R$ 1.054,69; saldo calculado 28/11 R$ 0,00, 37 movimentos com processamento em 30/11. O saldo de exportação de 29/11 não é saldo do fechamento de 28/11.
Em SQLite local, importados os PDFs de 24 e 25/11: 81 movimentos. Prévia sem gravação; importação do PDF maior: 128 novos, 81 ignorados. Reimportação idêntica: 0 novos. Testada a recusa de totais e saldos alterados e datas incompatíveis. Testada a leitura dos seis extratos anteriores disponíveis de C6, Itaú e Sicoob; simulado fechamento posterior e virada de ano. Sem acesso ao PostgreSQL de produção. Nenhum extrato ou senha incluído nos ZIPs.
