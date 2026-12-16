"""💬 Mensagens-gatilho (recurso "mensagens_gatilho"): o admin cadastra mensagens em ⚙ Configurações e diz pra qual etapa
cada uma leva o lead. Quando a equipe envia uma mensagem que bate (pelo CRM ou pelo celular), o lead avança sozinho e a
conversa ganha uma nota. Regras:
- só AVANÇA: lead que já está na etapa, depois dela, ou em Fechada/Perdida não muda;
- o que bate é o texto fixo: {variáveis} do cadastro (ex: {nome}, {valor}) valem qualquer coisa;
- espaços, maiúsculas e acentos não importam."""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

from app import features
from app.models import Conversation, Lead, Message, PipelineStage, StageTrigger

MIN_FRAGMENT = 6  # trecho fixo muito curto não identifica a mensagem


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9$%,.:/@]+", " ", text).split())


def fragments(template: str) -> list:
    """Trechos fixos do cadastro, na ordem (o que está fora das {variáveis})."""
    return [f for f in (_plain(part) for part in re.split(r"\{[^}]*\}", template or "")) if f]


def matches(template: str, body: str) -> bool:
    frags = fragments(template)
    if not frags or sum(len(f) for f in frags) < MIN_FRAGMENT:
        return False
    plain, pos = _plain(body), 0
    for frag in frags:
        found = plain.find(frag, pos)
        if found < 0:
            return False
        pos = found + len(frag)
    return True


def find(db, lead: Lead, body: str) -> Optional[StageTrigger]:
    """O gatilho mais específico (mais texto fixo) que bate com a mensagem."""
    triggers = db.query(StageTrigger).filter(StageTrigger.tenant_id == lead.tenant_id, StageTrigger.is_active.is_(True)).all()
    hits = [t for t in triggers if t.stage_id and matches(t.text, body)]
    return max(hits, key=lambda t: sum(len(f) for f in fragments(t.text)), default=None)


def on_outbound(db, lead: Lead, body: str) -> bool:
    """A equipe enviou `body`. Devolve True se o lead mudou de etapa."""
    from app.services import funnel

    tenant = lead.tenant
    if lead.is_group or not body or tenant is None or not features.has(tenant, "mensagens_gatilho"):
        return False
    stage = db.get(PipelineStage, lead.stage_id) if lead.stage_id else None  # a atual (lead.stage pode estar velho)
    if stage is None or stage.is_won or stage.is_lost:
        return False
    trigger = find(db, lead, body)
    if trigger is None:
        return False
    target = db.get(PipelineStage, trigger.stage_id)
    if target is None or target.tenant_id != lead.tenant_id or target.order <= stage.order:
        return False
    funnel.set_stage(lead, target)
    conv = db.query(Conversation).filter(Conversation.lead_id == lead.id).order_by(Conversation.last_message_at.desc()).first()
    if conv is not None:
        db.add(Message(conversation_id=conv.id, direction="note",
                       body=f"💬 Etapa automática: {target.name} — mensagem “{trigger.name}” enviada"))
    lead.suggest_kind = ""
    db.add(lead)
    return True
