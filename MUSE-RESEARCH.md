# Meta Muse — viabilidade (13/12/2026)

Decisão: não habilitar adaptador BYOK nesta etapa. A API oficial é comercial, e os controles documentados de orçamento são alertas, não um bloqueio rígido de cobrança. Créditos promocionais não são uma franquia gratuita permanente. O cadastro de faturamento exige método de pagamento; não será efetuado neste projeto.

- Muse Spark 1.1–1.3: modelos multimodais de entrada, saída textual, adequados a roteiro e planejamento. Standard: US$ 1,25/4,25 por milhão de tokens de entrada/saída; Contributor US$ 0,10/0,20, com condições de uso de dados.
- Muse Wonder: US$ 4/20 por milhão de tokens. Ember 1.1: US$ 0,07/0,35. Muse Image: US$ 0,01/imagem. Pesquisa fundamentada: US$ 2,50/1.000 consultas. Voice Transcribe: US$ 0,18/hora de áudio (transcrição, não síntese).
- Não foi confirmada API pública de geração de vídeo ou TTS Muse. Segmentação de imagens/vídeos SAM não é síntese de vídeo. Não confundir Muse com MusicGen.
- A aplicação de consumidor foi anunciada no Brasil, mas isso não concede inferência gratuita por API. Brasil não constava entre os territórios restritos na política consultada; a disponibilidade efetiva depende da conta e das condições do serviço.
- Muse Spark Open (816B total, 42B ativos) e Glimmer 30B são opções de pesos abertos; a variante quantizada Glimmer (~16,8 GB) excede a VRAM individual medida das T4 (14,56 GiB), sem contar cache/overhead. Não são adequados à VM de 1 GB. Não foi executada inferência local.
- Os termos da API tratam dos direitos sobre entrada/saída entre as partes, sujeitos à legislação e direitos de terceiros. Não constituem garantia irrestrita de licenciamento de ativos. Não automatizar aplicativo de consumidor ou endpoints privados.

Fontes exclusivamente oficiais, consultadas em 13/12/2026:
- https://developers.meta.ai/ (documentação de modelos, preços, faturamento, limites e termos da API)
- https://ai.meta.com/ (anúncios e modelos abertos)
- https://about.fb.com/ (disponibilidade do aplicativo)

Condição de reavaliação: API autorizada com franquia permanente ou limite rígido que impeça cobrança, ou executor próprio autorizado capaz de hospedar os pesos, sempre com revisão de licença e privacidade. Groq/OpenRouter permanecem inalterados.
