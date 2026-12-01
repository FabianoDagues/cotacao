# V7.18 — Importador de extratos PDF
Base: V7.17. Substitua os arquivos nos respectivos caminhos do GitHub (não crie app/app). Aguarde o deploy e abra /admin/financeiro/importar. A tela precisa mostrar **Importador PDF V7.18** (versão fornecida pelo Python em execução).

- Mantida a data da transação para o C6, com processamento até sete dias depois. As verificações de totais, saldos, conta e duplicidade continuam ativas.
- Mensagens de datas agora mostram o campo, a data e o intervalo permitido. A mensagem anterior genérica pode indicar um deploy antigo. Não foi possível verificar o Railway de produção.
- Seções mensais do C6 são verificadas individualmente; não se usa apenas o primeiro mês como período total. Teste sintético de dois meses aprovado.
- PDF real de 24–28/11/2026: 209 movimentos, 37 com processamento posterior, saldo calculado provisório R$ 0,00, saldo confirmado de 27/11 R$ 1.054,69. Teste local via rotas HTTP: 81 já importados, 128 novos, reimportação bloqueada; prévia não grava. Outros seis extratos disponíveis passaram na leitura.
- Nenhuma migração ou dependência nova. Não exclua lançamentos nem recrie o banco. Faça backup do banco antes de atualizar. Caso ainda apareça erro, envie captura da mensagem com a versão visível e o PDF exato utilizado.
