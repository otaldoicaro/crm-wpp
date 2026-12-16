# Dra. Danielle Nunes — clínica de harmonização facial

- **Identificador:** `dra-danielle-nunes` · **Ramo:** `clinica` · **Tema:** `clinica` (off-white, grafite, laranja, marrom; Poppins)
- **Como vende:** venda consultiva pelo WhatsApp Business. **Um número só**, compartilhado pela equipe, sem rodízio.
- **Leads:** anúncio do Meta direto pro WhatsApp; a mentoria também usa landing page. O rastreio hoje é do Tintim: rodar em paralelo, comparar e depois desligar.
- **Atendimento:** 24 h (quem estiver disponível responde, até no domingo). Só as **mensagens automáticas** ficam em horário comercial; começam desligadas.
- **Domínio:** ainda não definido; começar com o endereço provisório (sslip).

## Frentes
Paciente particular · Paciente modelo · Mentoria. A frente é filtro no Comercial e no Tráfego. Cada **campanha** tem uma frente:
o painel de Tráfego detecta pelo nome (mentor / modelo / particular) ou **pergunta** ("não foi possível identificar a frente… selecione");
confirmada uma vez, todo lead novo da campanha já entra marcado e os que estavam sem frente são preenchidos.

## Funil
- Clínica: Novo → Em contato → Qualificado (MQL) → **Agendada (SQL)** → **Fechada (venda)** · Perdida.
- Mentoria usa também **Negociação**: Agendada = 1ª reunião, Negociação = reunião de negociação, Fechada = fechamento.
- **Venda = consulta agendada com sinal pago.** Duas mensagens-gatilho (cadastráveis em ⚙ Configurações → Mensagens automáticas):
  valor da consulta + pedido de sinal → Agendada; confirmação do sinal → Fechada. O lead só avança.
- "Compareceu" vem da agenda (veio / não veio). O tratamento fechado depois é campo próprio, com valor próprio.
- Motivos de perda aprovados (ver `app/segments.py`, ramo `clinica`).

## Ficha do lead
Frente, o que procura, objeção, valor da consulta, procedimento fechado, valor do tratamento, tempo até fechar (calculado), anotação.
Na Mentoria: profissão e valor da mentoria. As listas de procedimentos e objeções o admin edita em ⚙ Configurações → Funil e prazos.

## Acessos (painel 🔐 Acessos, só o admin da agência)
Perfis: doutora (só leitura, vê tudo, sem WhatsApp/equipe/configurações/acessos), comercial, comercial nova (só mensagens a partir de uma data,
config por pessoa; sem data = não vê nada), comercial das mentoradas (só a frente Mentoria), social media (criativos e Instagram, números de
anúncio como hook; nunca conversa de paciente), agência (admin). O bloqueio é no servidor: lista de rotas por perfil + filtro em toda
consulta ao banco (conversas, ficha, anotações, busca, notificações, áudios/fotos, atualização automática). Testes por perfil em `tests/test_acessos.py`.
E-mail e senha de cada pessoa são digitados no painel, nunca no chat.

## Tráfego
- 🚨 **Alerta de diferença**: conversas iniciadas que o Meta conta × pessoas que chegaram no WhatsApp (leads ligados à campanha), por campanha
  e conjunto, só no painel de Tráfego. Limite padrão 20% (admin da agência muda ali mesmo); com menos de 5 conversas não alerta.
- 🎬 **Hook** = vistas de 3 s ÷ impressões · **Retenção** = ThruPlay ÷ vistas de 3 s · **Seguidores** = os que o Meta atribui ao anúncio.
  Aparecem no Tráfego e nos Criativos (a social media vê).

## Menu lateral e funil (recurso `menu_lateral`)
- Menu lateral escuro no lugar do menu de cima: Visão geral, Campanhas, Leads, Conversas, Criativos, Metas, Integrações etc. Cada perfil só vê o que abre.
- **Tráfego é só da agência**: a doutora, as comerciais e a social media nem veem Campanhas/Metas/Integrações no menu (e o servidor recusa se digitarem o endereço). A social vê só Criativos.
- Leads: o lead abre numa **gaveta ao lado do funil** (botão "Responder no WhatsApp" e ↗ pra tela cheia). A ficha salva sozinha.
- Filtros rápidos: Precisam de resposta, MQL, SQL, Público frio, Público quente (**pelo nome da campanha**: `t4-frio` = frio; `t3-envt` = quente).

## Instagram (recurso `instagram_perfil`)
Tela "Instagram": seguidores hoje, novos seguidores, quantos vieram pelo anúncio (gerenciador) e quantos são orgânicos (Meta Business), alcance e barras por dia.
A conta do Instagram é achada sozinha pela conta de anúncios; a busca roda junto com a do gasto (a cada 3 h) e a agência pode clicar em "Atualizar agora".
Quem vê: agência, doutora e social media. O funil esconde a coluna "Lead sem conversa" quando está vazia e junta período/ordem em "Mais filtros".

## Duas visões do Tráfego
- **Completa** (agência): campanhas, conjuntos e anúncios com os nomes do gerenciador, alerta de diferença, hook/retenção, frentes.
- **Simples** (doutora, travada no servidor): investido, pessoas no WhatsApp, custo por contato, vendas e o que cada frente trouxe. Sem alerta nem tabelas técnicas.

## Recursos ligados (só neste cliente)
`frentes`, `mensagens_gatilho`, `ficha_clinica`, `acesso_por_perfil`, `alerta_quebra_meta`, `criativos_hook_retencao`.

## Pendências
- Não publicado ainda (aguardando "pode publicar").
- Logo e ícone já estão no tema; confirmar domínio definitivo.
- **Instagram** (recurso `instagram_perfil`): nunca rodou com a conta real. Precisa que o token do Meta tenha `instagram_basic` e `instagram_manage_insights`; se não tiver, a tela mostra o aviso. Coluna **Compareceu** do protótipo: decidido que não vira etapa (vem da agenda).
- Conferir a visão simples e a completa com dados reais (a visão simples ficou só pra agência); a completa usa os nomes de campanha, conjunto e anúncio como vêm do Meta.
- Os dados de vídeo/seguidores só entram depois da próxima atualização do Meta (rodar a busca de 90 dias uma vez).
- Conferir com dados reais: alerta de 20%, hook/retenção e a contagem de seguidores.
- Confirmar dias das mensagens automáticas e horário comercial delas.

## Histórico
- 2026-12-16: as frentes, os nomes dos perfis e as cores do menu lateral passaram a vir do ramo/tema (pra replicar o modelo na Ortoclinic). Nada muda pra ela: mesmas frentes, "Doutora", grafite e laranja.
- Fases 1 a 3 prontas no código (ramo, tema, gatilhos, ficha, acessos, tráfego, frente por campanha); falta publicar.
