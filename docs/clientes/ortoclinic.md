# Ortoclinic — clínica odontológica

- **Identificador:** `ortoclinic` · **Ramo:** `odontologia` (copiado de `clinica`) · **Tema:** `ortoclinic` (azul forte escuro `#163FB0`, azul-marinho `#0A1850` (fundo do logo), dourado; Poppins)
- **Modelo:** CRM + dashboard da Dra. Danielle (`dra-danielle-nunes.md`), com frentes, rótulos e etapas de dentista.
- **Como vende:** venda consultiva pelo WhatsApp Business. Anúncios do Meta e Instagram.
- **Acesso:** só o admin da agência por enquanto (perfis podem ser criados depois em 🔐 Acessos). O perfil "dono(a)" aparece como **Dono(a)**; "comercial das mentoradas" não existe aqui.
- **Domínio:** ainda não definido; começar com o endereço provisório (sslip).

## Frentes (editáveis em ⚙ Configurações → Funil e prazos → Ficha do lead)
Avaliação Inicial · Implantes · Aparelho ortodôntico · Limpeza · Extração · Lentes · Clareamento · Outros procedimentos.
A campanha é ligada à frente pelo nome (implante, aparelho/ortodont/alinhador, limpeza, extração/siso, lente/faceta, clareamento, avaliação);
sem palavra clara, o painel de Tráfego pergunta. O nome "Ortoclinic" na campanha não define frente.

## Funil
Novo → Em contato → Qualificado (MQL) → **Avaliação agendada (SQL)** → **Fechada (venda)** · Perdida. Sem Negociação.
Mensagens-gatilho cadastráveis em ⚙ Configurações (sinal/valor da avaliação → Avaliação agendada; confirmação → Fechada).
Motivos de perda: ver `app/segments.py`, ramo `odontologia`.

## Ficha do lead
Procedimentos (padrão, o admin edita): avaliação inicial, implante, aparelho fixo, aparelho estético/alinhador, limpeza, extração, lente de porcelana, lente de resina, clareamento, outro.
Objeções: preço, quer pensar, medo de dentista, distância, sem horário, quer parcelar/convênio. Sem campos de mentoria.

## Recursos ligados (só neste cliente)
`frentes`, `mensagens_gatilho`, `ficha_clinica`, `acesso_por_perfil`, `alerta_quebra_meta`, `criativos_hook_retencao`, `menu_lateral`, `instagram_perfil` (padrão do ramo `odontologia`).

## Relatório do funil (recurso `relatorio_funil`, só Ortoclinic)
Bloco na **Visão geral** e no **Tráfego**, com o texto pronto pro grupo e botão copiar. Definições assumidas (a confirmar):
Leads - agência = quem veio de anúncio · Leads - clínica = agência menos "Contato inválido" e "Nunca respondeu" (base dos %) ·
Leads de fora = perdidos como "Fora do perfil / região" · Agendamento = chegou em Avaliação agendada · Comparecimento = agenda "veio" ·
Fechamento = Fechada · Faturamento = valor do tratamento da ficha, por **Dentista que atendeu** (lista em ⚙ Configurações → Ficha do lead).
Só os cards (sem a caixa de texto); o botão copia o texto pro grupo. Título: "Resultado do funil · feedback coletado". Recurso `filtro_trafego_pago`: opção "Tráfego pago (Meta + Google)" no filtro de canal da Visão geral e do Tráfego.
Períodos de antes do CRM (01/12 a 16/12) são lançados à mão no próprio bloco. Título do texto = nome do cliente.

## Pendências (a combinar com o cliente)
- Relatório: confirmar as definições acima e o que é a linha `40/28/0/0` do modelo (não foi incluída).
- Confirmar: o que conta como venda (avaliação com sinal? avaliação gratuita ou paga? tratamento fechado?). Foi assumido "avaliação agendada com sinal pago".
- Confirmar lista de frentes, procedimentos, objeções e motivos de perda; azul exato da marca.
- Domínio, e-mail do admin (senha digitada no terminal do servidor), WhatsApp único ou por pessoa, horário das mensagens automáticas (começam desligadas).
- Token do Meta com `instagram_basic` e `instagram_manage_insights` (Instagram nunca rodou com conta real no modelo).
- Ícone: foi feito a partir do "O" do logo; trocar se a clínica tiver arquivo próprio.

## Histórico
- 2026-12-16: tema, ramo e frentes configuráveis criados; azul escurecido a pedido do cliente.
- 2026-12-17: publicado, cliente criado no servidor (endereço provisório sslip) e os 8 recursos ligados. Falta: entrar e conferir, conectar o WhatsApp (QR), dar acesso da conta de anúncios ao token do Meta, definir domínio.
