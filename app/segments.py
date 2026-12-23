"""O que muda conforme o ramo do cliente (tenant.segment): motivos de perda, exemplos nos
textos e o tipo de venda. As frases das sugestões de etapa ficam em services/suggestions.py
(RULES_BY_SEGMENT). Pra um ramo novo: copie um bloco, ajuste e crie as regras de lá também.
Cliente sem ramo (ou com um ramo que não existe mais) usa "autopecas"."""

NO_REPLY_REASON = "Não responde mais"
NEVER_REPLIED_REASON = "Nunca respondeu"  # o time chamou e o cliente nunca mandou nenhuma mensagem
INVALID_REASON = "Contato inválido"  # o WhatsApp diz que o número não existe (testado com e sem o 9)
REFUND_REASON = "Devolução / reembolso"  # comprou e pediu o dinheiro de volta

# 📋 ficha do lead do ramo agência (services/lead_profile.py): as mesmas opções do formulário de
# diagnóstico da LP, os nichos e os serviços vendidos (tipo: "sim" = só marcar, "qtd" = quantidade,
# "freq" = frequência)
LEAD_PROFILE_AGENCIA = {
    # 💰 venda = mensalidade: o Dashboard soma a mensalidade; o valor total do contrato fica ao lado (status do lead)
    "venda_pela_mensalidade": True,
    # 📊 MQL: faturamento mínimo por plataforma de origem (as outras usam o padrão de R$ 100 mil).
    # Meta traz pouco lead de +100 mil; de 50 a 100 mil ainda dá pra trabalhar e dá mais sinal pra otimizar.
    "mql_faturamento_por_plataforma": {"meta": 50_000},
    "cargos": ["Sócio(a) / CEO", "Diretor(a)", "Head / Gerente de Marketing", "Analista de Marketing", "Outro"],
    "faturamento": ["Até R$ 50 mil", "R$ 50 mil a R$ 100 mil", "R$ 100 mil a R$ 250 mil", "R$ 250 mil a R$ 500 mil",
                    "Mais de R$ 500 mil"],
    "investimento": ["Até R$ 2 mil", "R$ 2 mil a R$ 5 mil", "R$ 5 mil a R$ 10 mil", "R$ 10 mil a R$ 20 mil",
                     "R$ 20 mil a R$ 50 mil", "Mais de R$ 50 mil"],
    "nichos": [
        "Academia", "Agronegócio", "Alimentação", "Autônomo", "Construção / Arquitetura", "E-commerce",
        "Educação / Cursos", "Entretenimento", "Estética / Beleza", "Eventos", "Farmácia", "Financeiro / Contábil",
        "Fitness / Bem-estar", "Imobiliário", "Indústria", "Infoprodutos", "Jurídico", "Locação de carro",
        "Logística", "Loja física", "Médico / Profissional da saúde", "Moda", "Moda infantil", "Móveis planejados",
        "Pet", "Prestador de serviço B2B", "Prestador de serviço B2C", "Saúde / Clínicas", "Serviços locais",
        "Tecnologia / SaaS", "Turismo / Hotelaria", "Varejo", "Outros", "Sem informação",
    ],
    "servicos": [
        ("trafego", "Tráfego pago", "sim"),
        ("redes", "Redes sociais", "qtd"),
        ("crm", "CRM", "sim"),
        ("audiovisual", "Produção audiovisual", "sim"),
        ("lp", "Landing page", "qtd"),
        ("edicao", "Edição de vídeo", "qtd"),
        ("criativos", "Criativos estáticos", "qtd"),
        ("ugc", "Anúncio com UGC", "qtd"),
        ("seo", "SEO", "sim"),
        ("geo", "GEO", "sim"),
        ("reuniao", "Reunião", "freq"),
    ],
    "unidades": {"redes": "posts por mês", "lp": "páginas", "edicao": "vídeos por mês",
                 "criativos": "criativos por mês", "ugc": "anúncios por mês"},
    "frequencias": ["Semanal", "Quinzenal", "Mensal"],
    # blocos extras da ficha (services/lead_profile.py): (chave, rótulo, tipo[, opções]).
    # tipos: texto, longo, dinheiro, inteiro, data, email, fone, doc (CPF/CNPJ), opcao, sim
    # "so_se": o bloco só aparece com o campo (chave) com esse valor
    "secoes": [
        {"id": "comercial", "titulo": "💰 Informações comerciais", "campos": [
            ("setup", "Valor do setup (R$)", "dinheiro"),
            ("mensalidade", "Valor da mensalidade (R$)", "dinheiro"),
            ("prazo_meses", "Prazo do contrato (meses)", "inteiro"),
            ("valor_contrato", "Valor total do contrato (R$)", "dinheiro"),
        ]},
        {"id": "origem", "titulo": "📍 Origem do lead", "campos": [
            ("origem", "Canal de origem", "opcao", ["Indicação de cliente", "Indicação interna", "Evento", "WhatsApp", "Instagram", "Site",
                                                     "Prospecção ativa", "Outro"]),
            ("origem_detalhe", "Detalhes da origem (qual evento, quem indicou, onde conheceu...)", "longo"),
        ]},
        {"id": "indicacao", "titulo": "🎁 Indicação e bonificação", "so_se": ("origem", "Indicação de cliente"), "campos": [
            ("indicado_por", "Quem indicou", "texto"),
            ("bonificacao", "Bonificação combinada", "texto"),
            ("bonificacao_paga", "Bonificação já concedida", "sim"),
        ]},
        {"id": "contrato", "titulo": "📄 Dados para contrato", "campos": [
            ("doc", "CNPJ ou CPF do contratante", "doc"),
            ("razao_social", "Razão social ou nome completo", "texto"),
            ("endereco", "Endereço jurídico completo", "longo"),
        ]},
        {"id": "financeiro", "titulo": "💳 Dados financeiros", "campos": [
            ("email_boletos", "E-mail para envio dos boletos", "email"),
            ("fone_financeiro", "Telefone do contato financeiro", "fone"),
        ]},
        {"id": "assinatura", "titulo": "✍️ Responsável pela assinatura", "campos": [
            ("ass_nome", "Nome completo", "texto"),
            ("ass_nascimento", "Data de nascimento", "data"),
            ("ass_email", "E-mail", "email"),
            ("ass_fone", "Telefone", "fone"),
            ("ass_cpf", "CPF", "doc"),
        ]},
    ],
    # de onde o lead chegou (Lead.source) → canal de origem sugerido enquanto a ficha não diz
    "origem_por_fonte": {"instagram": "Instagram", "site_form": "Site", "whatsapp": "WhatsApp"},
}

SEGMENTS = {
    "autopecas": {
        "label": "Autopeças",
        "loss_reasons": [
            "Não temos a peça",
            "Preço",
            "Comprou em outro lugar / concorrente",
            "Prazo de entrega / disponibilidade",
            "Frete",
            "Forma de pagamento / condições",
            "Não informou o veículo",
            "Desistiu / só pesquisando",
            "Resolveu de outro jeito",
            REFUND_REASON,
            NO_REPLY_REASON,
            NEVER_REPLIED_REASON,
            INVALID_REASON,
            "Outro",
        ],
        "loss_placeholder": "Ex: queria o farol original, só temos paralelo",
        "sale_kind": "venda de peças",  # vai no texto da IA de comprovantes
        "form_summary": "ver carro e peças",  # inbox: resumo do formulário da LP
        # 1ª mensagem pra lead que chegou e nunca mandou mensagem ({nome}, {vendedor}, {empresa})
        "first_message": "Olá{nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Vi que você se interessou "
                         "pelas nossas peças! Me passa qual peça você procura, o modelo do carro e o ano, "
                         "que eu já verifico pra você 😉",
        # 🤖 mensagem automática pro lead do formulário (first_contact): vazio = first_contact.DEFAULT_TEXT;
        # e pra qual etapa o lead vai depois dela (o cliente da LP já disse carro, ano e peça)
        "auto_hello_text": "",
        "auto_hello_stage": "Qualificado",
    },
    "seminovos": {
        "label": "Seminovos",
        "loss_reasons": [
            "Preço",
            "Comprou em outro lugar",
            "Não temos o carro / modelo",
            "Financiamento não aprovado",
            "Avaliação da troca não agradou",
            "Desistiu / só pesquisando",
            REFUND_REASON,
            NO_REPLY_REASON,
            NEVER_REPLIED_REASON,
            INVALID_REASON,
            "Outro",
        ],
        "loss_placeholder": "Ex: queria o mesmo modelo com câmbio automático",
        "sale_kind": "venda de carros seminovos",
        "form_summary": "ver o que ele preencheu",
        "first_message": "Olá{nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Vi que você se interessou "
                         "pelos nossos carros! Me conta qual modelo você procura e se tem carro pra dar na troca, "
                         "que eu já te ajudo 😉",
        # aprovado pelo Icaro em 21/10/2026 (mesma pegada da 1ª mensagem manual)
        "auto_hello_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Vi que você se interessou "
                           "pelos nossos carros! Me conta qual modelo você procura e se tem carro pra dar na troca, "
                           "que eu já te ajudo 😉",
        # 🤖 follow-up automático (24h sem resposta): vazio = autofollow.DEFAULT_TEXT1 (fala de peça)
        "autofu_text1": "Oi! Passando pra saber se você ainda tem interesse no carro que conversamos. 🚗\n\n"
                        "🙂 Se tiver qualquer dúvida ou quiser agendar uma visita, me chama aqui que dou continuidade no atendimento.",
        # 📅 agendamentos ({nome}, {data}, {hora}, {carro}, {empresa}, {vendedor}); linha com dado vazio sai
        # 🌙 mensagem fora do horário: vazio = after_hours.DEFAULT_TEXT (fala de peça)
        "after_hours_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. 😊\n\n"
                            "No momento estamos fora do horário de atendimento ({horario}).\n\n"
                            "Já me conta aqui qual carro você procura e se tem carro pra dar na troca, que {retorno}, "
                            "assim que eu voltar, já te ajudo.\n\n"
                            "Só aguardar que te respondo! 🙏",
        "after_hours_detail_text": "",  # sem a versão "já disse a peça, o carro e o ano"
        "agenda_confirm_text": "{nome}, sua visita está confirmada! 🚗\n📅 {data} às {hora}\n🚘 {carro}\n"
                               "Qualquer imprevisto, é só me avisar por aqui 😉",
        "agenda_reminder_text": "Oi {nome}! Passando pra lembrar da sua visita hoje às {hora} pra ver o {carro}. Te espero aqui! 😉",
        "auto_hello_stage": "Em atendimento",  # formulário de carro não diz se vai comprar: o time já falou
    },
    # agência de marketing (vende serviço: tráfego, CRM, LPs…); os leads são empresas
    "agencia": {
        "top_sold": False,  # 📊 Dashboard sem "O que mais vendeu" (peças / carros dos clientes): agência não vende peça
        "store": "agência",  # textos de ⚙ Configurações dizem "a agência fechada", não "a loja"
        "form_items": False,  # 🤖 o formulário não traz peça/carro: a 1ª mensagem automática é uma só (sem {carro}/{peca})
        "label": "Agência de marketing",
        "loss_reasons": [
            "Preço",
            "Sem verba no momento",
            "Vai fazer interno",
            "Fechou com outra agência",
            "Timing / não é o momento",
            "Fora do perfil (faturamento abaixo do mínimo)",
            "Desistiu / só pesquisando",
            REFUND_REASON,
            NO_REPLY_REASON,
            NEVER_REPLIED_REASON,
            INVALID_REASON,
            "Outro",
        ],
        "loss_placeholder": "Ex: gostou da proposta, mas só tem verba a partir de março",
        "sale_kind": "contratação de serviços de marketing (mensalidade ou projeto)",
        "receipt_is_sale": False,  # a venda é o contrato assinado: comprovante de pagamento não vira venda
        "form_summary": "ver empresa, faturamento e verba",
        "first_message": "Olá{nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Vi que você pediu o diagnóstico "
                         "gratuito! Me conta rapidinho como a sua empresa vende hoje e onde quer crescer, "
                         "que eu já marco uma conversa com você 😉",
        "auto_hello_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Vi que você pediu o diagnóstico "
                           "gratuito! Me conta rapidinho como a sua empresa vende hoje e onde quer crescer, "
                           "que eu já marco uma conversa com você 😉",
        "auto_hello_stage": "Em atendimento",  # o formulário não diz se vai contratar: o comercial qualifica
        # etapas do funil de quem é criado nesse ramo (venda consultiva, com reuniões): qualquer mensagem
        # tira de "Lead sem conversa" pra "Em atendimento"; dali em diante quem move é o vendedor.
        # "Proposta enviada" é a etapa de oportunidade (funnel.NEGOTIATION_NAMES) e a Venda conta no
        # contrato assinado
        "stages": [
            ("Lead sem conversa", "", False, False),
            ("Em atendimento", "", False, False),
            ("Qualificado", "Qualified", False, False),
            ("R2 Agendada", "", False, False),
            ("Proposta enviada", "", False, False),
            ("Venda", "Purchase", True, False),
            # perdido em duas: antes da proposta (Lead perdido) e depois (Proposta perdida) — funnel.lost_stage
            ("Lead perdido", "", False, True),
            ("Proposta perdida", "", False, True),
        ],
        # clientes criados com o funil antigo: no start, etapa renomeada / tirada (os leads dela vão pra outra)
        # / criada (stage_added)
        "stage_renames": {"Lead": "Em atendimento", "Perdido": "Lead perdido"},
        "stage_added": ["Proposta perdida"],
        "stage_removed": {"Triagem (R1)": "Em atendimento"},
        # venda consultiva: Pipeline só com o filtro ⭐ Favoritas; Inbox sem "Venda a confirmar" e sem
        # "Follow-up interessado" (preço/comprovante), e a aba 🔥 vira 📄 Propostas (etapa Proposta enviada)
        "card_enxuto": True,  # card do Pipeline só com canal, ⏳ aguardando, dia e vendedor
        "consultive": True,
        "lead_profile": LEAD_PROFILE_AGENCIA,  # 📋 ficha do lead (empresa, faturamento, nichos, serviços vendidos)
        # menu: Equipe e WhatsApp numa aba só ("Equipe", com sub-abas) e Tráfego fora do Dashboard (aba própria)
        "menu_equipe_whatsapp": True,
        "menu_trafego": True,
        # textos dos recursos automáticos (todos desligados por padrão; se ligar, não falam de peça)
        "autofu_text1": "Oi! Passando pra saber se ainda faz sentido a gente conversar sobre o crescimento da sua empresa. 🚀\n\n"
                        "🙂 Se quiser marcar o diagnóstico ou tiver alguma dúvida, me chama aqui.",
        "after_hours_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. 😊\n\n"
                            "No momento estamos fora do horário de atendimento ({horario}).\n\n"
                            "Já me conta aqui o que a sua empresa vende e onde quer crescer, que {retorno}, "
                            "assim que eu voltar, já te respondo.\n\n"
                            "Só aguardar! 🙏",
        "after_hours_detail_text": "",
        "agenda_confirm_text": "{nome}, nossa reunião está confirmada! 📅 {data} às {hora}\n"
                               "Qualquer imprevisto, é só me avisar por aqui 😉",
        "agenda_reminder_text": "Oi {nome}! Passando pra lembrar da nossa reunião hoje às {hora}. Até já! 😉",
    },
    # clínica de harmonização facial (venda consultiva pelo WhatsApp, 3 frentes: paciente particular,
    # paciente modelo e mentoria). VENDA = consulta agendada com sinal pago; na mentoria, o fechamento
    "clinica": {
        "top_sold": False,
        "store": "clínica",
        # 🎯 frentes e rótulos (recurso "frentes"/"ficha_clinica"/"acesso_por_perfil"); ver services/ficha_clinica.py
        "fronts": ["Paciente particular", "Paciente modelo", "Mentoria"],
        "front_keywords": {"Mentoria": ("mentor",), "Paciente modelo": ("modelo",), "Paciente particular": ("particular",)},
        "mentoria_front": "Mentoria",  # frente com profissão e valor da mentoria na ficha (e perfil "comercial das mentoradas")
        "owner_label": "Doutora",
        "fronts_editable": False,
        "ficha_defaults": {
            "procedimentos": ["Full Face", "Preenchimento", "Bioestimulador", "Toxina", "Outro"],
            "objecoes": ["Preço", "Quer pensar", "Distância", "Medo", "Sem horário"],
        },
        "form_items": False,
        "label": "Clínica de harmonização facial",
        "loss_reasons": [
            "Preço / sem condição agora",
            "Vai pensar",
            "Foi para outra clínica",
            "Fora do perfil",
            "Desistiu / só pesquisando",
            "Não pagou o sinal",
            REFUND_REASON,
            NO_REPLY_REASON,
            NEVER_REPLIED_REASON,
            INVALID_REASON,
            "Outro",
        ],
        "loss_placeholder": "Ex: gostou, mas só consegue fechar no mês que vem",
        "sale_kind": "consulta com sinal pago (ou mentoria fechada)",
        "receipt_is_sale": False,  # a venda é a mensagem de confirmação do sinal (recurso "mensagens_gatilho")
        "form_summary": "ver o procedimento que procura",
        "first_message": "Olá{nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Me conta qual procedimento você "
                         "procura que eu já te ajudo 😊",
        "auto_hello_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Me conta qual procedimento você "
                           "procura que eu já te ajudo 😊",
        "auto_hello_stage": "Em contato",
        # etapas (uma lista só; as 3 frentes são filtro). Clínica: Novo → Em contato → Qualificado (MQL) →
        # Agendada (consulta marcada, sinal combinado = SQL) → Fechada (sinal confirmado = VENDA).
        # Mentoria: Novo → Em contato → Qualificado → Agendada (1ª reunião) → Negociação (reunião de
        # negociação) → Fechada (fechamento). Clínica pula "Negociação".
        "stages": [
            ("Novo", "", False, False),
            ("Em contato", "", False, False),
            ("Qualificado", "Qualified", False, False),
            ("Agendada", "", False, False),
            ("Negociação", "", False, False),
            ("Fechada", "Purchase", True, False),
            ("Perdida", "", False, True),
        ],
        "card_enxuto": True,
        "consultive": True,
        "menu_trafego": True,
        "autofu_text1": "Oi! Passando pra saber se ainda faz sentido a gente conversar sobre o seu procedimento. 😊\n\n"
                        "Se quiser agendar a consulta ou tiver alguma dúvida, me chama aqui.",
        "after_hours_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. 😊\n\n"
                            "No momento estamos fora do horário de respostas automáticas ({horario}), "
                            "mas já deixei sua mensagem anotada e {retorno} te respondo.\n\nÉ só aguardar! 🙏",
        "after_hours_detail_text": "",
        "agenda_confirm_text": "{nome}, sua consulta está agendada! 📅 {data} às {hora}\n"
                               "Qualquer imprevisto, é só me avisar por aqui 😉",
        "agenda_reminder_text": "Oi {nome}! Passando pra lembrar da sua consulta hoje às {hora}. Até já! 😉",
    },
}

# clínica odontológica (venda consultiva pelo WhatsApp). Parte do ramo "clinica" e troca o que é de dentista:
# frentes (serviços), motivos de perda, etapas (sem Negociação), textos e rótulos genéricos (sem Mentoria).
SEGMENTS["odontologia"] = {
    **SEGMENTS["clinica"],
    "label": "Clínica odontológica",
    "fronts": ["Avaliação Inicial", "Implantes", "Aparelho ortodôntico", "Limpeza", "Extração", "Lentes",
               "Clareamento", "Outros procedimentos"],
    "front_keywords": {
        "Avaliação Inicial": ("avaliacao",),
        "Implantes": ("implante",),
        "Aparelho ortodôntico": ("aparelho", "ortodont", "alinhador", "invisalign"),
        "Limpeza": ("limpeza",),
        "Extração": ("extracao", "siso"),
        "Lentes": ("lente", "faceta"),
        "Clareamento": ("clareamento",),
    },
    "mentoria_front": "",
    "owner_label": "Dono(a)",
    "fronts_editable": True,
    "ficha_defaults": {
        "procedimentos": ["Avaliação inicial", "Implante", "Aparelho fixo", "Aparelho estético / alinhador", "Limpeza",
                          "Extração", "Lente de porcelana", "Lente de resina", "Clareamento", "Outro"],
        "objecoes": ["Preço", "Quer pensar", "Medo de dentista", "Distância", "Sem horário", "Quer parcelar / convênio"],
        "dentistas": [],  # o admin cadastra os nomes em ⚙ Configurações (ficha do lead)
    },
    "loss_reasons": [
        "Preço / sem condição agora",
        "Vai pensar",
        "Foi para outra clínica",
        "Fora do perfil / região",
        "Desistiu / só pesquisando",
        "Não compareceu",
        REFUND_REASON,
        NO_REPLY_REASON,
        NEVER_REPLIED_REASON,
        INVALID_REASON,
        "Outro",
    ],
    "loss_placeholder": "Ex: gostou, mas só consegue fechar no mês que vem",
    "sale_kind": "avaliação agendada com sinal pago (ou tratamento fechado)",
    "form_summary": "ver o procedimento que procura",
    "first_message": "Olá{nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Me conta qual tratamento você "
                     "procura que eu já te ajudo 😊",
    "auto_hello_text": "Olá, {nome}! Tudo bem? Aqui é {vendedor}, da {empresa}. Me conta qual tratamento você "
                       "procura que eu já te ajudo 😊",
    "stages": [
        ("Novo", "", False, False),
        ("Em contato", "", False, False),
        ("Qualificado", "Qualified", False, False),
        ("Avaliação agendada", "", False, False),
        ("Fechada", "Purchase", True, False),
        ("Perdida", "", False, True),
    ],
    "autofu_text1": "Oi! Passando pra saber se ainda faz sentido a gente conversar sobre o seu tratamento. 😊\n\n"
                    "Se quiser agendar a avaliação ou tiver alguma dúvida, me chama aqui.",
    "agenda_confirm_text": "{nome}, sua avaliação está agendada! 📅 {data} às {hora}\n"
                           "Qualquer imprevisto, é só me avisar por aqui 😉",
    "agenda_reminder_text": "Oi {nome}! Passando pra lembrar da sua avaliação hoje às {hora}. Até já! 😉",
}

DEFAULT_SEGMENT = "autopecas"


def key_for(tenant) -> str:
    key = getattr(tenant, "segment", "") or DEFAULT_SEGMENT
    return key if key in SEGMENTS else DEFAULT_SEGMENT


def segment_for(tenant) -> dict:
    return SEGMENTS[key_for(tenant)]


def reword(text: str, tenant) -> str:
    """"loja" nos textos de ajuda vira a palavra do ramo (agência: "agência"); nos outros ramos fica igual."""
    import re

    store = segment_for(tenant).get("store")
    return re.sub(r"\bloja\b", store, text or "") if store else text


def shows_top_sold(tenant) -> bool:
    """Bloco "O que mais vendeu" (🔧 peças / 🚗 carros) no Dashboard: só nos ramos que vendem isso."""
    return segment_for(tenant).get("top_sold", True)


def loss_reasons(tenant) -> list:
    return segment_for(tenant)["loss_reasons"]


def key_for_lead(lead) -> str:
    """Ramo do cliente do lead, mesmo com o lead recém-criado (ainda sem lead.tenant carregado)."""
    tenant = lead.tenant
    if tenant is None and lead.tenant_id:
        from sqlalchemy.orm import object_session

        from app.models import Tenant

        session = object_session(lead)
        tenant = session.get(Tenant, lead.tenant_id) if session else None
    return key_for(tenant)
