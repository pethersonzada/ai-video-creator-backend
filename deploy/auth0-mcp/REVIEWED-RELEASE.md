# Controle de releases AVC

Estado: candidato não instalado. O MCP atual continua limitado ao script antigo 11ffe751. Não use a operação antiga para instalar esta revisão.

A revisão de controle b42f102af45b1e922d28af93815b1c01b27fde6b foi testada no workflow 49715868630 (31 testes). A política root-owned fixa o backend 321c083d34b46e2c6fda00ee115e16e36eb12045, workflow 49715684115 (34 testes). O broker exibe os hashes e vincula a aprovação ao SHA256 do manifesto. A unidade aceita apenas os dois arquivos aprovados, verifica os dois arquivos guardas e a procedência CI, cria backup criptografado e permite rollback exato de fonte. Não executa migrações, não lê workspace como código e não regenera tarefas.

A atualização do próprio MCP é uma etapa local indispensável, pois o conector instalado não tem self-update. O script install-reviewed-control.sh exige root interativo na instância AVC exata e confere os três SHA256 do controle atualmente observado, os blobs do candidato e o CI. Preserva Auth0, Caddy, banco, APK e backend; rollback do próprio controle em caso de falha. Não use na VM BeVans. Execute somente após revisar o script.

```bash
sudo bash deploy/auth0-mcp/install-reviewed-control.sh --install
```

Confirme ATIVAR-CONTROLE-AVC-321c083d. Depois, pelo MCP, prepare_operation(deploy_backend) deverá retornar reviewed_release.revision=321c083d34b46e2c6fda00ee115e16e36eb12045, plan_sha256, arquivos e frase de confirmação de uso único. O proprietário confirma exatamente essa frase; só então execute_operation. Verifique operation_status, git_status, health_check e generation_status. Para rollback use a mesma preparação/consentimento para rollback_backend. O banco permanece intocado pelo rollback. Backup criptografado tem catálogo verificado, não restauração integral testada. Se a janela for interrompida por SIGKILL ou falhar após backup, preserve journal e não repita automaticamente.

O manifesto permanece exclusivamente root-owned em /etc/avc-auth0-mcp/backend-release.json. Novas revisões exigem manifesto revisado e instalação administrativa independente; não existe caminho para o workspace alterar a política ou enviar comandos. Self-update remoto, migrações e workers continuam não habilitados.
