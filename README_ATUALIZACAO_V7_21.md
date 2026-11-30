# V7.21 — Transferências sem duplicidade

Ao converter um lançamento em transferência, escolha a outra conta e uma opção:
- Somente conciliar / aguardar extrato: não cria contrapartida; mantém o lançamento como transferência pendente. Na próxima importação, vincula automaticamente somente quando há uma contrapartida única na conta escolhida, com valor, sinal oposto e data iguais. Caso contrário, use Conciliar para escolher o lançamento existente.
- Criar lançamento: indicado para caixa físico; se for banco, fica pendente até a importação. Bloqueia a criação se já houver candidato de mesmo valor e sentido dentro de 3 dias.
- Vincular lançamento existente: permite selecionar um movimento não vinculado de valor e sentido correspondentes, até 3 dias antes/depois. Para bancos, é necessário que o movimento esteja importado.

Enquanto apenas um lado existir, o saldo consolidado pode ficar temporariamente diferente. Transferências não entram em receitas/despesas. As transferências antigas de dois lados continuam funcionando como antes, sem alteração retroativa de dados. Não marque um movimento bancário como conciliado sem conferir o extrato.

Atualização a partir da V7.20: envie todos os arquivos da pasta app deste ZIP ao mesmo caminho no GitHub. A coluna opcional transfer_other_account_id é adicionada automaticamente no startup, sem apagar lançamentos. Não modifique requirements.txt nem Dockerfile. Faça backup do PostgreSQL antes do deploy. A tela de importação exibirá V7.21 (regras de leitura OFX e PDF preservadas).

Testes locais SQLite: migração com linha existente, tela e retorno filtrado, aguardar sem criar, prévia e importação OFX de teste, reimportação, vinculação com data diferente, caixa físico, proteção contra candidatos ambíguos. Não testado no Railway de produção.
