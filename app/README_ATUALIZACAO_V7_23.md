# V7.23 — Posto de trabalho compartilhado

Base: V7.22. Preserva os módulos existentes, inclusive financeiro e filtros.

## Instalação
Envie os arquivos da atualização mantendo a estrutura de pastas. Faça commit na branch utilizada pelo Railway. A tabela `workstations` é criada automaticamente pelo startup. Não altere as variáveis do banco nem recrie o PostgreSQL. Faça backup habitual antes da atualização. Não há dependências novas.

## Ativação no PC
1. Abra o sistema no navegador do computador compartilhado e entre com e-mail e senha de administrador.
2. No menu Cadastros, abra Computadores compartilhados.
3. Dê um nome ao posto, confirme a senha administrativa e clique em Ativar neste navegador e sair.
4. Configure `https://mercadosanenge-cotacao.up.railway.app/posto` como página inicial do navegador ou crie um atalho. A raiz do sistema também abre o posto quando autorizado.
5. Cada colaborador entra com a própria senha já cadastrada. Senhas iniciais provisórias continuam exigindo troca. Senhas iguais entre colaboradores precisam ser alteradas no cadastro. A senha deve ter de 8 a 256 caracteres.
6. Após 120 segundos sem mouse, teclado, toque etc., o navegador volta à tela de senha. A sessão também expira no servidor. Alterações ainda não salvas serão perdidas; salve antes de deixar o posto. O botão Sair retorna imediatamente à tela do posto.
7. Para administração/fornecedor, use o link de acesso normal. Administradores conservam e-mail e senha e, no posto autorizado, também têm bloqueio por inatividade. O acesso normal fora do posto não muda.

## Segurança e limitações
- Apenas navegadores autorizados pelo administrador podem usar a senha sem e-mail. A autorização fica em cookie HTTP-only por 90 dias; renovar se expirar ou se os cookies forem apagados. Pode ser revogada pelo administrador no menu Computadores compartilhados. Não identifica fisicamente a máquina; outro perfil de navegador precisa ser autorizado separadamente.
- A senha é comparada com hashes PBKDF2 existentes, sem armazenamento de senha em texto claro. Se mais de um funcionário ativo coincidir, o acesso é recusado. Novas senhas de colaboradores são verificadas contra as de outros colaboradores. Recomenda-se senhas fortes e exclusivas.
- Cinco falhas consecutivas bloqueiam o posto por um minuto. Duas verificações de senha simultâneas por processo. O tempo de validação cresce com a quantidade de colaboradores, pois os hashes existentes precisam ser verificados individualmente.
- Sessões do posto são revogáveis no banco; atividades do navegador renovam a sessão, sem renovação automática durante inatividade. O navegador oculta a página e retorna ao login. O bloqueio no servidor permanece mesmo se o JavaScript estiver desativado. Navegadores em suspensão podem atrasar o retorno visual até reativação. O sistema não inicia sozinho o navegador com o Windows: configure página inicial/atalho.
- Use HTTPS no Railway e mantenha SECRET_KEY forte, exclusiva e COOKIE_SECURE=1 em produção (variáveis existentes; não troque SECRET_KEY desnecessariamente). Não salve senhas no navegador compartilhado.

## Testes locais
Python compileall, node --check, TestClient/SQLite: ativação, recusa de posto não autorizado, dois funcionários, restrição de acesso administrativo, heartbeat, expiração simulada em 121 segundos, revogação e tentativa de reutilização da sessão, bloqueio por falhas, senha ambígua, desativação e login convencional. A interface/timer ainda precisa ser validada em navegador real no Railway; PostgreSQL de produção não foi acessado.
