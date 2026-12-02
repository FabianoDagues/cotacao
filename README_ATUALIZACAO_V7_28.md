# V7.28 — Empréstimos concedidos e devoluções

Atualização sobre V7.27. Faça backup do PostgreSQL antes do deploy. Não apague o banco, contas ou lançamentos. Envie os arquivos na raiz do repositório (onde estão Dockerfile e app/), evitando app/app. As duas novas tabelas são criadas no startup por Base.metadata.create_all. Não é necessário alterar requirements.txt ou Dockerfile.

## Uso
- Fluxo de caixa: numa saída existente, clique em **Empréstimo**, informe quem recebeu o valor e salve. O sistema mantém a saída original, sua data, valor, conta, documento, identificador bancário e origem. Não cria contrapartida.
- Em **Financeiro → Empréstimos**, consulte os saldos em aberto, parciais e liquidados. Vincule uma entrada existente pela conta, data, descrição e valor. Para conta bancária, a entrada precisa ter sido importada do extrato; para caixa, pode ser manual. Também pode começar pela ação **Devolução** na entrada.
- Informe a parte do principal devolvido. O valor excedente da entrada é tratado como juros recebidos e integra as receitas financeiras, com categoria própria. O principal não entra nas receitas/despesas. Não há cálculo automático de juros, vencimentos, empréstimos tomados ou reconhecimento contábil por competência.
- Para caixa físico, se o recebimento ainda não estiver lançado, informe conta, data real, valor total e parte do principal. Se já estiver lançado, vincule o movimento existente. A criação de entrada de banco não é permitida nesta rotina.
- Os saldos financeiros refletem os movimentos reais. O saldo a receber é exibido separadamente, não integra o saldo disponível. O status de conciliação de um movimento é distinto do status de liquidação do empréstimo.
- O botão Voltar ao fluxo de caixa mantém os filtros. O tipo Empréstimos/devoluções e os relatórios de impressão foram adicionados; os totais por conta incluem todos os movimentos. O resumo diário agrega o principal aos movimentos não operacionais e os juros à receita.
- Desvincular uma devolução preserva o lançamento financeiro e restaura a classificação anterior. Cancelar um empréstimo exige desvincular todas as devoluções antes; a saída original é preservada. A exclusão/edição direta de movimentos vinculados e a reinicialização de extratos com vínculos são bloqueadas para proteger o histórico.

## Exemplo de validação local
Saída C6 de 1.296,64 em 28/11; entrada Itaú de 1.161,00 em 30/11 (vinculada); entrada física de 135,64 (data real informada). Principal em aberto: 0,00. Três movimentos, receita e despesa do principal iguais a zero. Se o valor em dinheiro for diferente, informe o valor realmente recebido.

## Testes
TestClient/FastAPI e SQLite temporário: criação, devolução parcial e integral, reaproveitamento de banco e caixa, duplicidade, limite do principal, saldos, reconhecimento de OFX já importado (registros simulados), filtros e impressão, guarda de exclusão, reinicialização e desvinculação, juros recebidos. Templates compilados. Não testado no PostgreSQL de produção nem visualmente em navegador. Nenhum dado bancário real incluído nos arquivos da atualização.
