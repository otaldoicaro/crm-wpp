# Agência Junta (uso próprio)

## Quem é
- A própria agência usa o CRM pra atender os leads dela: **empresas** interessadas em tráfego pago, CRM, LPs,
  redes sociais, audiovisual etc.
- Venda **consultiva**: diagnóstico gratuito → reuniões → proposta → contrato. A venda é **mensalidade** (+ setup),
  não pagamento avulso.

## No sistema
- **Identificador:** `junta` · **ramo:** `agencia` · **tema:** `junta` (amarelo-limão `#ecf23d` + preto; claro por padrão
  com botão 🌙/☀️ no topo; fontes Archivo, Urbanist e Geist Mono).
- **Menu diferente:** Equipe e WhatsApp numa aba só (sub-abas 👥 Pessoas / 📱 WhatsApp), Tráfego é aba própria do menu e o
  Dashboard fica só com o comercial.

## Como os leads chegam
- **LP de diagnóstico** (formulário: empresa, site, cargo, faturamento, investimento) → `POST /webhooks/lp/<tenant_id>`,
  já preenche a 📋 ficha do lead sem apagar o que o vendedor escreveu.
- **Leadster** (chat do site): empresa, site e cargo vão pra ficha.
- **Direct do Instagram**: cai no Inbox com selo 📸 (resposta pelo CRM em até 7 dias, como agente humano).
  Com o recurso `instagram_separado` (14/12/2026): fica na aba própria **📸 Instagram** do menu, fora do Inbox do
  WhatsApp, do Pipeline e do Dashboard, até alguém clicar em **➡️ Virar lead**. Conversa vazia (reação a story) não aparece.
- **WhatsApp** dos comerciais e anúncios do Meta.

## Como vendem (funil)
- Lead sem conversa → Em atendimento → Qualificado → R2 Agendada → Proposta enviada → **Venda** / Perdido.
- Funil **manual** (`funil_manual`): o CRM só tira de "Lead sem conversa" pra "Em atendimento" quando há mensagem; daí em
  diante **quem move é o vendedor**. Frases de ganho/perda viram 💡 sugestão, não mudança.
- "Proposta enviada" é a etapa de oportunidade. **Venda conta no contrato assinado**; comprovante não fecha venda
  (`receipt_is_sale: False`).
- Dashboard soma a **mensalidade**; o valor total do contrato aparece ao lado.

## 📋 Ficha do lead (só ramo agência)
- Empresa, site/redes, cargo, faturamento e investimento em marketing (mesmas faixas da LP), nichos (múltipla escolha),
  serviços vendidos com quantidade/frequência, dados comerciais, origem/indicação, dados pra contrato e financeiro.
- Tudo definido em `app/segments.py` → `LEAD_PROFILE_AGENCIA`; a tela é `app/services/lead_profile.py`.

## MQL (lead qualificado)
- Faturamento a partir de **R$ 100 mil** (vindo do Meta: a partir de **R$ 50 mil**) ou investimento a partir de **R$ 3 mil**.
- Dashboard de agência (`dash_agencia`, ligado). A aba 🎯 MQL (`dash_mql`) existe mas está desligada.

## Recursos ligados (01/12/2026)
`funil_manual`, `interessados_negociando`, `mensagem_fora_horario`, `auditoria_no_dashboard`, `tarefas`, `empresas`,
`dash_agencia`, `lixeira_apaga`, `transcrever_audios`, `uazapi`.
Desligados (apesar de feitos pra Junta): `dash_mql`, `sem_prazos`, `tentativas_contato`.
Também usa: texto próprio na mensagem do formulário e na mensagem fora do horário, 1 número de disparo, Instagram
conectado, contas de anúncio do Meta. Endereço: `crm.agenciajunta.com.br`.
Estado atual: `docker exec -i crm-app python -m scripts.recurso lista junta`.

## Histórico de mudanças só deste cliente
- 05/11/2026: ramo `agencia`, tema junta claro/escuro, funil manual, menu próprio.
- 06/11/2026: 📋 ficha do lead e formulário da LP preenchendo a ficha.
- 18/11/2026: 🏢 Empresas no Pipeline.
- 25/11/2026: 🎯 aba MQL no Dashboard.
- 04/12/2026: 💬 Leadster: o CRM lê as UTMs e o gclid de dentro do endereço da página (antes o lead ficava "Direto" e
  não aparecia, nem como MQL, no 📣 Tráfego). Leads antigos: `scripts.origem_leadster junta --aplicar`.
  Mesmo dia: o Leadster também manda utm_* com "+" no lugar do espaço e sem gclid → caíam em "Orgânico"
  (`search+|+max+conv+|+BR+|+agência`). Agora o "+" vira espaço e o gclid do endereço entra; o script corrige os antigos.
- 14/12/2026: 📸 Instagram separado (recurso `instagram_separado`): aba própria + ➡️ Virar lead. Os contatos antigos
  do Instagram que não avançaram vão pra aba com `scripts.instagram_separado junta --aplicar`.
- 14/12/2026: 📸 corrigido o Direct que não era salvo (o código da mensagem do Instagram passava de 120 caracteres: o
  contato nascia vazio, "Sem mensagens ainda"). As mensagens de 08 a 14/12 se perderam. Reação só com emoji no story
  não entra mais; resposta escrita no story entra. O script `instagram_separado` também tira do Inbox os vazios marcados Time/Outro.
- 14/12/2026: 🔴 número de conversas não lidas no menu, em Inbox (todos os CRMs) e 📸 Instagram (10 ou mais = "9+").
- 14/12/2026: 📊 Bing (Microsoft Advertising) no Tráfego (recurso `bing_ads`): script na conta do Bing manda o gasto
  diário pro CRM (⚙ Configurações → Integrações). Casa com os leads de `utm_source=bing` pelo nome da campanha.
- 14/12/2026: 💰 Custos no funil do Dashboard (recurso `funil_custos`): custo por lead/qualificado/proposta/venda com o
  investimento de todas as plataformas, funil só dos MQLs (MQL → proposta → venda) e "Que leads entraram" por faixa de faturamento.
- 14/12/2026: funil do Dashboard com Qualificado = MQL (decisão do Icaro) e legenda em cada funil; coluna MQL da tabela de faixas
  na mesma regra; clicar na faixa abre o Inbox só com esses leads; "O que mais vendeu" (peças/carros) sai do ramo agência.
- 14/12/2026: 📊 Bing: o CRM reconhece o clique do Bing (msclkid) no link do WhatsApp do site, no formulário e no Leadster
  (com `bing_ads`); `scripts.origem_bing junta [--aplicar]` acerta a origem dos leads antigos com sinal de Bing.
- 14/12/2026: revisão de textos de outros ramos nas telas da Junta: some "O que mais vendeu" (peças/carros); 1ª mensagem
  automática vira uma só (sem {carro}/{peca}); "loja" vira "agência" nos textos de ⚙ Configurações (ramo agência).

## Pendências
- Bing: rodar `scripts.origem_bing junta` e mandar o print; deixar ligada a marcação automática de UTM no Microsoft Advertising.
