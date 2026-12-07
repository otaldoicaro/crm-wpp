# Nova Viseu Autopeças

## Quem é
- Loja de **autopeças**. Vende peça avulsa pelo WhatsApp, com muito volume (centenas de leads por dia em campanha).
- Foi o **primeiro cliente** do CRM (no ar desde 05/10/2026). Muita coisa que hoje vale pra todos nasceu aqui.
- Equipe grande de vendedores, cada um com o próprio WhatsApp no celular, e alguns admins/gestores.

## No sistema
- **Identificador:** `novaviseu` · **ramo:** `autopecas` · **tema:** `novaviseu` (amarelo `#FDB813` + preto, fonte Barlow,
  logo em texto).
- **Endereço:** `crm.novaviseu.com.br`. O DNS fica num Cloudflare que é da loja (eles criam registro a pedido; nunca mexer
  nos nameservers).
- **WhatsApp:** todos os números pela UAZAPI (migrados do Evolution em 11/2026, por causa das mensagens perdidas por
  "Bad MAC"). Número com status "close" precisa ler o QR de novo em **WhatsApp**.

## Como os leads chegam
1. **Anúncio de clique pro WhatsApp (CTWA) no Meta:** vai pra um número fixo; a origem chega com `ctwa_clid`/`ad_id`.
2. **Link de rodízio** `/go/<tenant_id>`: usado nas campanhas com página/redirect. Distribui entre os números conectados
   e grava UTMs, `fbclid` e `ad_id` (mensagem sai com um código `#XXXX` que liga o lead ao clique).
3. **LP** (`lp.novaviseu.com.br`, feita no Lovable): formulário chama `POST /webhooks/lp/<tenant_id>`.
- Atribuição funciona. Quando "caem os leads", conferir primeiro as campanhas e a conversão da página, não o CRM.

## Como vendem (funil)
- Funil automático completo do ramo `autopecas`: Lead sem conversa → Novo → Em atendimento → Qualificado (cliente disse
  carro/ano/peça) → Negociando (vendedor mandou preço "R$") → Ganho (comprovante conferido por OCR ou "pedido
  confirmado") / Perdido.
- Motivo de perda mais comum: **"Não temos a peça"**.
- 7 dias sem mensagem → Perdido automático.
- Follow-up rápido: 12h (ver "Dívida técnica").

## Decisões combinadas com o cliente
- Cada vendedor fica com **o próprio número no próprio celular** (espalha o risco de bloqueio e o vendedor usa o app normal).
- Admin fica fora do rodízio por padrão.
- **Não lida** é igual pra todos os logins: some quando qualquer pessoa abre no CRM ou o vendedor lê/responde no celular.
- Mídias guardadas por 90 dias (garantia da loja).

## Recursos ligados (01/12/2026)
`sem_espelhar_time_outro`, `passar_troca_numero`, `tarefa_pos_visita` (sem efeito: precisa de `agendamentos`, que está
desligado), `tarefas`, `transcrever_audios`, `vendedor_ve_todos`, `uazapi`.
Também usa: próximo contato obrigatório, eventos de conversão pro Meta, contas de anúncio do Meta. Horário
`seg-sex 08:00-17:30; sab 08:30-17:30`.
Estado atual: `docker exec -i crm-app python -m scripts.recurso lista novaviseu`.

## Pendências conhecidas (12/2026)
- Arquivar a etapa "Lead sem conversa" antiga com `scripts.arquivar_etapa` (prévia primeiro, `--aplicar` fora do horário).
- Eventos de conversão pro Meta (CAPI) e Google Ads ainda não validados com dados reais.

## Dívida técnica deste cliente
- `app/services/followup.py` tem `FAST_TENANTS = {"novaviseu": 12}`: o nome do cliente está escrito no código, o que
  quebra a regra do `CLAUDE.md`. Se for mexer em follow-up, o certo é virar um campo/configuração do tenant
  (pedido separado).

## Histórico de mudanças só deste cliente
- 10/2026: tema `novaviseu`, rodízio `/go`, webhook da LP, prazos rápidos.
- 11/2026: migração de todos os números pra UAZAPI.
- 04/12/2026: 📞 telefone no jeito do WhatsApp (+55 21 96857-6116) pra contato sem nome (começou só aqui; em 07/12 passou a valer pra todos os CRMs, sem recurso).
- 04/12/2026: time reclamou de lentidão. Causa: banco sem índices (lia a tabela inteira de mensagens; `crm-db` a 137% de CPU, `crm-app` a 5%). Publicados 4 índices (vale pra todos). Os índices resolveram as mensagens, mas o banco seguiu a 190%: o peso eram os números das abas do Inbox, recontados a cada 3 s por pessoa. Publicado: a atualização automática reaproveita a conta por até 20 s (80% menos contas). Se ainda pesar: a conta das não lidas (desde 30/11 olha o histórico inteiro).
