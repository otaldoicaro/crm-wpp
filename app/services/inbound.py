"""Pipeline comum de mensagens de WhatsApp, usado pelos dois canais
(Cloud API oficial em webhooks_whatsapp.py e Evolution em webhooks_evolution.py):

mensagem recebida -> acha/cria Lead -> atribuição de origem -> rodízio de
atendente -> Conversation -> Message.
"""

from __future__ import annotations

import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Conversation, Lead, Message, WhatsAppNumber
from app.services import attribution, autofollow, autostage, buying, deals, followup, funnel, handover, inbox_state, ownership, response_times, suggestions, triggers
from app.services.distribution import assign_lead
from app.services.lead_match import find_lead_by_phone


def _get_or_create_conversation(db: Session, number: WhatsAppNumber, lead: Lead) -> Conversation:
    conversation = (
        db.query(Conversation)
        .filter(Conversation.lead_id == lead.id, Conversation.whatsapp_number_id == number.id)
        .first()
    )
    if not conversation:
        conversation = Conversation(
            tenant_id=number.tenant_id,
            lead_id=lead.id,
            whatsapp_number_id=number.id,
            assigned_user_id=lead.assigned_user_id,
        )
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
        ownership.flush_pending(db, lead, conversation)  # troca de vendedor de antes da conversa vira nota
        db.commit()
    return conversation


def _cover_leave(db: Session, number: WhatsAppNumber, lead: Lead) -> None:
    """🏖 Cliente escreveu no WhatsApp de quem está de folga: o lead passa pra um vendedor que está
    trabalhando, que responde pelo CRM pelo mesmo WhatsApp (o cliente não percebe troca de número).
    Fica de fora contato Time/Outro (conversa pessoal do vendedor) e grupo. Só mexe se o lead ainda
    é do vendedor de folga (ou de ninguém): quem já repassou não troca de novo."""
    owner = number.owner if number.owner_user_id else None
    if (owner is None or not owner.on_leave or lead.is_group or handover.private(lead)
            or lead.assigned_user_id not in (None, owner.id)):
        return
    from app.services import notify
    from app.services.distribution import agent_on_duty

    agent = agent_on_duty(db, lead.tenant_id)
    if agent is None or agent.id == owner.id:
        return  # ninguém trabalhando: fica com ele
    previous = lead.assigned_user_id
    lead.assigned_user_id = agent.id
    for conv in lead.conversations:
        if conv.whatsapp_number_id == number.id:
            conv.assigned_user_id = agent.id
    ownership.changed(db, lead, previous, f"🏖 {owner.name} está de folga; responda pelo CRM, sai pelo WhatsApp dele")
    notify.push(db, lead.tenant_id, agent.id, "folga", f"🏖 Lead de {owner.name} (de folga) passou pra você",
                f"{lead.name or lead.phone} escreveu no WhatsApp de {owner.name}. Responda pelo CRM: "
                "a mensagem sai pelo WhatsApp dele.", f"/inbox/{lead.id}", lead.id)
    db.add(lead)


def message_exists(db: Session, wa_message_id: str) -> bool:
    return bool(wa_message_id) and db.query(Message.id).filter(Message.wa_message_id == wa_message_id).first() is not None


def ingest_inbound(
    db: Session,
    number: WhatsAppNumber,
    from_phone: str,
    wa_message_id: str,
    body: str,
    media_id: str = "",
    media_type: str = "",
    profile_name: str = "",
    referral: Optional[dict] = None,
    secret: str = "",
    when: Optional[datetime.datetime] = None,
) -> Optional[Message]:
    """when: hora original (recuperação de histórico); padrão = agora."""
    if message_exists(db, wa_message_id):
        return None  # webhook reenviado

    lead = find_lead_by_phone(db, number.tenant_id, from_phone)
    if lead is not None and not inbox_state.mirrored(lead, number=number):
        return None  # 🔒 contato "não espelhar": a conversa com ele não entra no CRM

    if lead is None:
        first_stage = funnel.entry_stage(db, number.tenant_id, with_chat=True)  # já chegou falando: "Novo"
        lead = Lead(
            tenant_id=number.tenant_id,
            name=profile_name,
            phone=from_phone,
            source="whatsapp",
            whatsapp_number_id=number.id,
            stage_id=first_stage.id if first_stage else None,
        )
        db.add(lead)
        db.commit()
        db.refresh(lead)

        if referral:
            attribution.attribution_from_ctwa_referral(db, lead, referral)
        else:
            attribution.attribution_from_click_bridge(db, lead, body)

        assign_lead(db, lead, number)
    else:
        if autostage.refund_if_asked(db, lead, body, outbound=False):
            pass  # comprou e pediu o dinheiro de volta: a venda vira Perdido (não abre negócio novo)
        elif deals.should_reopen(lead, when):
            # cliente que já fechou (ganho/perdido) há mais de 7 dias voltou: negócio novo
            lead = deals.open_new(db, lead, by_customer=True)
        else:
            # fechado há pouco e mandou pedido novo (carro, peça, preço): volta pro atendimento
            lead = autostage.reopen_if_request(db, lead, body, when)
        # origem: lead do formulário que agora chamou, cliente antigo (negócio novo) ou lead que já
        # conversava e clicou num anúncio — vale enquanto o lead não tiver origem de verdade
        if attribution.is_empty(lead.attribution):
            if referral:
                attribution.attribution_from_ctwa_referral(db, lead, referral)
            elif not lead.conversations or attribution.extract_tracking_code(body):
                attribution.attribution_from_click_bridge(db, lead, body)
        if not lead.conversations:
            # lead que nasceu do formulário da LP e agora chamou no WhatsApp: o mesmo lead
            if number.owner_user_id and number.owner and number.owner.is_active and not number.owner.on_leave:
                previous = lead.assigned_user_id
                lead.assigned_user_id = number.owner_user_id  # quem atende é o dono do WhatsApp que recebeu
                ownership.changed(db, lead, previous, f"o cliente chamou no WhatsApp de {number.owner.name} "
                                                      "(a conversa fica com o dono do celular onde ela está)")
        if profile_name and not lead.name:
            lead.name = profile_name
        if lead.archived_at:
            lead.archived_at = None  # cliente voltou a falar: volta pro Pipeline
        if lead.deleted_at:
            lead.deleted_at = None  # idem pra quem estava na Lixeira (fica registrado em deleted_by)
        db.add(lead)

    _cover_leave(db, number, lead)
    had_this_number = any(c.whatsapp_number_id == number.id for c in lead.conversations)
    conversation = _get_or_create_conversation(db, number, lead)
    if (not had_this_number and lead.conversations and number.owner_user_id and lead.assigned_user_id
            and number.owner_user_id != lead.assigned_user_id and not lead.is_group and not handover.private(lead)):
        # 👥 o cliente já fala com outro vendedor e agora chamou neste WhatsApp: avisa quem chegou depois
        from app.services import notify

        notify.push(db, lead.tenant_id, number.owner_user_id, "duplicado", "👥 Cliente com outro vendedor",
                    f"{lead.name or lead.phone} também fala com {lead.assigned_user.name if lead.assigned_user else 'outro vendedor'}.",
                    f"/inbox/{lead.id}", lead.id)
    if when is None or lead.last_inbound_at is None or when > lead.last_inbound_at:
        response_times.mark_inbound(lead, when)
    funnel.on_message(db, lead, outbound=False)  # cliente falou: "Lead sem conversa" -> "Novo"
    followup.on_inbound_text(db, lead, body)  # perguntou o preço: vai pra "Qualificado"
    buying.on_inbound(lead, body, when)  # 🔥 depois do preço: "como faço?", "qual o pix?"
    autofollow.on_inbound(lead)  # 🤖 respondeu: o follow-up automático recomeça do zero
    suggestions.on_message(lead, body, outbound=False)  # 💡 dados do carro, "já comprei", "pago na hora"...
    db.add(lead)
    message = Message(
        conversation_id=conversation.id,
        direction="in",
        wa_message_id=wa_message_id,
        body=body,
        media_id=media_id,
        media_type=media_type,
        secret=secret,
    )
    if when is not None:
        message.created_at = when  # mensagem recuperada: fica na hora em que aconteceu
    moment = when or datetime.datetime.utcnow()
    if conversation.last_message_at is None or moment >= conversation.last_message_at:
        conversation.last_message_at = moment
        conversation.last_preview = body[:200]
    db.add(message)
    db.add(conversation)
    db.commit()
    return message


def _unconfirmed_match(db: Session, lead: Lead, body: str, media_type: str,
                       when: Optional[datetime.datetime] = None) -> Optional[Message]:
    """Mensagem enviada pelo CRM que ficou sem confirmação/"não enviada" (servidor lento) e é a mesma
    que o WhatsApp está avisando agora — ou que a recuperação achou (when): mesmo texto ou mesmo
    tipo de mídia, até 15 min antes. Assim ela é confirmada em vez de duplicada."""
    moment = when or datetime.datetime.utcnow()
    since = moment - datetime.timedelta(minutes=15)
    candidates = (
        db.query(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .filter(Conversation.lead_id == lead.id, Message.direction == "out", Message.wa_message_id == "",
                Message.created_at >= since, Message.created_at <= moment + datetime.timedelta(minutes=2))
        .order_by(Message.created_at)
        .all()
    )
    text = (body or "").strip()
    for m in candidates:
        from app.services import messaging

        own = messaging.strip_failed(m.body)
        if (media_type and m.media_type == media_type) or (not media_type and not m.media_type and own.strip() == text):
            return m
    return None


LIVE_REPLY_WINDOW = datetime.timedelta(minutes=10)  # resposta do celular que chegou até 10 min depois de enviada


def record_outbound_from_phone(
    db: Session,
    number: WhatsAppNumber,
    to_phone: str,
    wa_message_id: str,
    body: str,
    media_id: str = "",
    media_type: str = "",
    secret: str = "",
    when: Optional[datetime.datetime] = None,
) -> Optional[Message]:
    """Mensagem que o próprio número mandou pelo app do celular (só existe no
    Evolution — na API oficial não dá pra usar o app ao mesmo tempo). Entra no
    histórico do CRM pra conversa ficar completa. Só registra se já existe um
    lead com esse telefone: conversas pessoais do celular não viram lead."""
    if message_exists(db, wa_message_id):
        return None  # já registrada quando foi enviada pelo próprio CRM
    lead = find_lead_by_phone(db, number.tenant_id, to_phone)
    if lead is None or lead.deleted_at or not inbox_state.mirrored(lead, number=number):
        return None  # sem lead, na lixeira ou 🔒 "não espelhar"

    conversation = _get_or_create_conversation(db, number, lead)
    pending = _unconfirmed_match(db, lead, body, media_type, when)
    auto = response_times.is_auto_echo(lead, body)
    if when is None or lead.last_outbound_at is None or when > lead.last_outbound_at:
        # vendedor respondeu pelo celular (ou é o eco de uma automática do CRM: essa não conta como resposta)
        response_times.mark_outbound(lead, when, auto=auto)
    elif not auto and (lead.last_reply_at is None or when > lead.last_reply_at):
        # resposta do celular que chegou atrasada (recuperada depois de uma automática): também conta
        # como resposta, senão a conversa ficava "não lida" mesmo respondida
        lead.last_reply_at = when
    if not auto:
        # 📬 o vendedor respondeu pelo WhatsApp (celular/Web): ele viu a conversa, então ela sai das não lidas.
        # A hora da mensagem vem do RELÓGIO DO CELULAR dele: se estiver uns minutos atrasado, a resposta parecia
        # mais velha que a última mensagem do cliente e a conversa continuava "não lida". Resposta que acabou de
        # chegar conta como vista até a última mensagem do cliente que o CRM já tinha (não "agora": uma mensagem do
        # cliente que chega depois, mesmo com hora um pouco anterior, ele ainda não viu); resposta antiga (recuperada
        # depois) conta até a hora dela.
        now = datetime.datetime.utcnow()
        live = when is None or abs(now - when) <= LIVE_REPLY_WINDOW
        seen = when or now
        if live and lead.last_inbound_at is not None and lead.last_inbound_at > seen:
            seen = min(lead.last_inbound_at, now)
        inbox_state.mark_seen_by_seller(lead, seen)
    funnel.on_message(db, lead, outbound=True)  # time falou: vai pra "Em atendimento"
    followup.on_outbound_text(db, lead, body)  # mandou preço pelo celular: vai pra "Negociando"
    suggestions.on_message(lead, body, outbound=True)  # 💡 "temos sim", "não temos", "pedido confirmado"...
    triggers.on_outbound(db, lead, body)  # 💬 mensagem-gatilho cadastrada em ⚙ Configurações
    autostage.refund_if_asked(db, lead, body, outbound=True)  # "estorno feito": a venda vira Perdido
    db.add(lead)
    if pending is not None:
        # era a mensagem que o CRM mandou e ficou "⏳ confirmando envio": confirma ela (não duplica)
        pending.wa_message_id, pending.ack, pending.secret = wa_message_id, max(pending.ack, 1), secret or pending.secret
        if pending.body.startswith("⚠️"):
            pending.body = body
        if media_type and not pending.media_id:
            pending.media_id = media_id
        db.commit()
        return pending
    message = Message(
        conversation_id=conversation.id,
        direction="out",
        wa_message_id=wa_message_id,
        body=body,
        media_id=media_id,
        media_type=media_type,
        secret=secret,
        ack=0 if when is not None else 1,  # recuperada: não se sabe se foi lida
    )
    if when is not None:
        message.created_at = when  # mensagem recuperada: fica na hora em que aconteceu
    moment = when or datetime.datetime.utcnow()
    if conversation.last_message_at is None or moment >= conversation.last_message_at:
        conversation.last_message_at = moment
        conversation.last_preview = body[:200]
    db.add(message)
    db.add(conversation)
    db.commit()
    return message
