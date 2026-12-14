"""Não lidas do Inbox e etiquetas de contato.

📬 Não lida é a MESMA pra todo mundo: a mensagem do cliente ninguém viu ainda — ninguém abriu a conversa
no CRM (vendedor ou admin), o vendedor não leu nem respondeu no celular — ou alguém marcou "não lida" de
novo depois de abrir. Abrir a conversa (qualquer login) tira a marca "não lida" de todos."""

from __future__ import annotations

import datetime
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.models import Conversation, InboxRead, Lead, Message, User
from app.services import response_times

TAGS = [("", "Lead"), ("cliente", "Cliente"), ("outro", "Outro"), ("time", "Time")]
# não é venda: sai do Pipeline, do Dashboard e do rodízio ("time" = alguém da própria equipe/empresa)
# 📸 recurso "instagram_separado": contato do Direct que ainda não virou lead (fica só na aba 📸 Instagram)
INSTA_TAG = "insta"
NOT_SALES_TAGS = ("outro", "time", INSTA_TAG)
TAG_LABEL = dict(TAGS)
NO_MIRROR_FEATURE = "sem_espelhar_time_outro"


def mirrored(lead: Lead, tenant=None, number=None) -> bool:
    """🔒 False = a conversa com esse contato (nesse WhatsApp) não é guardada nem mostrada no CRM:
    - contato marcado "não espelhar" (Lead.no_mirror): em qualquer WhatsApp;
    - Time/Outro num cliente com o recurso "sem_espelhar_time_outro": só no WhatsApp de um ADMIN
      (conversa pessoal do gestor); no WhatsApp de vendedor continua aparecendo.
    Sem `number`: o contato inteiro está escondido? (só no 1º caso)."""
    if lead.no_mirror:
        return False
    if number is None or (lead.tag or "") not in NOT_SALES_TAGS or not _admin_number(number):
        return True
    from sqlalchemy.orm import object_session

    from app import features
    from app.models import Tenant

    tenant = tenant or lead.tenant
    if tenant is None and lead.tenant_id and object_session(lead) is not None:
        tenant = object_session(lead).get(Tenant, lead.tenant_id)
    return tenant is None or not features.has(tenant, NO_MIRROR_FEATURE)


def _admin_number(number) -> bool:
    owner = getattr(number, "owner", None)
    return owner is not None and owner.role == "admin"


def conversation_mirrored(conv, lead: Lead = None) -> bool:
    lead = lead or conv.lead
    return mirrored(lead, number=conv.whatsapp_number)


def mirrored_sql(tenant):
    """A mesma regra de mirrored() pras listas por conversa (Inbox, busca)."""
    from sqlalchemy import select

    from app import features
    from app.models import WhatsAppNumber

    cond = Lead.no_mirror.is_(False)
    if not features.has(tenant, NO_MIRROR_FEATURE):
        return cond
    admin_numbers = (select(WhatsAppNumber.id).join(User, User.id == WhatsAppNumber.owner_user_id)
                     .where(WhatsAppNumber.tenant_id == tenant.id, User.role == "admin"))
    return and_(cond, or_(Lead.tag.notin_(NOT_SALES_TAGS), Conversation.whatsapp_number_id.notin_(admin_numbers)))


def ensure_baseline(db: Session, user: User) -> None:
    """Na 1ª vez, tudo que já existia conta como lido (não aparece a base inteira como não lida)."""
    if user.inbox_seen_from is None:
        user.inbox_seen_from = datetime.datetime.utcnow()
        db.add(user)
        db.commit()


def _read_row(db: Session, user_id: str, lead_id: str) -> InboxRead:
    row = db.query(InboxRead).filter(InboxRead.user_id == user_id, InboxRead.lead_id == lead_id).first()
    if row is None:
        row = InboxRead(user_id=user_id, lead_id=lead_id)
        db.add(row)
    return row


def mark_read(db: Session, user_id: str, lead_id: str) -> None:
    """Alguém abriu a conversa no CRM: fica lida pra todo mundo (e some o "marcar como não lida" de todos)."""
    row = _read_row(db, user_id, lead_id)
    row.last_read_at = datetime.datetime.utcnow()
    db.query(InboxRead).filter(InboxRead.lead_id == lead_id, InboxRead.manual_unread.is_(True)).update(
        {InboxRead.manual_unread: False}, synchronize_session=False)
    row.manual_unread = False
    lead = db.get(Lead, lead_id)
    if lead is not None:
        mark_seen_by_seller(lead, row.last_read_at)
    db.commit()


def mark_unread(db: Session, user_id: str, lead_id: str) -> None:
    """Marcar como não lida: volta a ser não lida pra todo mundo, até alguém abrir de novo."""
    row = _read_row(db, user_id, lead_id)
    row.manual_unread = True
    db.commit()


def unread_map(db: Session, user: User, lead_ids: list) -> dict:
    """{lead_id: n} das conversas não lidas (n=0 + marcada = só a bolinha). Igual pra todos os logins.
    Mensagem do cliente conta como não lida se veio depois de: alguém abrir a conversa no CRM, o vendedor
    ler no celular, a última resposta da equipe (automática não conta) e o atendimento encerrado."""
    if not lead_ids:
        return {}
    read = InboxRead.__table__.alias("r")
    opened = (
        db.query(read.c.id)
        .filter(read.c.lead_id == Conversation.lead_id, read.c.last_read_at >= Message.created_at)
        .exists()
    )
    rows = (
        db.query(Conversation.lead_id, func.count(Message.id))
        .join(Message, Message.conversation_id == Conversation.id)
        .join(Lead, Lead.id == Conversation.lead_id)
        .filter(
            Conversation.lead_id.in_(lead_ids),
            Message.direction == "in",
            ~opened,
            or_(Lead.last_reply_at.is_(None), Message.created_at > Lead.last_reply_at),  # automática não conta
            or_(Lead.settled_at.is_(None), Message.created_at > Lead.settled_at),
            or_(Lead.seen_at.is_(None), Message.created_at > Lead.seen_at),  # leu no celular ou abriu no CRM
        )
        .group_by(Conversation.lead_id)
        .all()
    )
    result = {lead_id: n for lead_id, n in rows if n}
    for (lead_id,) in db.query(InboxRead.lead_id).filter(
        InboxRead.lead_id.in_(lead_ids), InboxRead.manual_unread.is_(True)
    ).distinct():
        result.setdefault(lead_id, 0)
    return result


def unanswered_filter(query):
    """Conversas em que a última mensagem é do cliente e ninguém da equipe respondeu depois
    (aberta ou não). Usa as colunas do lead: rápido, sem varrer mensagens. Grupos ficam de fora."""
    return query.filter(Lead.is_group.is_(False), response_times.awaiting_reply_sql())


def unseen_filter(query):
    """Aguardando resposta e o vendedor do lead nem abriu a conversa (CRM ou celular)."""
    return unanswered_filter(query).filter(or_(Lead.seen_at.is_(None), Lead.seen_at < Lead.last_inbound_at))


def seen_unanswered_filter(query):
    """Aguardando resposta, mas o vendedor já abriu/leu e não respondeu."""
    return unanswered_filter(query).filter(Lead.seen_at >= Lead.last_inbound_at)


GROUP_UNSEEN_WINDOW = datetime.timedelta(days=7)  # grupo parado há mais que isso não conta como "não visto"


def groups_filter(query):
    return query.filter(Lead.is_group.is_(True))


def unseen_groups_filter(query):
    """Grupos com mensagem nova (últimos 7 dias) que o dono do número ainda não abriu nem leu
    no celular, e em que ele também não escreveu depois."""
    return query.filter(
        Lead.is_group.is_(True),
        Lead.last_inbound_at > datetime.datetime.utcnow() - GROUP_UNSEEN_WINDOW,
        or_(Lead.seen_at.is_(None), Lead.seen_at < Lead.last_inbound_at),
        or_(Lead.last_outbound_at.is_(None), Lead.last_inbound_at > Lead.last_outbound_at),
    )


def mark_seen_by_seller(lead: Lead, when: Optional[datetime.datetime] = None) -> None:
    when = when or datetime.datetime.utcnow()
    if lead.seen_at is None or when > lead.seen_at:
        lead.seen_at = when


def unread_filter(query, user: User):
    """Só as conversas não lidas (mesma regra do contador verde, igual pra todos os logins)."""
    from sqlalchemy import exists

    read = InboxRead.__table__.alias("rf")
    marked = exists().where(read.c.lead_id == Lead.id, read.c.manual_unread.is_(True))
    read2 = InboxRead.__table__.alias("rf2")
    opened = exists().where(read2.c.lead_id == Lead.id, read2.c.last_read_at >= Lead.last_inbound_at)
    return query.filter(
        or_(
            marked,
            and_(
                Lead.last_inbound_at.isnot(None),
                ~opened,
                or_(Lead.last_reply_at.is_(None), Lead.last_inbound_at > Lead.last_reply_at),  # automática não conta
                or_(Lead.settled_at.is_(None), Lead.last_inbound_at > Lead.settled_at),
                or_(Lead.seen_at.is_(None), Lead.last_inbound_at > Lead.seen_at),  # leu no celular ou abriu no CRM
            ),
        )
    )


def favorite_filter(query, user: User):
    read = InboxRead.__table__.alias("ff")
    return query.join(read, and_(read.c.lead_id == Lead.id, read.c.user_id == user.id)).filter(read.c.favorite.is_(True))


def set_favorite(db: Session, user_id: str, lead_id: str, value: bool) -> None:
    row = _read_row(db, user_id, lead_id)
    row.favorite = value
    db.commit()


def favorite_ids(db: Session, user: User, lead_ids: list) -> set:
    if not lead_ids:
        return set()
    return {
        lead_id
        for (lead_id,) in db.query(InboxRead.lead_id).filter(
            InboxRead.user_id == user.id, InboxRead.lead_id.in_(lead_ids), InboxRead.favorite.is_(True)
        )
    }
