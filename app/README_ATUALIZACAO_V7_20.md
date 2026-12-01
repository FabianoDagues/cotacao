# V7.20 — OFX reais C6, Itaú e Nubank

Atualização sobre V7.19. Substituir os quatro arquivos em app mantendo os caminhos. Não há alteração de dependências ou esquema de banco. A tela indica Importador bancário V7.20. Sicoob continua PDF.

- C6: OFX sem LEDGERBAL e DTSTART/DTEND iguais à data da exportação. Leitura estrutural mostra movimentos e totais. Para conferir e gravar, informar a data inicial realmente selecionada, saldo anterior e saldo final real do banco na exportação, sem limite de crédito. Ambos precisam corresponder ao movimento líquido. Não se grava o saldo manual como se tivesse vindo do arquivo. Os valores manuais ficam na auditoria dos novos movimentos.
- Itaú: exclui linhas exatas SALDO ANTERIOR e SALDO TOTAL DISPONÍVEL DIA da lista de lançamentos, confere os saldos diários. Se o saldo posterior divergir, só admite o trecho com saldo diário confirmado e mediante confirmação explícita. Agência concatenada com conta é reconhecida se corresponder ao cadastro. FITID repetido com identidade divergente é bloqueado.
- Nubank: mantém conferência de saldo contábil e FITID.
- Não apagar o histórico antes de validar arquivos e saldos reais e fazer backup do PostgreSQL. Para Itaú, conferir especialmente os dias posteriores ao último saldo diário confirmado. Para C6, o OFX não permite comprovar sozinho a completude nem o saldo.
- Testes locais por HTTP/SQLite com os três arquivos reais: leitura, prévia, gravação e reenvio idêntico; C6 com saldos simulados (não são os saldos reais), divergência de um centavo recusada; Itaú parcial com confirmação; Nubank saldo zero. Sem teste no Railway de produção.
- Os arquivos bancários, credenciais e bancos de teste não fazem parte do pacote.
