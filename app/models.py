from __future__ import annotations

import datetime
import uuid
from typing import Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import event
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime.datetime:
    return datetime.datetime.utcnow()


class Tenant(Base):
    """Um cliente da agência. Cada tenant tem seus próprios usuários, leads e números."""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(120))
    subdomain: Mapped[str] = mapped_column(String(63), unique=True, index=True)
    # domínio próprio do cliente (ex: crm.novaviseu.com.br), apontado pro nosso servidor; vazio = só subdomínio
    custom_domain: Mapped[str] = mapped_column(String(253), default="", index=True)
    # identidade visual do painel (chave de app/themes.py, ex: "junta", "novaviseu")
    theme: Mapped[str] = mapped_column(String(40), default="junta")
    # ramo do cliente (chave de app/segments.py, ex: "autopecas", "seminovos"): motivos de perda,
    # frases das sugestões de etapa e textos de exemplo
    segment: Mapped[str] = mapped_column(String(40), default="autopecas")
    # recursos ligados só pra este cliente (app/features.py); vazio = padrão do ramo
    features: Mapped[str] = mapped_column(String(300), default="")
    # o que aparece em ⚙ Configurações deste cliente (app/features.py → menu): recursos e blocos que ele usa.
    # Vazio = só o que já está ligado/em uso. Recurso de outro cliente nem aparece aqui.
    features_menu: Mapped[str] = mapped_column(Text, default="")
    # segredo do link de convite (/convite/{token}) pra vendedor criar o próprio login; vazio = sem link
    invite_token: Mapped[str] = mapped_column(String(40), default="", index=True)
    # contas de anúncio do Meta deste cliente ("123,456", sem o act_): descobertas sozinhas pelos
    # anúncios dos leads, ou preenchidas no Dashboard. Os gastos são buscados dessas contas.
    meta_ad_accounts: Mapped[str] = mapped_column(String(300), default="")
    # 📤 eventos do CRM pro Meta (API de Conversões), SEMPRE do próprio cliente: pixel/conjunto de
    # dados conferido como das contas de anúncio dele (meta_capi_checked_at) e token gerado nesse pixel
    meta_pixel_id: Mapped[str] = mapped_column(String(40), default="")
    meta_capi_token: Mapped[str] = mapped_column(Text, default="")
    meta_capi_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    meta_capi_test_code: Mapped[str] = mapped_column(String(40), default="")  # modo teste (Gerenciador de Eventos)
    meta_capi_checked_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # conta do WhatsApp no Meta (WABA): com ela, lead de clique pro WhatsApp vai como "business_messaging"
    # (o formato que deixa otimizar a campanha de mensagem pela venda); conferida pelo conjunto de dados
    meta_waba_id: Mapped[str] = mapped_column(String(40), default="")
    # token só pro WhatsApp (opcional): o do pixel sai do Gerenciador de Eventos e não tem as permissões
    # de WhatsApp; o do WhatsApp sai de um app do cliente e pode não ler o pixel. Vazio = usa o do pixel
    meta_wa_token: Mapped[str] = mapped_column(Text, default="")
    # follow-up: depois de quantas horas sem o cliente responder a nossa última mensagem o lead
    # aparece como "📞 follow-up". E se o time precisa agendar o próximo contato dos leads em
    # Qualificado/Negociando (bom pra venda mais longa, ex: serviços). Configurável em /prazos.
    followup_hours: Mapped[int] = mapped_column(Integer, default=24)
    # 🤖 follow-up automático (services/autofollow.py): desde quando vale e os 2 textos (vazio = padrão)
    autofu_since: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    autofu_text1: Mapped[str] = mapped_column(Text, default="")
    autofu_text2: Mapped[str] = mapped_column(Text, default="")
    # 🌙 mensagem fora do horário (services/after_hours.py): texto do cliente (vazio = padrão do ramo)
    after_hours_text: Mapped[str] = mapped_column(Text, default="")
    after_hours_detail_text: Mapped[str] = mapped_column(Text, default="")  # quem já disse peça, carro e ano
    # 🏷️ etiquetas do WhatsApp Business que contam como venda (nomes separados por vírgula; services/wa_labels.py)
    wa_sale_labels: Mapped[str] = mapped_column(Text, default="")
    # 🤝 selos de campanha (services/campaign_tags.py): "SIGLA = Selo" por linha, ex: "PARC = 🤝 PARCEIROS"
    campaign_tags: Mapped[str] = mapped_column(Text, default="")
    # 📅 agendamentos (recurso "agendamentos", services/agenda.py): textos pro cliente (vazio = padrão do ramo)
    # e com quantas horas de antecedência sai o lembrete (0 = sem lembrete)
    agenda_confirm_text: Mapped[str] = mapped_column(Text, default="")
    agenda_reminder_text: Mapped[str] = mapped_column(Text, default="")
    agenda_reminder_hours: Mapped[int] = mapped_column(Integer, default=4)
    # horário comercial (tempo de atendimento "só em horário comercial"), ex:
    # "seg-sex 07:30-17:30; sab 09:00-16:00" (dia sem horário = fechado). Configurável em /prazos
    business_hours: Mapped[str] = mapped_column(String(200), default="seg-sex 07:30-17:30; sab 09:00-16:00")
    require_next_step: Mapped[bool] = mapped_column(Boolean, default=False)
    # 🤖 1ª mensagem automática pro lead do formulário que não chamou no WhatsApp: sai do WhatsApp
    # do vendedor do rodízio depois de X minutos, e o lead vai pra Qualificado (services/first_contact.py).
    # Texto vazio = o padrão (first_contact.DEFAULT_TEXT). Configurável em /prazos.
    auto_hello_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_hello_minutes: Mapped[int] = mapped_column(Integer, default=3)
    # 📤 números de disparo: no máximo X primeiras mensagens por número por dia
    dispatch_daily_limit: Mapped[int] = mapped_column(Integer, default=30)
    auto_hello_text: Mapped[str] = mapped_column(Text, default="")
    # pra quem não disse a peça/carro no formulário; vazio = a 1ª mensagem do ramo (segments first_message)
    auto_hello_generic_text: Mapped[str] = mapped_column(Text, default="")
    # 📋 ficha da clínica (recurso "ficha_clinica"): listas editáveis de procedimentos e objeções (JSON; vazio = padrão)
    ficha_opcoes: Mapped[str] = mapped_column(Text, default="")
    # 📸 perfil do Instagram do cliente (recurso "instagram_perfil"): achado sozinho pela conta de anúncios
    instagram_account_id: Mapped[str] = mapped_column(String(40), default="")
    instagram_username: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    users: Mapped[list["User"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    leads: Mapped[list["Lead"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    stages: Mapped[list["PipelineStage"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    whatsapp_numbers: Mapped[list["WhatsAppNumber"]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )


class User(Base):
    """Atendente ou admin dentro de um tenant."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("tenant_id", "email", name="uq_user_tenant_email"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="agent")  # admin | agent
    # "só visualização" (demonstração): vê tudo como admin, mas não altera nada (main.py bloqueia)
    read_only: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 🔐 perfil de acesso (recurso "acesso_por_perfil", services/access.py): agencia | dona | comercial | comercial_nova |
    # comercial_mentoria | social. access_from = "só a partir de" (UTC) do comercial_nova. Só o admin da agência muda
    access_profile: Mapped[str] = mapped_column(String(30), default="")
    access_from: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # pediu acesso pela tela de login e ainda espera um admin aprovar (fica is_active=False até lá)
    pending_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    # a partir de quando contam as "não lidas" desta pessoa (1ª vez que abriu o Inbox com essa função)
    inbox_seen_from: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # removido da equipe (saiu da empresa): some da tela Equipe, não entra, sai do rodízio.
    # O cadastro fica (histórico de quem atendeu/enviou), e dá pra restaurar em "Removidos".
    removed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    accepting_leads: Mapped[bool] = mapped_column(Boolean, default=True)  # pausa individual na fila
    # admin só entra no rodízio se alguém ligar na mão (e confirmar): quando foi confirmado
    rodizio_confirmed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    max_open_leads: Mapped[int] = mapped_column(Integer, default=0)  # 0 = sem limite
    # ½ rodízio pela metade (Equipe): recebe 1 lead a cada 2 vezes que seria a vez dele.
    # rodizio_skip = a próxima vez dele conta (a anterior foi pulada)
    rodizio_half: Mapped[bool] = mapped_column(Boolean, default=False)
    rodizio_skip: Mapped[bool] = mapped_column(Boolean, default=False)
    # % do rodízio (Equipe): quanto dos leads do rodízio vai pra ele (ex: 20 = 20%). 0 = parte igual
    # (a média de quem tem %). rodizio_credit = a conta do revezamento por peso (distribution.take_turn)
    rodizio_peso: Mapped[int] = mapped_column(Integer, default=0)
    rodizio_credit: Mapped[int] = mapped_column(Integer, default=0)
    # 🏖 de folga (Equipe): sai do rodízio, e quem escreve no WhatsApp dele vai pra um vendedor que está
    # trabalhando (fora contato Time/Outro). Volta com "Trabalhando"; os leads repassados ficam com quem atendeu
    on_leave: Mapped[bool] = mapped_column(Boolean, default=False)
    # vendedor que pode passar lead pra outro vendedor (ex: SDR); admin sempre pode. Liga em Equipe
    can_transfer: Mapped[bool] = mapped_column(Boolean, default=False)
    # 👥 equipe de vendedores (SellerTeam, montada em Equipe): quem é da mesma equipe vê e responde as
    # conversas dos colegas no Inbox. Vazio = fora de equipe (vê só as dele)
    team_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    tenant: Mapped["Tenant"] = relationship(back_populates="users")


class WhatsAppNumber(Base):
    """Um número de WhatsApp conectado ao tenant. Dois tipos (`provider`):
    - "cloud_api": API oficial da Meta (usa waba_phone_number_id + access_token)
    - "evolution": Evolution API não-oficial, pareada por QR code (usa evolution_instance);
      o número continua funcionando no app nativo do celular ao mesmo tempo.
    - "instagram": Direct do Instagram (services/instagram.py), sem telefone: nunca manda WhatsApp."""

    __tablename__ = "whatsapp_numbers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    label: Mapped[str] = mapped_column(String(120))
    phone_number: Mapped[str] = mapped_column(String(30))  # E.164, ex: +5511999999999
    waba_phone_number_id: Mapped[str] = mapped_column(String(60), default="")  # id do número na Cloud API
    waba_business_account_id: Mapped[str] = mapped_column(String(60), default="")
    access_token: Mapped[str] = mapped_column(Text, default="")  # token do sistema/app da Meta
    verify_token: Mapped[str] = mapped_column(String(120), default="")  # usado no handshake do webhook
    provider: Mapped[str] = mapped_column(String(20), default="cloud_api")  # cloud_api | evolution | uazapi | instagram
    evolution_instance: Mapped[str] = mapped_column(String(80), default="", index=True)
    # último estado conhecido da conexão (Evolution): open | connecting | close
    connection_state: Mapped[str] = mapped_column(String(20), default="")
    # vendedor dono do número (o WhatsApp do celular dele). Lead que chega nesse
    # número vai direto pra ele; vazio = número compartilhado, entra no rodízio.
    owner_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # conta do WhatsApp no Meta (WABA) deste número e o conjunto de dados dela: com eles, venda/oportunidade
    # de lead de clique pro WhatsApp vai como conversa de WhatsApp (dá pra otimizar a campanha pela venda).
    # Conferido no Meta: o WABA tem que ter ESTE telefone (meta_waba_checked_at)
    meta_waba_id: Mapped[str] = mapped_column(String(40), default="")
    meta_dataset_id: Mapped[str] = mapped_column(String(40), default="")
    meta_waba_checked_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    meta_waba_error: Mapped[str] = mapped_column(String(500), default="")  # por que não conferiu (aparece na tabela)
    # último clique do link rotativo (/go/{tenant}) mandado pra este número
    # quando alguém clicou Desconectar (sessão nova, com QR): por um tempo o CRM não volta pra sessão antiga
    reset_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    last_routed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 📱 passando pra UAZapi: a instância nova já existe, mas o vendedor ainda não leu o QR. Até ler, o
    # Evolution continua recebendo e enviando por este número (nada fica sem atendimento no meio)
    migrating: Mapped[bool] = mapped_column(Boolean, default=False)
    # 🛡️ automáticas (1ª do formulário, follow-up, fora do horário) paradas até esta hora (services/antiban.py)
    auto_paused_until: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # 📤 número de disparo: só manda a 1ª mensagem pros leads do formulário (rodízio entre eles); fica fora
    # do link /go e do rodízio de vendedor. Com algum marcado, o WhatsApp do vendedor/loja nunca faz 1º contato
    dispatch: Mapped[bool] = mapped_column(Boolean, default=False)
    # 📸 conta do Instagram (provider="instagram", services/instagram.py): quando o token foi renovado
    token_renewed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    tenant: Mapped["Tenant"] = relationship(back_populates="whatsapp_numbers")
    owner: Mapped[Optional["User"]] = relationship()


    @property
    def qr_based(self) -> bool:
        """WhatsApp conectado lendo QR code (Evolution ou UAZapi): pode cair, então o estado da conexão importa."""
        return self.provider in ("evolution", "uazapi")

class PipelineStage(Base):
    """Etapa do funil comercial (ex: Novo, Em atendimento, Qualificado, Ganho, Perdido)."""

    __tablename__ = "pipeline_stages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    order: Mapped[int] = mapped_column(Integer, default=0)
    is_won: Mapped[bool] = mapped_column(Boolean, default=False)  # etapa terminal de ganho
    is_lost: Mapped[bool] = mapped_column(Boolean, default=False)  # etapa terminal de perda
    # nome do evento a disparar pro Meta/Google quando um lead ENTRA nesta etapa
    # (ex: "Lead", "Qualified", "Purchase"). Vazio = não dispara nada nesta etapa.
    conversion_event_name: Mapped[str] = mapped_column(String(60), default="")
    # prazo pra ficar nesta etapa (horas; 0 = sem prazo). Passou: "⏰ parado" no card
    sla_hours: Mapped[int] = mapped_column(Integer, default=0)

    tenant: Mapped["Tenant"] = relationship(back_populates="stages")


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(160), default="")
    phone: Mapped[str] = mapped_column(String(30), default="", index=True)
    email: Mapped[str] = mapped_column(String(255), default="")
    source: Mapped[str] = mapped_column(String(30), default="site_form")  # whatsapp | site_form
    stage_id: Mapped[Optional[str]] = mapped_column(ForeignKey("pipeline_stages.id"), nullable=True, index=True)
    assigned_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    whatsapp_number_id: Mapped[Optional[str]] = mapped_column(ForeignKey("whatsapp_numbers.id"), nullable=True)
    # 🔒 não espelhar: a conversa com esse contato não é guardada nem mostrada no CRM (conversa pessoal)
    no_mirror: Mapped[bool] = mapped_column(Boolean, default=False)
    deal_value: Mapped[Optional[float]] = mapped_column(nullable=True)  # valor fechado, preenchido na etapa "Ganho"
    loss_reason: Mapped[str] = mapped_column(String(255), default="")  # motivo (lista do ramo do cliente, app/segments.py)
    loss_detail: Mapped[str] = mapped_column(Text, default="")  # o que houve, escrito pelo vendedor
    # etiqueta do contato: "" = lead normal | "cliente" = já é cliente | "outro" = não é venda
    # (fornecedor, conhecido...): "outro" sai do Pipeline e das métricas, a conversa continua no Inbox
    tag: Mapped[str] = mapped_column(String(20), default="", index=True)
    # 🎯 frente (recurso "frentes"): "Paciente particular" | "Paciente modelo" | "Mentoria" | "" (ainda sem frente)
    front: Mapped[str] = mapped_column(String(30), default="", index=True)
    # grupo de WhatsApp (phone = "<id>@g.us"): só aparece no Inbox — não é lead, não entra
    # no Pipeline, Dashboard, rodízio nem em "Não respondidas"
    is_group: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # tempos de atendimento (preenchidos a cada mensagem; leads antigos calculados no start):
    # 1º atendimento = first_response_at - created_at; "sem interação" = agora - last_outbound_at
    first_response_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    last_inbound_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    last_outbound_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    # última mensagem nossa escrita por uma PESSOA (CRM ou celular). A automática (fora do horário, follow-up
    # automático, lembrete da visita, 1ª mensagem do formulário) não conta: a conversa continua não lida
    # e "aguardando resposta" até alguém do time responder
    last_reply_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    # negócios (recompra): cada card é um negócio. contact_id = id do 1º negócio da pessoa (vazio
    # no 1º); deal_number = 1ª, 2ª, 3ª... oportunidade. A conversa do WhatsApp fica sempre no
    # negócio mais recente; os anteriores guardam etapa, valor e quando fecharam.
    # follow-up: quando entrou na etapa atual; quantas mensagens nossas seguidas sem resposta
    # do cliente; último valor que o time mandou (detectado na mensagem); próximo contato agendado
    stage_entered_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    unanswered_outs: Mapped[int] = mapped_column(Integer, default=0)
    quoted_value: Mapped[Optional[float]] = mapped_column(nullable=True)
    # venda parcelada (recurso "pagamento_parcelado", ex: seminovos): "avista" | "parcelado" | "";
    # entrada (0 = sem entrada), quantidade e valor da parcela. deal_value continua o preço do carro.
    pay_mode: Mapped[str] = mapped_column(String(20), default="")
    down_payment: Mapped[Optional[float]] = mapped_column(nullable=True)
    installments: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    installment_value: Mapped[Optional[float]] = mapped_column(nullable=True)
    # 📞 resumo das ligações do WhatsApp (services/calls.refresh) pro card e o topo da conversa
    calls_total: Mapped[int] = mapped_column(Integer, default=0)
    calls_answered: Mapped[int] = mapped_column(Integer, default=0)
    calls_seconds: Mapped[int] = mapped_column(Integer, default=0)
    last_call_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    quoted_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # 📞 tentativas de contato (recurso "tentativas_contato"): 1º, 2º, 3º contato = dias diferentes em que
    # o time chamou (mensagem ou "+ tentativa" na conversa) sem o cliente responder. Zera quando ele responde.
    contact_attempts: Mapped[int] = mapped_column(Integer, default=0)
    contact_attempt_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # uma linha por tentativa da rodada atual: "quando ISO|canal|observação|quem" (zera junto com a contagem)
    contact_log: Mapped[str] = mapped_column(Text, default="")
    next_action_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    next_action_note: Mapped[str] = mapped_column(String(255), default="")
    # comprovante de pagamento que o cliente mandou (lido pela IA): o vendedor confirma a venda
    receipt_message_id: Mapped[str] = mapped_column(String(32), default="")
    receipt_amount: Mapped[Optional[float]] = mapped_column(nullable=True)
    receipt_info: Mapped[str] = mapped_column(String(255), default="")  # "PIX · 07/10 14:32 · de Fulano"
    receipt_status: Mapped[str] = mapped_column(String(12), default="")  # pending | auto (Ganho pelo comprovante, valor a conferir) | confirmed | dismissed
    receipt_candidates: Mapped[str] = mapped_column(String(120), default="")  # outros valores lidos ("400.0,40.0")
    # comprovantes já contados no valor da venda, um por linha "valor|PIX · 07/10 14:32 · de Fulano":
    # cliente que compra mais de um item e paga separado tem os comprovantes somados (sem contar 2x o mesmo)
    receipt_log: Mapped[str] = mapped_column(Text, default="")
    # sugestão de etapa lida nas mensagens (services/suggestions.py), o vendedor confirma ou descarta:
    # qualificado | ganho | perdido | outro; o trecho que disparou; motivo de perda sugerido
    suggest_kind: Mapped[str] = mapped_column(String(12), default="")
    suggest_text: Mapped[str] = mapped_column(String(255), default="")
    suggest_loss_reason: Mapped[str] = mapped_column(String(80), default="")
    suggest_dismissed: Mapped[str] = mapped_column(String(60), default="")  # tipos já descartados neste negócio
    contact_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    deal_number: Mapped[int] = mapped_column(Integer, default=1)
    closed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)  # virou Ganho/Perdido
    # etapa mais avançada que o lead já alcançou (ordem da etapa). Um lead "Perdido" depois de
    # negociar continua contando como negociação no funil do Dashboard.
    reached_order: Mapped[int] = mapped_column(Integer, default=0)
    # "✓ Encerrar atendimento" (ou o vendedor reagiu à mensagem do cliente pelo celular): o que o
    # cliente mandou até aqui não precisa de resposta, então não conta como "aguardando"
    settled_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    settled_by_user_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # última vez que o vendedor do lead viu a conversa (abriu no CRM ou leu no celular)
    seen_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # o que a pessoa preencheu nos formulários (LP/site), um bloco por envio, mais recente primeiro
    form_details: Mapped[str] = mapped_column(Text, default="")
    # 📋 ficha do lead do ramo (services/lead_profile.py): empresa, cargo, faturamento, nichos, anotações, serviços (JSON)
    profile: Mapped[str] = mapped_column(Text, default="")
    # 🏢 nome da empresa da ficha, em coluna pra dar pra procurar (preenchido sozinho ao salvar a ficha)
    company: Mapped[str] = mapped_column(String(300), default="", index=True)
    # 🏢 recurso "empresas": este contato faz parte do card de outro lead da mesma empresa (id do lead principal)
    company_lead_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    # 🤖 follow-up automático: 0 = nada, 1/2 = mensagens enviadas, 3 = foi pra Perdido, -1 = parou (erro)
    autofu_step: Mapped[int] = mapped_column(Integer, default=0)
    autofu_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # 🌙 quando saiu a última mensagem fora do horário (uma por período fechado)
    after_hours_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # 🔥 o cliente quis comprar depois de receber o preço ("como faço?", "qual o pix?"): services/buying.py
    interest_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    interest_text: Mapped[str] = mapped_column(String(255), default="")
    # ↪ trocas de vendedor ("P|" ainda sem nota na conversa, "N|" já com nota): ver services/ownership.py
    owner_trail: Mapped[str] = mapped_column(Text, default="")
    # ↪ vendedores que passaram este lead pra outro (ids separados por vírgula): some do Inbox deles e vai pra aba "Repassados"
    passed_by: Mapped[str] = mapped_column(String(400), default="")
    # 🤖 quando a 1ª mensagem automática saiu (ou foi tentada): manda uma vez só por negócio
    auto_hello_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    # foto de perfil do WhatsApp (URL temporária do WhatsApp; renovada a cada 24h em /leads/{id}/avatar)
    avatar_url: Mapped[str] = mapped_column(String(1000), default="")
    avatar_checked_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now, index=True)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    # arquivado = some do Pipeline (continua no banco, no Dashboard e em /arquivados).
    # Automático (app/services/archiver.py) ou manual; volta sozinho se o cliente mandar mensagem.
    archived_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    # excluído = vai pra Lixeira (some de tudo, inclusive Dashboard). Nada é apagado de verdade:
    # a Lixeira mostra quem excluiu e quando, e o admin pode restaurar.
    deleted_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    deleted_by_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # 🏷 marcações da conversa no Inbox (⚠️ Problema / 📌 Importante): valem pra todo mundo que vê a
    # conversa, viram aba de filtro na lista e ficam registradas na conversa (quem marcou e quando)
    flag_problem_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    flag_important_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)

    tenant: Mapped["Tenant"] = relationship(back_populates="leads")
    stage: Mapped[Optional["PipelineStage"]] = relationship()
    assigned_user: Mapped[Optional["User"]] = relationship(foreign_keys=[assigned_user_id])
    deleted_by: Mapped[Optional["User"]] = relationship(foreign_keys=[deleted_by_user_id])
    attribution: Mapped[Optional["UtmAttribution"]] = relationship(
        back_populates="lead", uselist=False, cascade="all, delete-orphan"
    )
    # uma conversa por número de WhatsApp com que o lead falou; ordenadas da
    # menos pra mais recente (a última é a "ativa", por onde a resposta sai)
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="Conversation.last_message_at"
    )

    @property
    def active_conversation(self) -> Optional["Conversation"]:
        return self.conversations[-1] if self.conversations else None

    @property
    def all_messages(self) -> list["Message"]:
        """Histórico completo, juntando todos os números por onde a conversa passou."""
        return sorted((m for c in self.conversations for m in c.messages), key=lambda m: m.created_at)


class UtmAttribution(Base):
    """Origem do lead: UTMs de site, ou dados de anúncio (Meta CTWA / ponte de Google Ads)."""

    __tablename__ = "utm_attributions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), unique=True)

    utm_source: Mapped[str] = mapped_column(String(120), default="")
    utm_medium: Mapped[str] = mapped_column(String(120), default="")
    utm_campaign: Mapped[str] = mapped_column(String(160), default="")
    utm_content: Mapped[str] = mapped_column(String(160), default="")
    utm_term: Mapped[str] = mapped_column(String(160), default="")

    # Meta: clique em anúncio "Clique para WhatsApp" (CTWA) — vem no webhook da Cloud API
    ctwa_clid: Mapped[str] = mapped_column(String(255), default="")
    ad_id: Mapped[str] = mapped_column(String(60), default="")
    ad_source_url: Mapped[str] = mapped_column(String(500), default="")
    ad_headline: Mapped[str] = mapped_column(String(255), default="")

    # Meta: leads de formulário do site / navegação
    fbclid: Mapped[str] = mapped_column(String(255), default="")
    fbc: Mapped[str] = mapped_column(String(255), default="")
    fbp: Mapped[str] = mapped_column(String(255), default="")

    # Google Ads
    gclid: Mapped[str] = mapped_column(String(255), default="")

    # nosso código curto embutido na mensagem pré-preenchida do wa.me (ponte Google Ads -> WhatsApp)
    tracking_code: Mapped[str] = mapped_column(String(20), default="", index=True)

    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    lead: Mapped["Lead"] = relationship(back_populates="attribution")


class ClickBridge(Base):
    """Registro temporário criado quando alguém clica num anúncio do Google Ads e é
    redirecionado para o WhatsApp. Guardamos o gclid + UTMs aqui, associados a um
    tracking_code curto embutido na mensagem pré-preenchida do wa.me. Quando a
    mensagem chega no webhook do WhatsApp, casamos pelo tracking_code."""

    __tablename__ = "click_bridges"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    tracking_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    gclid: Mapped[str] = mapped_column(String(255), default="")
    fbclid: Mapped[str] = mapped_column(String(255), default="")
    utm_source: Mapped[str] = mapped_column(String(120), default="")
    utm_medium: Mapped[str] = mapped_column(String(120), default="")
    utm_campaign: Mapped[str] = mapped_column(String(160), default="")
    utm_content: Mapped[str] = mapped_column(String(160), default="")
    utm_term: Mapped[str] = mapped_column(String(160), default="")
    ad_id: Mapped[str] = mapped_column(String(60), default="")  # ?ad_id={{ad.id}} do Meta: casa o anúncio certo no painel
    destination_phone: Mapped[str] = mapped_column(String(30), default="")
    # telefone que a pessoa digitou no formulário da LP (só dígitos, com 55). Plano B pra
    # casar a origem se ela apagar o código de rastreio da mensagem antes de enviar.
    lead_phone: Mapped[str] = mapped_column(String(30), default="", index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)
    consumed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    # índice: o Inbox (números de cada vendedor) e o vigia dos WhatsApps filtram por número a toda hora
    whatsapp_number_id: Mapped[str] = mapped_column(ForeignKey("whatsapp_numbers.id"), index=True)
    assigned_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | closed
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)
    last_message_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now, index=True)
    # texto da última mensagem, pra lista do Inbox não precisar abrir todas as mensagens
    last_preview: Mapped[str] = mapped_column(String(200), default="")
    wa_labels: Mapped[str] = mapped_column(Text, default="")  # 🏷️ etiquetas do WhatsApp (UAZapi): ids separados por vírgula

    lead: Mapped["Lead"] = relationship(back_populates="conversations")
    whatsapp_number: Mapped["WhatsAppNumber"] = relationship()
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", cascade="all, delete-orphan")


class LidMap(Base):
    """LID (id interno do WhatsApp, "123...@lid") -> telefone. O WhatsApp está trocando o
    telefone por esse id em algumas conversas; sem traduzir, a mensagem não acha o lead."""

    __tablename__ = "lid_map"

    lid: Mapped[str] = mapped_column(String(40), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)


class Message(Base):
    __tablename__ = "messages"
    # índice composto: "mensagens do cliente nesta conversa depois de X" (não lidas, tempo de resposta,
    # sinal do Inbox a cada 3 s) acha direto, sem abrir todas as mensagens da conversa
    __table_args__ = (Index("ix_messages_conv_dir_created", "conversation_id", "direction", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    direction: Mapped[str] = mapped_column(String(10))  # in | out
    sender_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    wa_message_id: Mapped[str] = mapped_column(String(400), default="", index=True)  # o "mid" do Instagram passa de 120
    body: Mapped[str] = mapped_column(Text, default="")
    media_url: Mapped[str] = mapped_column(String(500), default="")
    # id de mídia da Cloud API (áudio/imagem/documento) — a URL da Meta expira em minutos,
    # então guardamos o id e buscamos os bytes sob demanda via /media/{message_id}
    media_id: Mapped[str] = mapped_column(String(400), default="")
    media_type: Mapped[str] = mapped_column(String(30), default="")  # audio | image | video | document | sticker
    # duração do áudio em segundos, como o WhatsApp informa (0 = não sabemos; o player lê do arquivo)
    media_seconds: Mapped[int] = mapped_column(Integer, default=0)
    # chave da cópia própria da mídia (app/services/media_store.py); vazio = não copiada
    media_stored_key: Mapped[str] = mapped_column(String(160), default="")
    # messageSecret do WhatsApp (base64): necessário pra abrir uma edição futura desta mensagem
    secret: Mapped[str] = mapped_column(String(100), default="")
    # edição cifrada que o CRM não conseguiu abrir na hora (JSON: payload, iv, jids): fica guardada
    # pra tentar de novo (scripts/edicoes) quando aprendermos o LID/número que faltava
    pending_edit: Mapped[str] = mapped_column(Text, default="")
    # 📞 ligação do WhatsApp (services/calls.py): "in" cliente ligou / "out" vendedor ligou; resultado e duração
    call_dir: Mapped[str] = mapped_column(String(3), default="")
    call_outcome: Mapped[str] = mapped_column(String(20), default="")
    call_seconds: Mapped[int] = mapped_column(Integer, default=0)
    # em grupo: quem mandou (nome no WhatsApp)
    sender_name: Mapped[str] = mapped_column(String(120), default="")
    # nossas mensagens: 0 = sem informação (antigas), 1 = enviada ✓, 2 = entregue ✓✓, 3 = lida ✓✓ azul
    ack: Mapped[int] = mapped_column(Integer, default=0)
    edited_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)  # editada (CRM ou celular)
    # resposta a uma mensagem específica: id (WhatsApp) e trecho da mensagem citada
    quote_wa_id: Mapped[str] = mapped_column(String(400), default="")
    quote_text: Mapped[str] = mapped_column(String(300), default="")
    # 🎙️ texto do áudio (services/transcribe.py, recurso "transcrever_audios" do cliente)
    transcript: Mapped[str] = mapped_column(Text, default="")
    # "não enviada"/"sem confirmação": quantas vezes o CRM já conferiu no Evolution se saiu mesmo
    delivery_checks: Mapped[int] = mapped_column(Integer, default=0)
    # 🔄 "não enviada" por conexão: quantas vezes o CRM já tentou mandar de novo sozinho (messaging.retry_failed)
    auto_retries: Mapped[int] = mapped_column(Integer, default=0)
    # índice: sem ele, toda busca "mensagens de um período" lia a tabela inteira (centenas de milhares de linhas)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now, index=True)

    conversation: Mapped["Conversation"] = relationship(back_populates="messages")
    sender: Mapped[Optional["User"]] = relationship(foreign_keys=[sender_user_id])


class ConversionEvent(Base):
    """Evento de conversão enviado (ou pendente de envio) para Meta CAPI / Google Ads."""

    __tablename__ = "conversion_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    platform: Mapped[str] = mapped_column(String(20))  # meta | google
    event_name: Mapped[str] = mapped_column(String(60))  # Lead | Qualified | Purchase
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | sent | failed | skipped
    payload_json: Mapped[str] = mapped_column(Text, default="")
    response_json: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)
    sent_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    event_id: Mapped[str] = mapped_column(String(80), default="")  # o Meta ignora repetidos com o mesmo id
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    destination: Mapped[str] = mapped_column(String(40), default="")  # pixel/conta que recebeu (auditoria)


class LeadTask(Base):
    """✅ Tarefa ligada a um lead (recurso "tarefas"): o que fazer, pra quando e de quem é. No dia, a pessoa
    recebe o aviso (services/tasks.py) e vê em ✅ Tarefas."""

    __tablename__ = "lead_tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)  # de quem é
    created_by_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    due_date: Mapped[datetime.date] = mapped_column(Date, index=True)
    due_time: Mapped[str] = mapped_column(String(5), default="")  # "14:30" (opcional, horário de Brasília)
    done_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    notified_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    lead: Mapped["Lead"] = relationship()
    user: Mapped[Optional["User"]] = relationship(foreign_keys=[user_id])


class GoogleClick(Base):
    """Clique de anúncio do Google (gclid) e a campanha/grupo dele, mandado pelo script do Google Ads
    (services/google_ads_spend.py): liga o lead (que traz o gclid) à campanha mesmo com UTM escrita à mão."""

    __tablename__ = "google_clicks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    gclid: Mapped[str] = mapped_column(String(255), index=True)
    campaign: Mapped[str] = mapped_column(String(160), default="")
    adset: Mapped[str] = mapped_column(String(160), default="")  # grupo de anúncios
    date: Mapped[datetime.date] = mapped_column(Date)


class AdCreative(Base):
    """🎨 Imagem e link de cada anúncio do Meta (pra aba Criativos do Dashboard). Buscado junto com o
    gasto (services/meta_spend.py) e renovado 1x por dia: o endereço da imagem do Meta expira."""

    __tablename__ = "ad_creatives"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    ad_id: Mapped[str] = mapped_column(String(40), index=True)
    account_id: Mapped[str] = mapped_column(String(40), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    kind: Mapped[str] = mapped_column(String(20), default="")  # imagem | video | carrossel
    image_url: Mapped[str] = mapped_column(Text, default="")
    preview_url: Mapped[str] = mapped_column(Text, default="")  # prévia do anúncio (link do Meta)
    permalink: Mapped[str] = mapped_column(Text, default="")  # post no Instagram, quando tem
    fb_post_url: Mapped[str] = mapped_column(Text, default="")  # post do anúncio no Facebook (página)
    body: Mapped[str] = mapped_column(Text, default="")  # texto do anúncio
    fetched_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)


class CampaignSpend(Base):
    """Gasto de anúncio por dia, importado de uma fonte externa (Meta Ads,
    Google Ads, Windsor.ai, planilha manual, etc). Casamos com os leads pelo
    nome de campanha/conjunto/anúncio (utm_campaign/utm_term/utm_content) —
    não é um join perfeito por ID, mas é o suficiente pra calcular CPL, custo
    por qualificado, CAC e ticket médio sem depender de nenhuma integração
    específica. Ainda não tem nenhuma fonte plugada — a estrutura só está
    pronta pra receber os dados assim que decidirmos por onde importar
    (Windsor.ai é uma opção já disponível neste ambiente, mas precisa
    conectar as contas de anúncio reais dos clientes primeiro)."""

    __tablename__ = "campaign_spend"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    platform: Mapped[str] = mapped_column(String(20))  # google | meta | bing | tiktok
    campaign: Mapped[str] = mapped_column(String(160), default="")
    adset: Mapped[str] = mapped_column(String(160), default="")  # conjunto (Meta) / grupo de anúncios (Google)
    ad: Mapped[str] = mapped_column(String(160), default="")  # anúncio/criativo
    date: Mapped[datetime.date] = mapped_column(Date)
    spend: Mapped[float] = mapped_column(default=0.0)
    impressions: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(40), default="manual")  # manual | windsor_ai | meta_api | google_ads_api
    # ids do Meta (vazios em importação manual): o lead de anúncio traz o ad_id, então o gasto
    # casa com o lead pelo id mesmo se a campanha for renomeada
    campaign_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    adset_id: Mapped[str] = mapped_column(String(40), default="")
    ad_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    # métricas de mídia do Meta (por dia): alcance, cliques no link, visualizações da página de
    # destino e resultados do Meta (cadastros + conversas iniciadas)
    reach: Mapped[int] = mapped_column(Integer, default=0)
    link_clicks: Mapped[int] = mapped_column(Integer, default=0)
    landing_page_views: Mapped[int] = mapped_column(Integer, default=0)
    meta_results: Mapped[int] = mapped_column(Integer, default=0)
    # conversas iniciadas no WhatsApp (separadas dos cadastros) e métricas de vídeo/seguidores por dia:
    # só são buscadas pros clientes com os recursos alerta_quebra_meta / criativos_hook_retencao
    meta_conversations: Mapped[int] = mapped_column(Integer, default=0)
    video_3s: Mapped[int] = mapped_column(Integer, default=0)
    video_thruplay: Mapped[int] = mapped_column(Integer, default=0)
    video_p100: Mapped[int] = mapped_column(Integer, default=0)
    follows: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)


class KpiGoal(Base):
    """🎯 Meta de um KPI do tráfego (CPL, CTR, CPM...) por cliente, com quem e quando definiu."""

    __tablename__ = "kpi_goals"
    __table_args__ = (UniqueConstraint("tenant_id", "metric", name="uq_kpi_goal_tenant_metric"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    metric: Mapped[str] = mapped_column(String(30))  # chave de traffic.METRICS
    target: Mapped[float] = mapped_column(default=0.0)
    updated_by_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    updated_by: Mapped[Optional["User"]] = relationship()


class InboxRead(Base):
    """Até quando cada pessoa já leu cada conversa (não lidas são por pessoa)."""

    __tablename__ = "inbox_reads"
    __table_args__ = (UniqueConstraint("user_id", "lead_id", name="uq_inbox_read_user_lead"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    last_read_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    manual_unread: Mapped[bool] = mapped_column(Boolean, default=False)  # "Marcar como não lida"
    favorite: Mapped[bool] = mapped_column(Boolean, default=False)  # ⭐ favoritas (de cada pessoa)


class QuickReply(Base):
    """Resposta rápida: mensagem pronta que aparece ao digitar "/" na conversa.
    shared=True vale pra equipe toda; senão só pra quem criou."""

    __tablename__ = "quick_replies"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    created_by_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    shortcut: Mapped[str] = mapped_column(String(40), default="")  # o que se digita depois da "/" (ex: pix)
    body: Mapped[str] = mapped_column(Text, default="")
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    created_by: Mapped[Optional["User"]] = relationship()


class LeadComment(Base):
    """💬 Comentário da equipe num lead (estilo comentário do Google Docs): admin orienta o vendedor,
    o vendedor responde e alguém marca como feito. Só no CRM, nunca vai pro WhatsApp.
    parent_id vazio = comentário; preenchido = resposta a ele. O rastro fica no lead pra sempre."""

    __tablename__ = "lead_comments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    parent_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    author_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)
    resolved_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    resolved_by_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)

    author: Mapped[Optional["User"]] = relationship(foreign_keys=[author_user_id])
    resolved_by: Mapped[Optional["User"]] = relationship(foreign_keys=[resolved_by_user_id])


class Notification(Base):
    """🔔 Aviso que aparece no canto da tela (estilo Facebook) pra uma pessoa: comprovante pra
    confirmar, recado do admin, cliente que também fala com outro vendedor. Some depois de mostrado."""

    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="")  # comprovante | recado | duplicado
    lead_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    body: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now, index=True)
    seen_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)


class Appointment(Base):
    """📅 Visita agendada (recurso "agendamentos"): quem vem, ver qual carro, como pretende pagar e
    quando. Na hora marcada vira "a confirmar"; 6h depois sem ninguém marcar, "prazo atrasado"."""

    __tablename__ = "appointments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)  # vendedor que atende
    created_by_user_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    at: Mapped[datetime.datetime] = mapped_column(DateTime, index=True)  # UTC
    car: Mapped[str] = mapped_column(String(200), default="")
    payment: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(20), default="agendado", index=True)  # agendado | veio | nao_veio | cancelado
    reminder: Mapped[bool] = mapped_column(Boolean, default=False)  # mandar lembrete no dia
    confirm_sent_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    reminder_sent_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    alerted_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)  # 🔔 aviso 10 min antes
    done_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    lead: Mapped["Lead"] = relationship()
    user: Mapped[Optional["User"]] = relationship()


class SellerTeam(Base):
    """👥 Equipe de vendedores de um cliente (ex: "Balcão"), criada pelo admin em Equipe. Os vendedores
    com User.team_id = esta equipe veem e respondem as conversas uns dos outros (services/teams.py)."""

    __tablename__ = "seller_teams"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)


def _company_of(profile) -> str:
    import json

    try:
        data = json.loads(profile or "{}")
    except (TypeError, ValueError):
        return ""
    return str(data.get("empresa") or "").strip()[:300] if isinstance(data, dict) else ""


@event.listens_for(Lead.profile, "set")
def _sync_company(target, value, oldvalue, initiator):
    """🏢 a coluna company acompanha a empresa da ficha (pra busca e pro agrupamento por empresa)."""
    target.company = _company_of(value)


class StageTrigger(Base):
    """Mensagem-gatilho (recurso "mensagens_gatilho"): quando a equipe envia na conversa uma mensagem que bate com
    `text`, o lead vai pra etapa `stage_id` (só avança; nunca puxa de Fechada/Perdida). Cadastrada em ⚙ Configurações.
    `text` pode ter {variáveis} (ex: {nome}, {valor}): só o texto fixo em volta precisa bater."""

    __tablename__ = "stage_triggers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    stage_id: Mapped[Optional[str]] = mapped_column(ForeignKey("pipeline_stages.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=_now)

    stage: Mapped[Optional["PipelineStage"]] = relationship()


class InstagramDaily(Base):
    """📸 Um dia do perfil do Instagram (recurso "instagram_perfil"): seguidores no fim do dia (calculado de trás pra
    frente a partir do total de hoje), novos seguidores do dia e alcance, como o Meta informa."""

    __tablename__ = "instagram_daily"
    __table_args__ = (UniqueConstraint("tenant_id", "date", name="uq_instagram_daily_tenant_date"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    date: Mapped[datetime.date] = mapped_column(Date)
    followers: Mapped[int] = mapped_column(Integer, default=0)
    new_followers: Mapped[int] = mapped_column(Integer, default=0)
    reach: Mapped[int] = mapped_column(Integer, default=0)
