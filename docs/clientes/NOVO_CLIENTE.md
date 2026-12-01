# Cliente novo: roteiro pro Claude

Use este roteiro quando a pessoa pedir um CRM pra um cliente novo, ou quando o cliente da conversa ainda não tiver
arquivo em `docs/clientes/`. **A pessoa não é técnica:** pergunte em português simples, **um bloco de perguntas por
vez**, e espere a resposta antes do próximo. Nunca peça senha, token ou chave.

## Etapa 1: entrevista (o Claude pergunta, nada de código ainda)

**Bloco A: quem é o cliente**
1. Nome da empresa (como aparece pro cliente final).
2. O que vende e como: peça avulsa, produto caro parcelado, serviço com contrato, assinatura…
3. Site ou Instagram (pra tirar cores, fonte e logo). Tem o arquivo do logo (SVG ou PNG)?
4. Já existe um cliente parecido no CRM? (Compare com `docs/clientes/*.md`: autopeças = Nova Viseu,
   seminovos = Conexão, serviço/agência = Junta.)

**Bloco B: equipe e WhatsApp**
5. Quantos vendedores e quantos gestores/admins? Admin entra no rodízio?
6. Cada vendedor vai ter o próprio WhatsApp no celular? Algum número é da loja (compartilhado)?
7. Os números são WhatsApp Business? (Etiquetas só existem no Business.)

**Bloco C: como os leads chegam**
8. Anúncio no Meta direto pro WhatsApp, página com botão de WhatsApp, formulário (site, LP, Lovable, Unbounce,
   formulário do Meta), Instagram Direct, chat do site (Leadster)?
9. Investem em Meta Ads e/ou Google Ads? (Pro Dashboard de Tráfego.)

**Bloco D: o funil**
10. Quais são os passos da venda, do primeiro contato até fechar? (Ex: orçamento → visita → venda; ou
    reunião → proposta → contrato.)
11. O que conta como **venda**: comprovante de pagamento, pedido confirmado, contrato assinado, visita?
12. Por que costumam perder? (Viram os motivos de perda.)
13. O CRM pode mover as etapas sozinho (pelas frases da conversa) ou o vendedor prefere mover à mão?

**Bloco E: mensagens automáticas** (custam nada, mas mudam o que o cliente final recebe: tudo começa desligado)
14. Quer 1ª mensagem automática pra quem preenche formulário? Com que texto?
15. Follow-up automático quando o cliente some? Resposta fora do horário? Qual o horário de atendimento?

**Bloco F: endereço**
16. Qual o domínio do cliente (o CRM fica em `crm.<dominio>`)? Quem cuida do DNS (Registro.br, Cloudflare,
    Microsoft 365, Hostinger…)?
17. E-mail de quem vai ser o primeiro admin.

No fim da entrevista, **resuma as respostas e o plano** (o que vai reaproveitar e o que vai criar) e peça o OK.

## Etapa 2: decidir o que reaproveitar

| Resposta | O que fazer |
|---|---|
| Vende igual a um ramo que já existe | Reaproveitar o ramo (`app/segments.py`). Não criar outro. |
| Vende diferente | Ramo novo: bloco em `app/segments.py` + frases em `RULES_BY_SEGMENT` (`app/services/suggestions.py`) + recursos padrão em `DEFAULTS_BY_SEGMENT` (`app/features.py`). |
| Venda consultiva / vendedor move à mão | Recurso `funil_manual` (e talvez `sem_prazos`). |
| Visual | Tema novo em `app/themes.py`, copiando um bloco. Ajustes extras só em `[data-tema="<tema>"]` no `style.css`. |
| Algo que só esse cliente quer | Recurso liga/desliga novo em `app/features.py`. Só aparece no CRM dele (ligado com `scripts.recurso … ligar`); nos outros nem aparece. |

Antes de criar um recurso novo, confira a lista em `app/features.py`: pode já existir.

## Etapa 3: código (o Claude faz)
1. Branch novo a partir do `main` atualizado (`CLAUDE.md`, regra 3).
2. Tema, ramo (se precisar) e as listas `THEMES` / `SEGMENTS` de `scripts/novo_cliente.py`.
3. Testar: subir o app local (ou `fastapi.testclient.TestClient` no Claude na Web) com o tenant `demo` usando o tema
   e o ramo novos. Conferir que Nova Viseu, Conexão e Junta não mudaram.
4. Criar `docs/clientes/<identificador>.md` com o modelo abaixo e acrescentar a linha em `docs/clientes/README.md`.
5. Commit `[Só <Cliente>] …` e publicar (regra 3).

## Etapa 4: no ar (a pessoa faz; o Claude passa os passos)
1. **Instalador** no terminal da Hostinger (VPS → Terminal), fora do horário:
   ```bash
   bash <(curl -fsSL https://raw.githubusercontent.com/otaldoicaro/crm-wpp/main/deploy/vps/instalar.sh)
   ```
2. **DNS:** registro tipo **A**, nome `crm`, valor = IP do VPS (está na tela do VPS na Hostinger), TTL 1 hora.
   Cloudflare: nuvem cinza. Não apagar nem editar outros registros.
3. **Criar o cliente** no mesmo terminal (pergunta nome, identificador, tema, ramo, domínio, e-mail e senha do admin;
   a senha não aparece):
   ```bash
   docker exec -it crm-app python scripts/novo_cliente.py
   ```
   Antes do DNS ficar pronto: `https://<identificador>.<ip-com-traços>.sslip.io/login`.
4. **Recursos só desse cliente:** `docker exec -i crm-app python -m scripts.recurso <recurso> <identificador> ligar`.
5. **Dentro do CRM** (admin): Equipe → copiar o link de convite → cada vendedor lê o QR em **Meu WhatsApp**.
   ⚙ Configurações: prazos, horário, mensagens automáticas.
6. **Entrada de leads:** botão do site → `https://crm.<dominio>/go/<código do cliente>?texto=…` + UTMs;
   formulário → `POST https://crm.<dominio>/webhooks/lp/<código do cliente>`.

## Modelo do arquivo `docs/clientes/<identificador>.md`
```markdown
# <Nome do cliente>

## Quem é
- O que vende, como vende, tamanho da equipe.

## No sistema
- **Identificador:** `<id>` · **ramo:** `<ramo>` · **tema:** `<tema>` (cores, fonte).
- **Endereço:** `crm.<dominio>`. DNS em <onde>.
- **WhatsApp:** como os números estão ligados.

## Como os leads chegam
## Como vendem (funil)
## Recursos que este cliente usa
## Decisões combinadas com o cliente
## Histórico de mudanças só deste cliente
```
Sem senha, telefone, nome de vendedor ou número de venda: o repositório é público.
