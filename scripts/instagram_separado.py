"""📸 Tira do Pipeline/Inbox do WhatsApp os contatos do Instagram que ainda não viraram lead de verdade.

Com o recurso "instagram_separado", o Direct novo fica só na aba 📸 Instagram até alguém clicar em ➡️ Virar lead.
Este script faz o mesmo com os contatos do Instagram que entraram ANTES: quem veio pelo Direct, não é cliente/
Time/Outro, não ganhou nem perdeu e não chegou em Qualificado (nem passou disso) vai pra aba 📸 Instagram.
Quem já avançou no funil continua onde está.
Também vão pra lá os contatos do Instagram SEM NENHUMA mensagem marcados como Time/Outro: sobraram do erro de
antes de 14/12/2026 (a mensagem do Instagram não era salva) e ficavam no Inbox do WhatsApp como "Sem mensagens ainda".

No terminal do VPS (o 1º argumento é o identificador do cliente no CRM):
    docker exec -i crm-app python -m scripts.instagram_separado junta            # só mostra
    docker exec -i crm-app python -m scripts.instagram_separado junta --aplicar  # move pra aba 📸 Instagram
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # pasta do CRM

from app.db import SessionLocal
from app.models import Conversation, Lead, Message, Tenant
from app.services import funnel, instagram
from app.services.inbox_state import INSTA_TAG


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--aplicar" in sys.argv
    if not args:
        print("use: python -m scripts.instagram_separado <identificador do cliente> [--aplicar]")
        return
    db = SessionLocal()
    try:
        tenant = db.query(Tenant).filter(Tenant.subdomain == args[0]).first()
        if tenant is None:
            print(f"cliente '{args[0]}' não encontrado")
            return
        stages = funnel._stages(db, tenant.id)
        lv = funnel.levels(stages)
        closed = {st.id for st in stages if st.is_won or st.is_lost}
        leads = (
            db.query(Lead)
            .filter(Lead.tenant_id == tenant.id, Lead.phone.like(f"{instagram.PREFIX}%"), Lead.deleted_at.is_(None),
                    Lead.tag == "", Lead.is_group.is_(False))
            .order_by(Lead.created_at)
            .all()
        )
        moved = kept = 0
        for lead in leads:
            if lead.stage_id in closed or (lead.reached_order or 0) >= lv["qualified"]:
                kept += 1
                continue
            msgs = (db.query(Message.id).join(Conversation, Conversation.id == Message.conversation_id)
                    .filter(Conversation.lead_id == lead.id, Message.direction == "in").count())
            moved += 1
            print(f"  {lead.created_at:%d/%m/%Y}  {(lead.name or '?')[:32]:32}  {(lead.stage.name if lead.stage else '—')[:20]:20}  "
                  f"{msgs} mensagem(ns) do contato{'  (vazia: não aparece na aba)' if not msgs else ''}")
            if apply:
                lead.tag = INSTA_TAG
        # vazios marcados Time/Outro (sobra do erro em que a mensagem não era salva)
        empty_tagged = 0
        for lead in (db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.phone.like(f"{instagram.PREFIX}%"),
                                           Lead.deleted_at.is_(None), Lead.tag.in_(("time", "outro"))).all()):
            has_msgs = (db.query(Message.id).join(Conversation, Conversation.id == Message.conversation_id)
                        .filter(Conversation.lead_id == lead.id, Message.direction != "note").first())
            if has_msgs:
                continue
            empty_tagged += 1
            print(f"  {lead.created_at:%d/%m/%Y}  {(lead.name or '?')[:32]:32}  {lead.tag:20}  vazio (sobra do erro)")
            if apply:
                lead.tag = INSTA_TAG
        if apply:
            db.commit()
        if empty_tagged:
            print(f"\nVazios marcados Time/Outro {'tirados' if apply else 'que saem'} do Inbox do WhatsApp: {empty_tagged}")
        print(f"\nContatos do Instagram: {len(leads)} · ficam no Pipeline (já avançaram/fecharam): {kept} · "
              f"{'foram pra aba 📸 Instagram' if apply else 'vão pra aba 📸 Instagram'}: {moved}")
        if (moved or empty_tagged) and not apply:
            print("Pra mover, rode de novo com --aplicar no final.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
