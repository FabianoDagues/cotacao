# V7.19 — OFX e reinicialização controlada de extratos

## Instalação
Base V7.18. Envie toda a pasta app do ZIP de atualização preservando os caminhos relativos. Inclui arquivos novos e alterados; não exige alteração de Dockerfile/requirements.txt. A tabela bank_import_resets é criada pelo startup do sistema. Não recrie o PostgreSQL. Confira "Importador bancário V7.19" na tela.

## Formatos
C6 Bank (336), Itaú (341), Nubank (260): apenas OFX de conta bancária BRL. Sicoob: apenas PDF original. Não importa XLS/XLSX para o financeiro nesta versão; importação de cadastro de produtos permanece igual. O OFX usa DTPOSTED (data registrada no arquivo pelo banco), FITID por conta, número de conta, código bancário e saldo contábil LEDGERBAL. Saldo inicial OFX inferido por saldo final menos movimento; o arquivo não comprova independentemente o saldo inicial. Arquivos com saldo fora do período, identificadores conflitantes, correções de transação ou conta incompatível são recusados. O importador não cria ajustes artificiais. A classificação por descrição existente é preservada; descrições diferentes podem precisar de nova classificação.

## Antes de limpar
1. Faça backup completo do PostgreSQL (independente do backup JSON desta função). Baixe os extratos originais de cada conta desde o dia 1 escolhido até o último dia disponível/confirmado.
2. Cadastre corretamente número da conta com dígito e agência. Use "Validar arquivo antes da limpeza" para testar leitura e formato de cada OFX/PDF; compare totais e saldo com o banco. Essa função não compara com o histórico e não grava.
3. Se os arquivos não forem aceitos, NÃO limpe os registros; envie amostras reais para ajuste. OFX dos bancos reais não foi disponibilizado para teste nesta versão.

## Limpeza e reimportação
Em Financeiro > Importar extrato > Reiniciar importações de uma conta, selecione banco e data inicial (por padrão dia 1 do mês atual; ajuste se necessário), confira quantidades. Digite REIMPORTAR, informe senha do administrador e confirme. Repita somente para as contas que deseja refazer. Não realize movimentos simultaneamente durante a manutenção.
A rotina remove movimentos importados da conta desde a data escolhida. Mantém registros manuais, caixa físico e transferências vinculadas; o lado importado de uma transferência vinculada fica pendente até a conciliação. Os recibos de arquivos atingidos são liberados para reimportação; os movimentos anteriores à data não são apagados. Mantém regras de classificação, produtos, cotações, baixas e categorias. A limpeza grava snapshot JSON com dados atingidos e metadados em nova tabela, acessível ao administrador. Baixe e guarde em local seguro. Não há restauração automática do JSON; para recuperação completa use backup do PostgreSQL ou assistência técnica.
Após a limpeza, o saldo fica provisório. Primeira importação deve começar na data escolhida. Saldo inicial poderá ser reancorado pelo extrato se não houver movimentos anteriores; se houver, é exigida concordância. Use Conferir sem gravar e depois Importar extrato. Divergências bloqueiam a gravação. Transferências preservadas só são conciliadas se houver uma correspondência única de data/valor/sinal; confira individualmente antes de aceitar. Movimentos manuais de banco não são apagados; se conflitam, precisam de revisão. Não limpe o caixa físico, pois não é reconstruído por OFX.

## Testes locais
OFX SGML/XML simulados dos três bancos, via rota de importação: validação, bloqueio do histórico legado, limpeza, download JSON, preservação caixa físico, conciliação de transferência, reimportação por FITID, saldo, banco/formato errado e conflito FITID. PDF Sicoob real anteriormente fornecido e cenário simulado de saldo anterior vários dias antes. Sem teste de OFX real nem PostgreSQL/Railway de produção. Sem alteração dos demais módulos.
