# V7.29 — Importação OFX por CHECKNUM
Base: V7.28. Sem alteração do esquema PostgreSQL, dependências ou layout. C6, Itaú e Nubank passam a usar CHECKNUM por conta, preservando zeros à esquerda. FITID fica somente na auditoria. Sicoob PDF não foi alterado.

O histórico mantém IDs, import_key, classificações, empréstimos e vínculos. Para registros antigos, a referência original em raw_data.row[7] é comparada com CHECKNUM, data, valor e identidade original; a versão antiga podia gravar REFNUM nesse campo, sem distinguir sua origem. Não há como certificar essa origem sem o OFX antigo. Divergências e sobreposições incompletas são bloqueadas. Não reinicialize a conta para instalar a atualização.

Por segurança, CHECKNUM vazio, ausente ou repetido no mesmo arquivo bloqueia o OFX inteiro; referências repetidas no histórico ou dados divergentes também bloqueiam. Não há fallback para FITID ou REFNUM. Essa política conservadora precisa ser validada com extratos reais de cada banco; pode impedir a importação de extratos legítimos que não tragam CHECKNUM único.

Testes: python -m unittest discover -s tests -v (7 testes com SQLite e OFX sintético). Compilação Python realizada. Não testado via HTTP, com extratos reais, no Railway ou PostgreSQL de produção. Faça backup antes do deploy; use Conferir sem gravar antes de importar.
