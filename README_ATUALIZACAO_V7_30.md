# V7.30 — Correção OFX
Base V7.29. A correspondência usa CHECKNUM por conta, data e valor com sinal, sem exigir igualdade de descrição, favorecido ou outros textos. Preserva o histórico, chaves e classificações. Divergência financeira ou múltiplos registros continuam bloqueados, agora com CHECKNUM e detalhes. PDF Sicoob permanece V7.28. Nenhuma migração.

O OFX Itaú fornecido passou na leitura e conferência dos saldos (49 movimentos). Teste de sobreposição com 14 movimentos históricos simulados e 35 novos; o extrato privado não acompanha o pacote. O histórico real de produção não está disponível, portanto a causa exata da divergência não foi confirmada. Use a prévia que compara o histórico antes de gravar. Não reinicialize a conta.
