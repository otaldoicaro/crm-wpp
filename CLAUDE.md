# Regras do CRM pra qualquer conversa do Claude neste código

Este código é **um sistema só para vários clientes** da Agência Junta, todos no mesmo servidor.
Mudar código afeta clientes que estão em uso. As regras abaixo valem em toda conversa, de qualquer pessoa
(inclusive o Icaro).

## 1. Escopo: o padrão é SÓ o CRM desta conversa
- Toda conversa trabalha **um CRM (cliente)**. Se não estiver claro qual, pergunte antes de mexer em qualquer coisa.
- Antes de mexer, leia o contexto do cliente em `docs/clientes/<identificador>.md` (lista em `docs/clientes/README.md`).
- **Sem a palavra TODOS, a mudança vale só pra esse CRM** — e nos outros ela **nem aparece** (nem desligada):
  - Opção nova (liga/desliga) vira um recurso em `app/features.py`. ⚙ Configurações de cada CRM só mostra os recursos
    que **aquele** CRM usa (`features.menu`). Depois de publicar, o recurso é ligado só nele com
    `scripts.recurso <recurso> <identificador> ligar` (o Claude passa o comando pronto, ver regra 4).
  - Visual vai no tema (`app/themes.py`, CSS em `[data-tema="<tema>"]`); texto do ramo em `app/segments.py`.
  - Nunca mude o comportamento nem a tela dos outros CRMs.
- **Mudança pra todos os CRMs** só acontece se a pessoa escrever **TODOS**. Pra um ramo inteiro, **RAMO <nome>**.
  Se o pedido parecer "pra todos" mas não disser, pergunte.
- **Nunca escreva o nome ou o identificador de um cliente direto na lógica do código.** O que é individual vira configuração.
- Não aproveite a conversa pra "arrumar" outra coisa. Sugira como pedido separado.
- Toda mensagem de commit começa com a etiqueta: `[Só <Cliente>]`, `[Ramo <ramo>]` ou `[Todos]`.

## 2. Nada de senha no chat
- Nunca peça nem aceite senha, token ou chave no chat. Esses valores são digitados no terminal, em campo escondido.
- Se alguém colar um no chat, avise e peça pra trocar o valor.
- O repositório é **público**: nenhum segredo entra no código.

## 3. Publicar (o Claude faz tudo; a pessoa só diz "pode publicar")
A equipe não é técnica. Nunca peça pra pessoa fazer pull request, merge, rebase ou qualquer comando de git.
Só publique quando a pessoa disser **"pode publicar"** (ou parecido) nesta conversa.

**No Claude Code na Web (claude.ai/code)** — o Claude só consegue enviar pro branch da conversa (`claude/...`); um robô
do GitHub (`.github/workflows/publicar.yml`) põe no `main` o que vier marcado com `#publicar`:
1. `git fetch origin main && git rebase origin/main` (resolva os conflitos você mesmo) e teste de novo.
2. Faça o último commit com a etiqueta e com uma linha `#publicar` na mensagem (pode ser um commit vazio:
   `git commit --allow-empty -m "[Só <Cliente>] publicar" -m "#publicar"`).
3. `git push` pro branch da conversa.
4. Espere 1 a 2 minutos e confira: `git fetch origin main && git log origin/main --oneline -5`. O commit tem que
   aparecer lá. Se não aparecer, repita o passo 1 (alguém publicou no meio) e o 2–3.
5. Diga à pessoa "✅ Publicado" e passe, prontos pra colar, os comandos da regra 4.

**No computador do Icaro (Claude Code no Mac)**: branch a partir do `origin/main`, `git rebase origin/main`, testar e
`git push origin HEAD:main`.

- **Nunca use `--force`.**
- O Claude na Web **não tem acesso ao servidor nem ao banco**. Comandos no servidor são rodados por uma pessoa no
  terminal da Hostinger e ela manda o print de volta.

## 4. Depois de publicar: atualizar o servidor (a pessoa faz)
Passe pra pessoa, com o caminho exato:
1. hpanel.hostinger.com → **VPS** → botão **Terminal** (ou **Web console**).
2. Colar e apertar Enter (deixa todos os CRMs fora do ar 1 a 2 minutos):
   ```bash
   bash <(curl -fsSL https://raw.githubusercontent.com/otaldoicaro/crm-wpp/main/deploy/vps/instalar.sh)
   ```
3. Se a mudança tem recurso novo pro cliente, colar em seguida (troque pelos nomes certos antes de passar):
   ```bash
   docker exec -i crm-app python -m scripts.recurso <recurso> <identificador> ligar
   ```

**Horário:** o instalador e scripts com `--aplicar` rodam **antes das 8h ou depois das 18h**, avisando no grupo.
Durante o dia, só o que for urgente.

## 5. Links do cliente
- Todo link que o cliente vê (convite, rodízio `/go`, formulário) usa o domínio dele: `app.tenancy.public_url(tenant)`.

## 6. Conversas e "salvar o contexto"
O time usa **uma conta do Claude compartilhada**: todo mundo vê as mesmas conversas.
- **Continuar um assunto = entrar na conversa que já existe** daquele cliente/assunto. A conversa nova começa com
  "Cliente: <nome> — <assunto>", pra o título ficar fácil de achar na lista.
- Uma pessoa por vez em cada conversa. Se alguém estiver mexendo, a outra espera ou abre outra conversa.
- Conversa longa gasta mais. Quando ficar muito longa (ou o assunto acabar), sugira salvar o contexto e seguir numa
  conversa nova. O que importa fica no arquivo do cliente (`docs/clientes/<identificador>.md`), que toda conversa
  nova lê sozinha.
- Quando a pessoa disser **"salva o contexto"**, atualize o arquivo do cliente: o que foi feito, decisões combinadas,
  o que ficou pendente, recursos ligados. Sem senha, telefone ou nome de vendedor (repositório público).
- Publique só esse arquivo (regra 3; não precisa rodar o instalador) e diga à pessoa: "✅ Contexto salvo. Pode abrir uma
  conversa nova e começar com: *Cliente: <nome>. Continuar: <assunto>.*"
- Em conversa nova, leia o arquivo do cliente e a seção "Pendências" antes de qualquer coisa.

## 7. Como falar com a equipe
- A equipe não é técnica. Fale em português, simples, com o caminho exato de cliques ou o comando pronto pra colar.
- Nada de jargão (branch, merge, pull request, deploy): diga "publicar", "atualizar o servidor".
- **Cliente novo** (ou cliente sem arquivo em `docs/clientes/`): siga `docs/clientes/NOVO_CLIENTE.md`. Ele diz o que
  perguntar à pessoa antes de mexer no código.
