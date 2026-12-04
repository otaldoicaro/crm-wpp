"""💬 Recupera a origem (campanha) dos leads antigos do Leadster (chat do site).

O Leadster manda as UTMs e o gclid só dentro do endereço da página (Página: https://...?utm_campaign=...&gclid=...).
Até o ajuste, o CRM guardava esse endereço no formulário do lead, mas não lia a campanha: o lead ficava
"Direto" e não aparecia (nem como MQL) no 📣 Tráfego. Este script, pra um cliente, acha os leads do
Leadster, mostra a plataforma/campanha/faturamento/MQL de cada um e, com --aplicar, completa a origem com o que
está no endereço (origem vazia, origem sem o gclid, que ficava "Orgânico" em vez de Google, ou campanha gravada com "+" no
lugar dos espaços).

No terminal do VPS (o 1º argumento é o identificador do cliente no CRM):
    docker exec -i crm-app python -m scripts.origem_leadster junta            # só mostra
    docker exec -i crm-app python -m scripts.origem_leadster junta --aplicar  # grava a origem
"""

import os
import sys
from urllib.parse import unquote_plus

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # pasta do CRM

from app.db import SessionLocal
from app.models import Lead, Tenant, UtmAttribution
from app.services import attribution, funnel, lead_profile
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
        fixed = no_utm = ok = 0
        is_qualified = funnel.is_qualified(funnel._stages(db, tenant.id), tenant)
        for lead in leads:
            found = attribution.from_urls(lead.form_details)
            att = lead.attribution
            before = resolve_platform(att) if not attribution.is_empty(att) else "direct"
            # o que o endereço tem e a origem gravada não tem (origem vazia: tudo; com origem: só os campos em branco)
            missing = {k: v for k, v in found.items() if attribution.is_empty(att) or not getattr(att, k, "")}
            # campanha gravada com "+" no lugar do espaço ("search+|+max+conv"): escreve do jeito certo
            if att is not None and not attribution.is_empty(att):
                for k in ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"):
                    value = getattr(att, k, "") or ""
                    if "+" in value or "%" in value:
                        missing[k] = unquote_plus(value)[:250]
            after = before
            if missing:
                fake = UtmAttribution(**{k: (missing.get(k) or (getattr(att, k, "") if att is not None else "")) for k in KEYS})
                after = resolve_platform(fake)
            if not found:
                no_utm += 1
            status = "✅ ok" if not missing or (after == before and before != "direct" and not any(
                "+" in (getattr(att, k, "") or "") or "%" in (getattr(att, k, "") or "") for k in missing)) else "🔧 corrige"
            if status == "🔧 corrige":
                fixed += 1
                if apply:
                    if attribution.is_empty(att) and attribution._drop_empty(db, lead):
                        db.add(UtmAttribution(lead_id=lead.id, **{k: found.get(k, "") for k in KEYS}))
                    else:
                        for k, v in missing.items():
                            setattr(att, k, v)
                    db.flush()
                    db.expire(lead, ["attribution"])
            else:
                ok += 1
            camp = (att.utm_campaign if att is not None and att.utm_campaign else found.get("utm_campaign", "")) or "(sem campanha)"
            print(f"  {lead.created_at:%d/%m/%Y}  {(lead.name or lead.phone or '?')[:24]:24}  {status:10}  "
                  f"{PLATFORM_LABEL.get(before, before)} → {PLATFORM_LABEL.get(after, after):8}  {camp[:40]:40}  "
                  f"fat: {lead_profile._answers(lead).get('faturamento', '—')[:28]:28}  MQL: {'sim' if is_qualified(lead) else 'não'}")
        if apply:
            db.commit()
        print(f"\nLeads do Leadster: {len(leads)} · já certos: {ok} · sem UTM no endereço: {no_utm} · "
              f"{'corrigidos' if apply else 'dá pra corrigir'}: {fixed}")
        if fixed and not apply:
            print("Pra gravar, rode de novo com --aplicar no final.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
