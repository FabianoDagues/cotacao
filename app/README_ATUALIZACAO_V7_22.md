# V7.22 — Filtros e retorno da consulta do fluxo de caixa

Base: V7.21. Sem migração do PostgreSQL e sem alteração dos importadores.

- Status: Todos, Conciliados, Pendentes (inclui aguardando contrapartida) e Aguardando contrapartida.
- Os filtros de período, conta, categoria, tipo e status são propagados por URL de retorno local, inclusive para criar, editar, classificar, excluir, conciliar ou converter transferências e Salvar e novo. Voltar/Cancelar preservam o contexto. Limpar reinicia os filtros. Atalhos de período conservam os demais combos.
- Impressão respeita status; custos gerenciais não sujeitos à conciliação ficam ocultos quando há filtro de status.
- Totais de movimentação referem-se à seleção; saldo real do período e saldo acumulado consideram também os lançamentos ocultos pelo filtro.
- Busca instantânea na grade permanece um recurso visual separado, não um filtro do servidor.

## Atualização
Extraia o ZIP em pasta nova e substitua os arquivos preservando os caminhos. Confirme o deploy e a identificação V7.22 no título do Fluxo de caixa. Não é necessário modificar requirements.txt ou Dockerfile nem apagar dados.

Arquivos: app/finance.py, app/templates/cashflow.html, app/templates/cash_transaction_form.html, app/templates/cashflow_print.html, app/templates/base.html, app/static/style.css.

Validação local: rotas HTTP reais com banco SQLite de teste, status inclusive transferência com contrapartida fora da conta filtrada, filtros combinados, impressão, classificação, edição, criação, Salvar e novo, transferência, exclusão, saldo real e filtros vazios. Deploy em produção não testado.
