"""📊 Procura os leads antigos que vieram do Bing (Microsoft Advertising) e acerta a origem deles.

Até o recurso "bing_ads", o CRM não reconhecia o clique do Bing: o lead ficava "Direto" (ou Google, quando o link
do anúncio do Bing tinha utm_source=google copiado do Google Ads). Este script, pra um cliente, acha os leads com
sinal de Bing e mostra a plataforma antes → depois, a campanha, o faturamento e se é MQL. Com --aplicar, grava
utm_source=bing (e a campanha que estiver no endereço).

Sinais de Bing:
  - "msclkid=" (código de clique do Bing) no endereço da página guardado no lead;
  - utm_source com "bing"/"microsoft" no endereço, mas a origem gravada diferente;
  - utm_campaign igual ao nome de uma campanha do Bing que já mandou gasto pro CRM (script do Bing),
    gravada como outra plataforma.

No terminal do VPS (o 1º argumento é o identificador do cliente no CRM):
    docker exec -i crm-app python -m scripts.origem_bing junta            # só mostra
    docker exec -i crm-app python -m scripts.origem_bing junta --aplicar  # grava a origem
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # pasta do CRM

from app.db import SessionLocal
from app.models import CampaignSpend, Lead, Tenant, UtmAttribution
from app.services import attribution, lead_profile
from app.services.platform import PLATFORM_LABEL, resolve_platform


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--aplicar" in sys.argv
    if not args:
        print("use: python -m scripts.origem_bing <identificador do cliente> [--aplicar]")
        return
    db = SessionLocal()
    try:
        tenant = db.query(Tenant).filter(Tenant.subdomain == args[0]).first()
        if tenant is None:
            print(f"cliente '{args[0]}' não encontrado")
            return
        bing_campaigns = {_norm(name) for (name,) in db.query(CampaignSpend.campaign).filter(
            CampaignSpend.tenant_id == tenant.id, CampaignSpend.platform == "bing").distinct()}
        print(f"Campanhas do Bing que já mandaram gasto: {len(bing_campaigns)}")
        leads = db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None)).order_by(Lead.created_at).all()
        found_n = 0
        for lead in leads:
            att = lead.attribution
            before = resolve_platform(att) if not attribution.is_empty(att) else "direct"
            if before == "bing" or (att is not None and att.gclid):  # gclid = clique do Google de verdade
                continue
            texts = [lead.form_details or "", (att.ad_source_url if att is not None else "") or ""]
            from_url = attribution.from_urls(" ".join(texts))
            campaign = (att.utm_campaign if att is not None and att.utm_campaign else "") or from_url.get("utm_campaign", "")
            reason = ""
            if attribution.bing_click(*texts) or any("msclkid=" in t for t in texts):
                reason = "msclkid no endereço"
            elif any(w in (from_url.get("utm_source", "") or "").lower() for w in ("bing", "microsoft")):
                reason = "utm_source=bing no endereço"
            elif campaign and _norm(campaign) in bing_campaigns:
                reason = "campanha do Bing"
            if not reason:
                continue
            found_n += 1
            if apply:
                values = {"utm_source": "bing", "utm_medium": (att.utm_medium if att is not None and att.utm_medium else "") or "cpc"}
                if campaign:
                    values["utm_campaign"] = campaign[:160]
                for k in ("utm_content", "utm_term"):
                    if from_url.get(k) and not (att is not None and getattr(att, k, "")):
                        values[k] = from_url[k][:160]
                if att is None:
                    db.add(UtmAttribution(lead_id=lead.id, **values))
                else:
                    for k, v in values.items():
                        setattr(att, k, v)
                db.flush()
            mql = "sim" if lead_profile.money_qualified(lead) else "não"
            print(f"  {lead.created_at:%d/%m/%Y}  {(lead.name or lead.phone or '?')[:24]:24}  "
                  f"{PLATFORM_LABEL.get(before, before)} → Bing  {(campaign or '(sem campanha)')[:42]:42}  ({reason})  "
                  f"fat: {lead_profile._answers(lead).get('faturamento', '—')[:24]:24}  MQL: {mql}")
        if apply:
            db.commit()
        print(f"\nLeads com sinal de Bing: {found_n} · {'corrigidos' if apply else 'dá pra corrigir'}: {found_n}")
        if found_n and not apply:
            print("Pra gravar, rode de novo com --aplicar no final.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
