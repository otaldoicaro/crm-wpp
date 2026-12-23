"""Recursos que se liga/desliga por cliente (tenant.features), pra quando um ajuste é só de
um CRM ("[Só Conexão]"). Vazio = o padrão do ramo (DEFAULTS_BY_SEGMENT); a tela /prazos grava
a escolha do cliente ("-" = nenhum ligado). Pra um recurso novo: acrescente em FEATURES e use
features.has(tenant, "chave") no código."""

from app import segments

FEATURES = {
    "pagamento_parcelado": "Venda parcelada: forma de pagamento, entrada e parcelas no lead (lidas também da conversa, ex: “60x 2.473,25”, “entrada de 6.700”)",
    "visita_negociando": "Visita marcada na loja leva o lead pra Negociando",
    "interessados_negociando": "🔥 Aba “Interessados” do Inbox mostra os leads que estão na etapa Negociando (ou Agendamento)",
    "agendamentos": "📅 A etapa Negociando passa a se chamar Agendamento (visita marcada na loja). Preço ou parcela "
                    "enviados não mudam mais a etapa; só a visita combinada leva pra Agendamento",
    "lead_frio": "❄️ Lead frio: 7 dias sem o cliente responder, o lead vai pra etapa Lead frio (em vez de ir pra Perdido)",
    "sem_espelhar_time_outro": "🔒 Contato marcado como Time ou Outro não é espelhado no CRM quando a conversa é no WhatsApp "
                               "de um ADMIN: as mensagens deixam de ser guardadas e a conversa some do Inbox, da busca e da "
                               "Auditoria pra todos. Evita ver conversa pessoal do gestor. No WhatsApp dos vendedores, Time/Outro "
                               "continua aparecendo. Desmarcar a etiqueta (ou desligar aqui) volta a mostrar o que já estava guardado",
    "sem_popup_outro_vendedor": "👥 Sem o aviso grande “Esse cliente também fala com…” ao abrir a conversa (fica só a faixa fina no topo)",
    "passar_troca_numero": "↪ Passar o lead pra outro vendedor já troca o WhatsApp de envio pro dele (sem a opção separada de "
                           "trocar o número)",
    "followup_automatico": "🤖 Follow-up automático: 24h sem resposta depois do preço → 1ª mensagem; mais 24h → 2ª; mais 6h → "
                           "Perdido · Não responde mais (só no horário de atendimento, textos abaixo)",
    "followup_so_24h": "🤖 Follow-up automático só de 24h: a gente chamou o cliente e ele não respondeu em 24h → 1 mensagem "
                       "(qualquer assunto). Sem 2ª mensagem e sem Perdido automático (no horário de atendimento, texto abaixo)",
    "mensagem_fora_horario": "🌙 Mensagem fora do horário: o cliente escreveu com a loja fechada → resposta automática do "
                             "WhatsApp do vendedor pedindo o que ele precisa e avisando que voltamos “amanhã cedo” (texto abaixo)",
    "funil_manual": "✋ Funil manual (venda consultiva): o CRM só passa Lead sem conversa → Novo → Em atendimento. "
                    "Qualificado, Ganho e Perdido pelas frases da conversa viram 💡 sugestão pro vendedor confirmar; "
                    "preço enviado não leva pra Negociando; comprovante vira “confirmar venda” (não fecha sozinho); "
                    "sem Perdido automático por 7 dias parado",
    "sem_passar_lead": "🚫 Sem passar lead pra outro vendedor: some a opção “Passar pra” da conversa, da ficha do lead e do "
                       "“Selecionar várias” (cada lead fica com quem atendeu)",
    "passar_so_na_ficha": "↪ Passar o lead pra outro vendedor só em “📋 Ver status do lead” (some do “⋯ Mais” e do clique "
                          "direito da conversa no Inbox)",
    "auditoria_no_dashboard": "🔎 Auditoria vira uma aba do Dashboard (no fim das abas), em vez de ficar no menu de cima",
    "tarefa_pos_visita": "📅➜✅ Depois da visita na loja: ao marcar ✅ Veio, cria a tarefa “Follow-up da visita” pro dia "
                         "seguinte; ao marcar ❌ Não veio, cria “Chamar o cliente pra remarcar a visita” pro mesmo dia "
                         "(pro vendedor do agendamento; precisa de 📅 Agendamentos e ✅ Tarefas ligados)",
    "tarefas": "✅ Tarefas: na conversa e na ficha do lead dá pra criar uma tarefa com data (ex: fazer follow-up); a aba ✅ Tarefas "
               "mostra as de hoje, atrasadas e futuras, e no dia aparece o aviso no menu",
    "dash_mql": "🎯 Faixas de MQL no Dashboard: aba com quantos leads responderam cada faixa de faturamento, quais "
                "campanhas trouxeram cada faixa e a lista dos leads pra filtrar (faturamento, investimento, plataforma, campanha)",
    "instagram_separado": "📸 Instagram separado: o Direct do Instagram fica numa aba própria do menu (📸 Instagram), fora do "
                          "Inbox do WhatsApp, do Pipeline e do Dashboard, até alguém clicar em ➡️ Virar lead. Conversa vazia "
                          "(reação a story, por exemplo) não aparece",
    "bing_ads": "📊 Bing (Microsoft Advertising) no Tráfego: em ⚙ Configurações → Integrações aparece o script que manda o gasto, "
                "as impressões e os cliques das campanhas do Bing pro 📊 Tráfego, junto com os leads de cada campanha",
    "funil_custos": "💰 Custos no funil do Dashboard: custo por lead, por qualificado, por proposta e por venda (investimento "
                    "de todas as plataformas no período), um funil só dos MQLs (MQL → proposta → venda) e quantos leads e "
                    "MQLs entraram em cada faixa de faturamento",
    "empresas": "🏢 Empresas no Pipeline: no status do lead dá pra juntar o contato ao card de outra pessoa da mesma empresa "
                "(ex: quem chamou passou o número do sócio). O card mostra os contatos juntos e conta como um lead só",
    "dash_agencia": "📊 Dashboard de agência: Leads = todos que entraram · Qualificados = faturamento a partir de R$ 100 mil (Meta: R$ 50 mil) ou "
                    "investimento a partir de R$ 3 mil (formulário ou Leadster) · Propostas = chegou em Proposta Enviada ou depois · "
                    "Vendas = fechou",
    "lixeira_apaga": "🗑️ Lixeira com prazo: lead excluído fica na Lixeira por 30 dias (dá pra restaurar) e depois é apagado de vez, "
                     "com a conversa",
    "sem_prazos": "⏰ Sem alertas de prazo (venda longa): some o “⏰ há X dias na etapa”, o “📞 follow-up · sem resposta” e o "
                  "“pode marcar Perdido” dos cards e das conversas, e esses leads saem dos filtros de atrasados",
    "tentativas_contato": "📞 1º, 2º e 3º contato: mostra no card do Pipeline (etapas antes de Qualificado) e no topo da "
                          "conversa quantas vezes o time chamou o cliente sem resposta (um por dia; o botão “+ tentativa” "
                          "conta ligação ou e-mail). Zera quando o cliente responde",
    "transcrever_audios": "🎙️ Transcrever os áudios do WhatsApp (o texto aparece embaixo do áudio e entra nas regras "
                          "automáticas e na busca). Custo no Groq: ~US$ 0,04 por hora de áudio",
    "vendedor_ve_todos": "👥 Todo vendedor vê as conversas dos leads dos colegas, com o filtro de vendedor igual ao do "
                         "admin. Ao abrir o Inbox o filtro já vem marcado nele mesmo (desmarcando, vê a equipe toda). "
                         "Grupos e contatos Time/Outro continuam só de cada um",
    "frentes": "🎯 Frentes (linhas de serviço): cada lead tem uma frente (ex: Paciente particular, Paciente modelo, Mentoria). "
               "Vira filtro no Pipeline, no Inbox e no Tráfego. A frente da campanha é confirmada uma vez no painel "
               "do Tráfego e vale pra todo lead que chegar por ela",
    "mensagens_gatilho": "💬 Mensagens-gatilho: duas mensagens cadastradas movem o lead sozinhas quando a equipe as envia na "
                         "conversa. 1ª (valor da consulta + sinal) → etapa Agendada (SQL); 2ª (confirmação do sinal) → "
                         "Fechada (venda). Os textos ficam em ⚙ Configurações",
    "ficha_clinica": "📋 Ficha do lead da clínica: o que procura, objeção, procedimento fechado, valor da consulta e do tratamento, "
                     "anotação e, na mentoria, profissão e valor da mentoria. As listas de procedimentos e objeções o admin edita em "
                     "⚙ Configurações → Funil e prazos",
    "acesso_por_perfil": "🔐 Perfis de acesso: cada pessoa tem um perfil (doutora, comercial, comercial nova, comercial das mentoradas, "
                         "social media, agência) que limita no servidor o que abre e quais conversas, fichas, anotações, áudios e fotos "
                         "enxerga. Quem administra é o admin da agência, no painel Acessos",
    "alerta_quebra_meta": "🚨 Alerta de diferença no Tráfego: compara as conversas iniciadas que o Meta conta com as pessoas que "
                          "realmente chegaram no WhatsApp, por campanha e conjunto, e avisa quando passa do limite (padrão 20%). "
                          "Só aparece no painel de Tráfego",
    "criativos_hook_retencao": "🎬 Hook, retenção e seguidores por anúncio (no Tráfego e nos Criativos). Hook = vistas de 3 s ÷ "
                               "impressões; retenção = quem viu até o fim (ou 15 s) ÷ vistas de 3 s; seguidores = os que o Meta "
                               "atribui ao anúncio",
    "relatorio_funil": "📋 Relatório do funil: o resumo que a clínica manda no grupo (investimento, valor por lead, leads da agência e da "
                       "clínica, agendamento, comparecimento, fechamento, faturamento por dentista e ticket médio), calculado do CRM, "
                       "com botão pra copiar o texto. Aparece na Visão geral e no Tráfego; dá pra lançar à mão períodos de antes do CRM",
    "filtro_trafego_pago": "📣 Filtro “Tráfego pago (Meta + Google)” no Dashboard: mostra só os leads (e o investimento) de quem chegou "
                           "por anúncio do Meta ou do Google, sem orgânico nem direto. Fica na lista de canais da Visão geral e do Tráfego",
    "menu_lateral": "🧭 Menu lateral escuro no lugar do menu de cima, com só o que o perfil de cada pessoa abre; o lead abre num painel "
                    "ao lado do funil (sem trocar de página) e o funil ganha filtros rápidos (precisam de resposta, MQL, SQL, "
                    "público frio e quente, pelo nome da campanha)",
    "instagram_perfil": "📸 Instagram do perfil: seguidores, quantos vieram pelos anúncios (gerenciador) e quantos são orgânicos "
                        "(Meta Business), alcance e crescimento por dia. Usa a mesma conta de anúncios; precisa da permissão "
                        "de insights do Instagram no token do Meta",
    "uazapi": "📱 WhatsApp pela UAZAPI (pago, cobrado por número conectado): na tela WhatsApp o admin pode passar cada "
              "número do Evolution pra UAZAPI (🔁 Passar pro UAZapi) e ler o QR code de novo; as conversas continuam as "
              "mesmas. Precisa da conta da UAZAPI configurada no servidor",
}
# ⚙ Configurações → ⚙️ Recursos: os recursos agrupados por assunto (o que faltar aqui cai em "Outros")
GROUPS = [
    ("🧭 Funil e etapas", ["funil_manual", "visita_negociando", "agendamentos", "tarefa_pos_visita", "lead_frio", "sem_prazos", "tentativas_contato"]),
    ("📱 WhatsApp", ["uazapi"]),
    ("🎯 Frentes e gatilhos", ["frentes", "mensagens_gatilho", "ficha_clinica", "acesso_por_perfil", "alerta_quebra_meta", "criativos_hook_retencao", "menu_lateral", "instagram_perfil", "relatorio_funil", "filtro_trafego_pago"]),
    ("💬 Conversas e Inbox", ["interessados_negociando", "sem_popup_outro_vendedor", "transcrever_audios", "sem_espelhar_time_outro", "instagram_separado"]),
    ("👥 Vendedores", ["vendedor_ve_todos", "sem_passar_lead", "passar_troca_numero", "passar_so_na_ficha"]),
    ("🤖 Mensagens automáticas pro cliente", ["followup_automatico", "followup_so_24h", "mensagem_fora_horario"]),
    ("💰 Venda e pagamento", ["pagamento_parcelado"]),
    ("📊 Dashboard e telas", ["auditoria_no_dashboard", "dash_agencia", "dash_mql", "funil_custos", "bing_ads", "tarefas", "empresas"]),
    ("🗑️ Lixeira", ["lixeira_apaga"]),
]


# Blocos de ⚙ Configurações que não são liga/desliga, mas só aparecem no CRM que usa (ou que pediu pra ver)
BLOCKS = {
    "proximo_contato": "📅 Próximo contato obrigatório (aba Funil e prazos)",
    "selos_campanha": "🤝 Selos de campanha (aba Funil e prazos)",
    "etiquetas_venda": "🏷️ Etiquetas do WhatsApp que contam como venda (aba Funil e prazos)",
    "msg_formulario": "🤖 Mensagem automática pro lead do formulário (aba Mensagens automáticas)",
}
# Recursos de infraestrutura: ficam fora da tela (liga/desliga só pelo scripts.recurso)
SCREEN_HIDDEN = {"uazapi"}


def _in_use(tenant, key: str) -> bool:
    """Bloco que o cliente já usa aparece sempre (esconder não pode apagar o que está valendo)."""
    if key == "proximo_contato":
        return bool(getattr(tenant, "require_next_step", False))
    if key == "selos_campanha":
        return bool((getattr(tenant, "campaign_tags", "") or "").strip())
    if key == "etiquetas_venda":
        return bool((getattr(tenant, "wa_sale_labels", "") or "").strip())
    if key == "msg_formulario":
        return bool(getattr(tenant, "auto_hello_enabled", False) or (getattr(tenant, "auto_hello_text", "") or "").strip()
                    or (getattr(tenant, "auto_hello_generic_text", "") or "").strip())
    return False


def menu(tenant) -> set:
    """Chaves (recursos e blocos) que aparecem em ⚙ Configurações deste cliente: as que ele pediu pra ver
    (tenant.features_menu, gravado pelo scripts.recurso) + as ligadas/em uso. As dos outros clientes nem aparecem."""
    shown = {k for k in (getattr(tenant, "features_menu", "") or "").split(",") if k in FEATURES or k in BLOCKS}
    shown |= enabled(tenant)
    shown |= {k for k in BLOCKS if _in_use(tenant, k)}
    return shown - SCREEN_HIDDEN


def shows(tenant, key: str) -> bool:
    return key in menu(tenant)


def store_menu(keys) -> str:
    keys = set(keys)
    return ",".join([k for k in FEATURES if k in keys] + [k for k in BLOCKS if k in keys])


def grouped(tenant=None) -> list:
    """[(assunto, [chaves])] na ordem da tela, com o que não está em GROUPS no fim ("Outros").
    Com o cliente: só os recursos que aparecem pra ele (menu)."""
    allowed = menu(tenant) if tenant is not None else set(FEATURES)
    seen = {k for _, keys in GROUPS for k in keys}
    groups = [(name, [k for k in keys if k in FEATURES and k in allowed]) for name, keys in GROUPS]
    rest = [k for k in FEATURES if k not in seen and k in allowed]
    return [g for g in groups if g[1]] + ([("Outros", rest)] if rest else [])


def store_from_screen(tenant, checked) -> str:
    """Salvar a aba ⚙️ Recursos: só mexe no que aparece na tela; o resto (escondido) fica como estava."""
    shown = {k for k in menu(tenant) if k in FEATURES}
    keep = enabled(tenant) - shown
    return store(keep | (set(checked) & shown))


DEFAULTS_BY_SEGMENT = {
    "seminovos": ("pagamento_parcelado", "visita_negociando"),
    "clinica": ("funil_manual", "lixeira_apaga", "frentes", "mensagens_gatilho", "ficha_clinica", "acesso_por_perfil", "alerta_quebra_meta", "criativos_hook_retencao", "menu_lateral", "instagram_perfil"),
    "odontologia": ("funil_manual", "lixeira_apaga", "frentes", "mensagens_gatilho", "ficha_clinica", "acesso_por_perfil", "alerta_quebra_meta", "criativos_hook_retencao", "menu_lateral", "instagram_perfil"),
    "agencia": ("funil_manual", "interessados_negociando", "lixeira_apaga", "sem_prazos", "tentativas_contato"),
}


def enabled(tenant) -> set:
    raw = (getattr(tenant, "features", "") or "").strip()
    if not raw:
        return set(DEFAULTS_BY_SEGMENT.get(segments.key_for(tenant), ()))
    return {k for k in raw.split(",") if k in FEATURES}


def has(tenant, key: str) -> bool:
    return tenant is not None and key in enabled(tenant)


def store(keys) -> str:
    """Valor pra gravar em tenant.features a partir das chaves marcadas na tela."""
    chosen = [k for k in FEATURES if k in set(keys)]
    return ",".join(chosen) or "-"
