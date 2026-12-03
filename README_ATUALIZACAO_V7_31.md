# V7.31 — Reconciliação OFX Itaú com possível renumeração

Base: V7.30. Sem migração de banco. FITID não participa da duplicidade.
No Itaú, o importador reserva correspondências únicas por conta, data, valor com sinal e conteúdo bancário original (tipo, NAME e MEMO), permitindo CHECKNUM diferente. Para os movimentos restantes, considera CHECKNUM, data e valor, com controles de ambiguidade. Novas chaves do Itaú incluem CHECKNUM, conta, data, valor e conteúdo original. IDs, chaves históricas e classificações não são alterados. Outros bancos mantêm a regra V7.30. CHECKNUM ausente/repetido no arquivo continua bloqueado. Histórico sobreposto não identificado, possíveis duplicidades manuais e divergência de saldo continuam bloqueando a gravação.

Teste com extrato real privado e histórico SQLite simulado, inclusive colisão 001/014. Banco de produção não consultado. Não inclui extrato privado no pacote. Faça backup e use Conferir sem gravar antes de importar; não reinicialize o histórico.
