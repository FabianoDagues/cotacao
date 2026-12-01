# Sistema de Cotação — MVP

Sistema web para cotações com acesso separado por fornecedor.

## O que esta versão faz
- Login de administrador e fornecedores.
- Cadastro de fornecedores com usuário e senha próprios.
- Criação de cotação com data/hora limite.
- Importação de produtos via `.xlsx` ou `.csv`.
- Convite de fornecedores específicos para cada cotação.
- Fornecedor vê somente cotações destinadas a ele e somente os próprios preços.
- Cotação de unidade, caixa, pacote etc. com fator de conversão para unidade-base.
- Bloqueio de alterações depois do prazo.
- Administrador pode alterar/reabrir o prazo.
- Administrador pode corrigir unidade, fator e preço informado em caso de erro de preenchimento.
- Mapa comparativo com menor e maior preço normalizado por produto.
- Exportação do comparativo para Excel.

## Regra de conversão
Se o item está em `UN` e o fornecedor vende `CX` com 20 unidades:
- Unidade cotada: `CX`
- Fator: `20`
- Preço: `180,00`
- Preço normalizado: `180 / 20 = 9,00 por UN`

Se o item está em `KG` e o fornecedor vende pacote de 500 g:
- Unidade cotada: `PCT`
- Fator: `0,5`
- Preço do pacote: `8,00`
- Preço normalizado: `8 / 0,5 = 16,00 por KG`

## Planilha de importação
Use a primeira linha com estas colunas:

`Código | Produto | Quantidade | Unidade`

Também são aceitos alguns nomes equivalentes, como `Descricao`, `Qtd`, `Cod` e `SKU`.

## Executar rapidamente para teste
Requer Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Abra `http://localhost:8000`.

Por padrão, para teste local:
- usuário: `admin@empresa.local`
- senha: `Admin123!`

Troque essas credenciais em produção.

## Executar com Docker + PostgreSQL
Edite as senhas de `docker-compose.yml` e rode:

```bash
docker compose up -d --build
```

O sistema ficará na porta `8000` do servidor.

## Para publicar online 24h
Use uma VPS/servidor ou plataforma que aceite Docker e PostgreSQL. Em produção:
1. Use domínio próprio, por exemplo `cotacao.suaempresa.com.br`.
2. Coloque um proxy HTTPS (Caddy, Nginx ou serviço da plataforma) na frente do app.
3. Defina `COOKIE_SECURE=1` quando estiver em HTTPS.
4. Troque `SECRET_KEY`, senha do PostgreSQL e senha do administrador.
5. Configure `APP_TIMEZONE` para o fuso da empresa (o padrão é `America/Sao_Paulo`).
6. Faça backup automático do banco PostgreSQL.
7. Não exponha a porta do PostgreSQL à internet.

## Próximas melhorias recomendadas antes de uso crítico
- Recuperação/troca de senha pelo próprio fornecedor.
- Envio de convite e lembrete por e-mail.
- Registro de auditoria de alterações.
- CSRF explícito nos formulários.
- Perfis de múltiplos administradores/compradores.
- Anexos de proposta e documentação.
- Seleção de vencedor por item e geração de pedido de compra.
- Frete, impostos, condição de pagamento e valor mínimo.
- Migrações de banco com Alembic.
- Testes automatizados adicionais e monitoramento.


## Redefinição de senha do fornecedor

No painel **Fornecedores**, o administrador pode clicar em **Redefinir senha**. O sistema cria um link aleatório de uso único, válido por 1 hora. O token bruto aparece somente no link; no banco é salvo apenas o hash SHA-256. Ao definir uma nova senha, todos os links pendentes daquele fornecedor são invalidados.

A atualização cria automaticamente a tabela `password_reset_tokens` na inicialização; não é necessário apagar nem recriar o banco PostgreSQL existente.


## Senhas de fornecedores

A senha cadastrada pelo administrador é provisória. No primeiro login o fornecedor é obrigado a criar uma senha pessoal. Depois ele pode usar **Alterar senha** no próprio portal. Em caso de esquecimento, o administrador pode gerar um link temporário de redefinição (1 hora, uso único).

## V7 - Módulo de Fluxo de Caixa

Adicionado módulo administrativo de fluxo de caixa baseado na planilha de referência "Fluxo de caixa diário 2026":

- contas financeiras separadas por banco e caixa físico;
- saldo consolidado = bancos + caixa físico;
- grupos de contas e subgrupos, com estrutura inicial inspirada na planilha;
- lançamentos manuais de entrada e saída;
- transferências entre contas com dupla partida (saída da origem e entrada no destino);
- resumo diário, saldo inicial/final do período e totais por grupos;
- listagem, filtro e impressão;
- importação de extrato bancário em XLS/XLSX;
- prevenção de reimportação do mesmo arquivo e de linhas duplicadas reconhecíveis;
- saldo do último extrato armazenado para conferência;
- lançamentos importados entram como "A classificar" para conciliação;
- importadores específicos por banco podem ser adicionados após receber exemplos reais de extrato de cada instituição.

## Financeiro V7.2

O Fluxo de Caixa agora possui grupos e subgrupos separados, transferência manual entre contas, filtros por período, deduplicação reforçada de extratos sobrepostos e memória de classificação para reaplicar automaticamente o grupo/subgrupo a descrições já classificadas.

## V7.3 — Plano de contas simplificado
A classificação financeira passou a exigir somente o subgrupo/categoria. O grupo é vinculado automaticamente. A tela de plano de contas foi redesenhada para edição rápida em cartões.

## V7.8
Correção da leitura dos PDFs C6 e Sicoob. Consulte README_ATUALIZACAO_V7_8.md.

## V7.9
Menu lateral, central de pedidos e registro independente de baixas. Consulte README_ATUALIZACAO_V7_9.md.

## V7.10
Baixa rápida de produtos com leitura por teclado, busca e vínculo de código de barras. Veja README_ATUALIZACAO_V7_10.md.

## V7.11
Correção da conferência de sobreposição do C6. Veja README_ATUALIZACAO_V7_11.md.

## V7.12
Veja README_ATUALIZACAO_V7_12.md: baixa rápida, setores, usuários, catálogo e relatório.

V7.20: veja README_ATUALIZACAO_V7_20.md.


## V7.22
Filtro por status e preservação da consulta financeira. Consulte README_ATUALIZACAO_V7_22.md.

## V7.23 — Computadores compartilhados
Veja README_ATUALIZACAO_V7_23.md para ativação do posto e bloqueio automático.
