# Conexão Seminovos

## Quem é
- Loja de **carros seminovos**. A venda é de ticket alto, muitas vezes **parcelada/financiada** e com **carro na troca**.
- O objetivo do atendimento é levar o cliente pra uma **visita na loja**.
- Equipe pequena: alguns vendedores e um supervisor (admin, que decide se entra no rodízio).

## No sistema
- **Identificador:** `conexao` · **ramo:** `seminovos` · **tema:** `conexao` (laranja `#FF6A00` + preto, fonte Outfit,
  logo oficial `static/brand/logo-conexao.webp`, topo branco). Ajustes extras de visual só em
  `[data-tema="conexao"]` no `style.css`.
- **Endereço:** `crm.seminovosconexao.com.br`. O DNS fica no Microsoft 365 da loja.
- **Páginas:** ofertas em `ofertas.seminovosconexao.com.br`; `lp.seminovosconexao.com.br` aponta pro Unbounce.
- **WhatsApp:** pela UAZAPI, cada vendedor com o próprio número. A loja também tem números de disparo.

## Como os leads chegam
- Anúncios do Meta (WhatsApp e formulário), página de ofertas (UTMs; `ad_id` passado pelo Make) e LP.
- Lead de formulário recebe a 🤖 **1ª mensagem automática** (texto do ramo, aprovado em 21/10/2026) e vai pra
  **Em atendimento** — o formulário de carro não diz se a pessoa vai comprar.

## Como vendem (funil)
- Lead sem conversa → Novo → Em atendimento → Qualificado → **Negociando / Agendamento** → Ganho / Perdido.
- Com o recurso `agendamentos` ligado, Negociando vira **Agendamento**: só a visita marcada leva pra lá (preço ou parcela
  enviados não mudam a etapa). Tem aba 📅 Agendamentos, confirmação e lembrete pro cliente e aviso pro vendedor.
- Pagamento no lead: **à vista OU parcelado** (entrada + nº de parcelas × valor), lido também da conversa
  (ex: "60x 2.473,25", "zero de entrada"). A parcela não conta como "valor enviado".
- Motivos de perda do ramo: preço, comprou em outro lugar, não temos o carro, financiamento não aprovado,
  avaliação da troca não agradou…

## Recursos ligados (01/12/2026)
`pagamento_parcelado`, `visita_negociando`, `interessados_negociando`, `agendamentos`, `lead_frio`,
`sem_espelhar_time_outro`, `sem_popup_outro_vendedor`, `passar_troca_numero`, `transcrever_audios`, `uazapi`.
Também usa: 1 número de disparo, contas de anúncio do Meta, texto próprio de follow-up e de fora do horário
(guardados, mas esses dois recursos estão desligados).
Estado atual: `docker exec -i crm-app python -m scripts.recurso lista conexao`.

## Decisões combinadas com o cliente
- Contatos marcados como Time/Outro (ex: números pessoais do dono) **não são espelhados** no CRM (`sem_espelhar_time_outro`).
- Textos automáticos falam de **carro e troca**, nunca de peça (ver `app/segments.py`, bloco `seminovos`).

## Histórico de mudanças só deste cliente
- 21/10/2026: tema e logo oficiais; venda parcelada; visita leva pra Negociando.
- 27/10/2026: 📅 Agendamentos, Interessados = Negociando, topo da conversa enxuto (à vista OU parcelado).
- 11/2026: números de disparo; números pessoais do dono marcados pra não espelhar; migração pra UAZAPI.
