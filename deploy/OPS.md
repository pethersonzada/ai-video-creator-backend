# Automacao Oracle (fase 1)

A VM nao recebe runner residente. O GitHub Actions usa runner hospedado, sujeito a franquia do plano; configure bloqueio de gastos antes de ativar. Nenhum acesso root por SSH, nenhum shell remoto geral: uma chave exclusiva permite somente diagnostic e swap, via comandos fixos no sudoers e scripts root-owned. Nenhum arquivo da aplicacao ou credencial da conta e enviado. O SSH existente de ubuntu permanece intacto.

1. No Termius, leia e execute deploy/bootstrap-ops.sh como root (arquivo privado, copie pelo GitHub; nao use curl de fonte publica).
2. Em Settings > Secrets and variables > Actions, crie VM_OPS_KNOWN_HOSTS com a linha de host key produzida pelo bootstrap. Crie VM_OPS_SSH_KEY com o conteudo de sudo cat /root/ai-video-ops-deploy, diretamente no formulario do GitHub; nunca no chat ou commit. Esta chave nao e a chave pessoal do Termius. Depois de cadastrar e testar, sudo rm -f /root/ai-video-ops-deploy /root/ai-video-ops-deploy.pub.
3. Em Actions > Oracle VM operations, execute diagnostic. Alternativamente, um commit em main alterando deploy/ops-request.txt (primeira linha diagnostic ou swap, segunda linha identificador da solicitacao) dispara o workflow. A automacao nao roda ao publicar este arquivo de documentacao.
4. Somente apos revisar o diagnostico, execute swap. O script nao substitui swap existente, nao modifica firewall nem SSH e recusa disco insuficiente ou filesystem inesperado.
5. O IP esta fixado na configuracao para a VM 137.131.243.114. Se mudar, revise workflow e host key. Se a porta 22 estiver restrita ao celular, o runner pode nao conseguir conectar; nao abra a porta irrestritamente para resolver. Revise a rede antes de prosseguir.

A fase 1 nao instala PostgreSQL, Caddy ou backend. Apos diagnostico real, sera preparado o proximo conjunto de operacoes com revisao e autorizacao. O bootstrap e deliberadamente nao destrutivo: recusa objetos preexistentes e nao instala nem reinicia sshd. Se falhar parcialmente, revise os arquivos indicados antes de repetir. Para revogar acesso, remova a chave de /var/lib/ai-video-ops/.ssh/authorized_keys e os secrets do GitHub. Preserve a chave pessoal de ubuntu.

Documentacao: https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets
