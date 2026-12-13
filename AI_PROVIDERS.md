# Geração com orçamento zero

Com a fila parada, aplique 002_ai_jobs.sql ao banco existente. O serviço mantém
um único processo Uvicorn e um worker de geração. Defina AI_QUEUE_ENABLED=1
somente após a migração, em /etc/ai-video-creator.env, com permissão 0600.
As chaves GROQ_API_KEY, OPENROUTER_API_KEY e CEREBRAS_API_KEY ficam nesse
arquivo. Selecione modelos por GROQ_REVIEWED_MODELS, OPENROUTER_REVIEWED_MODELS
e CEREBRAS_REVIEWED_MODELS, usando IDs separados por espaços. Uma lista vazia
impede chamadas. Revise a licença de cada versão, a permissão de uso comercial
e os termos da conta antes de incluir cada ID. Não existe modelo aprovado por padrão.

Groq exige GROQ_FREE_ACCOUNT_CONFIRMED=1 e uma conta realmente no plano Free.
OpenRouter aceita apenas IDs terminados em :free e impõe preço zero na rota.
Cerebras exige CEREBRAS_TRIAL_AUTHORIZED=1 e confirmação de teste sem cobrança.
ChatGPT fica desabilitado aguardando aprovação.

O modo econômico produz um storyboard numa etapa. Qualidade percorre quatro
revisões e prefere modelos ainda não usados. Auto usa o consumo do dia para
ordenar modelos previamente aprovados. A fila limita 8 tarefas pendentes, 20
chamadas por modelo/dia e 12 tentativas por tarefa. Cancelamento impede novas
etapas e descarta a entrega de requisições já em trânsito.

Teste os mesmos temas entre modelos com python compare_models.py. Use
ambiente de homologação e credenciais gratuitas revisadas. Compare os JSONs
às cegas: gancho e progressão, coerência, originalidade e correspondência
entre cena e ação. Registre de 0 a 10 por critério. O script registra
validade e tokens; os critérios narrativos exigem leitura.
