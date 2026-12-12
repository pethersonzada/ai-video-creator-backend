# AI Video Creator API

O navegador renderiza e exporta o MP4. Esta API privada recebe e armazena storyboards. A geração pelo Codex remoto fica desabilitada e POST /api/jobs devolve 503.

1. Aplique 001_projects.sql em um banco PostgreSQL exclusivo via psql com ON_ERROR_STOP. Use conexão TLS.
2. Crie um ambiente virtual, instale requirements.txt e configure DATABASE_URL e OWNER_TOKEN. Gere o token no host com openssl rand -hex 32. APP_ORIGINS aceita origens HTTPS completas separadas por espaço. Em hospedagem no mesmo domínio pode ficar vazio.
3. Para homologação local, execute uvicorn app:app. Confira /health e /ready. Use Authorization: Bearer TOKEN para acessar /api/projects.
4. Na Oracle, confirme arquitetura, sistema, RAM, disco e acesso SSH. Crie um usuário de serviço ai-video sem login. Instale uma versão em /opt/ai-video-creator/current e mantenha o arquivo de ambiente em /etc/ai-video-creator.env com chmod 600. Revise a unidade e a rota Caddy antes de instalar. Preserve o acesso SSH existente e use apenas HTTPS público para a aplicação. A porta 8091 permanece em loopback.
5. Antes de atualizar, faça pg_dump em armazenamento protegido e guarde a versão anterior do código e dos estáticos. Para reverter, volte os dois diretórios à versão anterior e reinicie o serviço. Teste a restauração do banco em ambiente separado.

A documentação oficial limita o fluxo público de uso da franquia a aplicativos open-source elegíveis e distingue VMs autogerenciadas de serviços hospedados. Este repositório permanece privado. Para solicitar acesso à modalidade hospedada, use o formulário na documentação oficial. O procedimento publicado para VM exige OAuth local e transferência protegida da sessão via SSH. Não há fluxo documentado apenas pelo navegador do celular.

https://developers.openai.com/siwc/token-sharing-open-source
https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms
