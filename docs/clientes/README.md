# Contexto de cada cliente do CRM

Um arquivo por cliente. **Leia o do cliente da conversa antes de mexer em qualquer coisa.**

| Cliente | Arquivo | Identificador | Ramo | Tema |
|---|---|---|---|---|
| Nova Viseu Autopeças | [novaviseu.md](novaviseu.md) | `novaviseu` | `autopecas` | `novaviseu` |
| Conexão Seminovos | [conexao.md](conexao.md) | `conexao` | `seminovos` | `conexao` |
| Agência Junta | [junta.md](junta.md) | `junta` | `agencia` | `junta` |
| Dra. Danielle Nunes | [dra-danielle-nunes.md](dra-danielle-nunes.md) | `dra-danielle-nunes` | `clinica` | `clinica` |
| Ortoclinic | [ortoclinic.md](ortoclinic.md) | `ortoclinic` | `odontologia` | `ortoclinic` |

**Cliente novo?** Siga [NOVO_CLIENTE.md](NOVO_CLIENTE.md): o Claude entrevista a pessoa antes de mexer no código.

## Regras pra estes arquivos
- **O repositório é público.** Aqui não entra senha, token, chave, telefone, nome de vendedor nem número de venda/faturamento.
- **O que está ligado em cada cliente muda pela tela**, não pelo código. A fonte de verdade é o servidor:
  `docker exec -i crm-app python -m scripts.recurso lista <identificador>` (a pessoa roda e manda o print).
- Cada CRM só vê em ⚙ Configurações o que ele usa (`app/features.py` → `menu`).
- Quando uma mudança `[Só <Cliente>]` for publicada, acrescente uma linha em "Histórico" do arquivo do cliente.
- Conta do Claude compartilhada: continuar um assunto = entrar na conversa que já existe. O Claude atualiza o arquivo do cliente **sempre**, sozinho (publicações, decisões, pendências), pra qualquer conversa nova já começar em dia (`CLAUDE.md`, regra 6).

## O que vale pra todos (resumo)
- Um sistema só, um servidor só (VPS Hostinger), um banco só. Cada cliente é um *tenant*, separado por `tenant_id`.
- O que muda por cliente fica em: `app/themes.py` (visual), `app/segments.py` + `app/services/suggestions.py`
  (ramo: motivos de perda, textos, frases), `app/features.py` (recursos liga/desliga) e nos campos do tenant
  (prazos, horário, textos, domínio), editados em ⚙ Configurações.
- WhatsApp: cada vendedor conecta o próprio número por QR (tela **WhatsApp** / **Meu WhatsApp**), hoje pela UAZAPI.
  As chaves ficam só no servidor.
- Links que o cliente final vê usam o domínio do próprio cliente: `app.tenancy.public_url(tenant)`.
