"""💬 Recupera a origem (campanha) dos leads antigos do Leadster (chat do site).

O Leadster manda as UTMs e o gclid só dentro do endereço da página (Página: https://...?utm_campaign=...&gclid=...).
Até o ajuste, o CRM guardava esse endereço no formulário do lead, mas não lia a campanha: o lead ficava
"Direto" e não aparecia (nem como MQL) no 📣 Tráfego. Este script, pra um cliente, acha os leads do
Leadster sem origem que têm UTMs/gclid no endereço, mostra e (com --aplicar) grava a origem.

No terminal do VPS (o 1º argumento é o identificador do cliente no CRM):
    docker exec -i crm-app python -m scripts.origem_leadster junta            # só mostra
    docker exec -i crm-app python -m scripts.origem_leadster junta --aplicar  # grava a origem
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # pasta do CRM

from app.db import SessionLocal
from app.models import Lead, Tenant, UtmAttribution
from app.services import attribution, lead_profile
from app.services.platform import PLATFORM_LABEL, resolve_platform

KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "gclid", "fbclid", "fbc", "fbp", "ad_id")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--aplicar" in sys.argv
    if not args:
        print("use: python -m scripts.origem_leadster <identificador do cliente> [--aplicar]")
        return
    db = SessionLocal()
    try:
        tenant = db.query(Tenant).filter(Tenant.subdomain == args[0]).first()
        if tenant is None:
            print(f"cliente '{args[0]}' não encontrado")
            return
        leads = (
            db.query(Lead)
            .filter(Lead.tenant_id == tenant.id, Lead.form_details.like("%Leadster%"), Lead.deleted_at.is_(None))
            .order_by(Lead.created_at)
            .all()
        )
        fixed = already = no_utm = 0
        for lead in leads:
            if not attribution.is_empty(lead.attribution):
                already += 1
                continue
            found = attribution.from_urls(lead.form_details)
            if not found:
                no_utm += 1
                continue
            fixed += 1
            if apply and attribution._drop_empty(db, lead):
                db.add(UtmAttribution(lead_id=lead.id, **{k: found.get(k, "") for k in KEYS}))
                db.flush()
                db.expire(lead, ["attribution"])
            fake = UtmAttribution(**{k: found.get(k, "") for k in KEYS})
            answers = lead_profile._answers(lead)
            print(f"  {lead.created_at:%d/%m/%Y}  {(lead.name or lead.phone or '?')[:28]:28}  "
                  f"{PLATFORM_LABEL.get(resolve_platform(fake), '?'):8}  {found.get('utm_campaign', '(sem campanha)')[:45]:45}  "
                  f"faturamento: {answers.get('faturamento', '—')}")
        if apply:
            db.commit()
        print(f"\nLeads do Leadster: {len(leads)} · já tinham origem: {already} · sem UTM no endereço: {no_utm} · "
              f"{'origem gravada' if apply else 'dá pra recuperar'}: {fixed}")
        if fixed and not apply:
            print("Pra gravar, rode de novo com --aplicar no final.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
