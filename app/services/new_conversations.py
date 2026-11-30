"""💬 Novas conversas por dia (Dashboard → Comercial).

Conta quantas pessoas começaram a falar com a empresa em cada dia, por qualquer canal: o cliente mandou
mensagem e não tinha mandado nada nos 3 dias antes. Separa quem é lead novo (primeiro contato) de quem
voltou depois de 3+ dias em silêncio. Grupos e contatos Time/Outro não contam.
"""

from __future__ import annotations

import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Conversation, Lead, Message
from app.services.inbox_state import NOT_SALES_TAGS
from app.timeutil import local_to_utc, to_local

QUIET_DAYS = 3  # sem mandar nada há mais que isso = conversa nova
MAX_DAYS = 62  # período maior que isso mostra só os últimos 62 dias (a conta varre as mensagens)


def daily(db: Session, tenant_id: str, range_from: Optional[datetime.datetime],
          range_to: Optional[datetime.datetime], seller: str = "") -> dict:
    now = datetime.datetime.utcnow()
    end = min(range_to or now, now)
    today_local = to_local(end).date()
    first_day = to_local(range_from).date() if range_from else today_local - datetime.timedelta(days=29)
    first_day = max(first_day, today_local - datetime.timedelta(days=MAX_DAYS - 1))
    start = local_to_utc(datetime.datetime.combine(first_day, datetime.time.min))
    gap = datetime.timedelta(days=QUIET_DAYS)

    query = (
        db.query(Conversation.lead_id, Message.created_at, Lead.created_at)
        .join(Message, Message.conversation_id == Conversation.id)
        .join(Lead, Lead.id == Conversation.lead_id)
        .filter(
            Conversation.tenant_id == tenant_id,
            Message.direction == "in",
            Message.created_at >= start - gap,
            Message.created_at <= end,
            Lead.is_group.is_(False),
            Lead.deleted_at.is_(None),
            Lead.tag.notin_(NOT_SALES_TAGS),
        )
    )
    if seller:
        query = query.filter(Lead.assigned_user_id == seller)

    days: dict = {}
    last: dict = {}  # lead -> última mensagem do cliente vista
    for lead_id, sent_at, lead_created in query.order_by(Message.created_at).yield_per(5000):
        previous = last.get(lead_id)
        last[lead_id] = sent_at
        if sent_at < start or (previous is not None and sent_at - previous <= gap):
            continue
        day = to_local(sent_at).date()
        row = days.setdefault(day, {"total": 0, "new": 0, "back": 0})
        row["total"] += 1
        # sem mensagem nos 3 dias antes: lead novo (entrou nesse dia ou depois do começo) ou voltou
        if previous is None and to_local(lead_created).date() >= day - datetime.timedelta(days=1):
            row["new"] += 1
        else:
            row["back"] += 1

    rows = []
    day = today_local
    while day >= first_day:
        data = days.get(day, {"total": 0, "new": 0, "back": 0})
        rows.append({"day": day, **data})
        day -= datetime.timedelta(days=1)
    peak = max((r["total"] for r in rows), default=0)
    return {
        "rows": rows,
        "peak": peak,
        "total": sum(r["total"] for r in rows),
        "new": sum(r["new"] for r in rows),
        "back": sum(r["back"] for r in rows),
        "quiet_days": QUIET_DAYS,
        "capped": bool(range_from) and to_local(range_from).date() < first_day,
    }
