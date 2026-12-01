"""📣 Leads de anúncio "Clique para WhatsApp" que entraram pela UAZAPI sem o id do anúncio.

A UAZAPI escreve o id do anúncio como "sourceID" (o Evolution escrevia "sourceId") e o CRM só lia o
segundo: o lead chegava marcado como Meta, mas sem campanha, e sumia da tabela de campanhas do
Dashboard de tráfego. A leitura já foi corrigida; este script busca na UAZAPI a 1ª mensagem de cada
lead afetado, pega o id do anúncio e grava no lead (com o nome da campanha/conjunto/anúncio).

Vale pra todos os clientes. Sem --aplicar só mostra quantos acha. O número depois do comando é
quantos dias olhar pra trás (padrão 15).
    docker exec -i crm-app python -m scripts.anuncio_uazapi
    docker exec -i crm-app python -m scripts.anuncio_uazapi 15 --aplicar
"""

import datetime
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # pasta do CRM

from app.db import SessionLocal
from app.models import Conversation, Lead, Tenant, UtmAttribution, WhatsAppNumber
from app.services import uazapi_client
from app.services.meta_ads_lookup import fetch_ad_names


def _find_ad(token: str, jids: list):
    """Anúncio (referral) da 1ª mensagem do cliente que trouxer o id, ou None."""
    from app.routers.webhooks_evolution import _referral_from_context
    from app.routers.webhooks_uazapi import parse

    for jid in jids:
        offset = 0
        for _ in range(3):
            try:
                page = uazapi_client.find_messages(token, chat_id=jid, limit=100, offset=offset)
            except uazapi_client.UazapiError:
                break
            items = sorted(page["messages"], key=lambda i: int(i.get("messageTimestamp") or 0))
            for item in items:
                if item.get("fromMe"):
                    continue
                referral = _referral_from_context(parse(item)[2] or {})
                if referral and referral["source_id"]:
                    return referral
            if not page["hasMore"]:
                break
            offset = page["nextOffset"]
    return None


def main() -> None:
    from app.routers.webhooks_evolution import jid_variants

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--aplicar" in sys.argv
    days = int(args[0]) if args and args[0].isdigit() else 15
    since = datetime.datetime.utcnow() - datetime.timedelta(days=days)
    db = SessionLocal()
    try:
        for tenant in db.query(Tenant).all():
            numbers = {n.id: n for n in db.query(WhatsAppNumber).filter(
                WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.provider == uazapi_client.PROVIDER,
                WhatsAppNumber.access_token != "")}
            if not numbers:
                continue
            rows = (db.query(UtmAttribution, Lead).join(Lead, Lead.id == UtmAttribution.lead_id)
                    .filter(Lead.tenant_id == tenant.id, Lead.created_at >= since, Lead.deleted_at.is_(None),
                            UtmAttribution.ctwa_clid != "", UtmAttribution.ad_id == "").all())
            if not rows:
                continue
            print(f"\n===== {tenant.name}: {len(rows)} leads de anúncio sem o id do anúncio (últimos {days} dias)")
            found = 0
            campaigns = Counter()
            for att, lead in rows:
                convs = (db.query(Conversation).filter(Conversation.lead_id == lead.id,
                                                       Conversation.whatsapp_number_id.in_(list(numbers)))
                         .order_by(Conversation.created_at).all())
                referral = None
                for conv in convs:
                    if not lead.phone:
                        break
                    jids = jid_variants(db, [f"{lead.phone}@s.whatsapp.net"])
                    referral = _find_ad(numbers[conv.whatsapp_number_id].access_token, jids)
                    if referral:
                        break
                if not referral:
                    continue
                found += 1
                names = fetch_ad_names(referral["source_id"])
                campaigns[names["campaign_name"] or f"anúncio {referral['source_id']} (sem nome)"] += 1
                if apply:
                    att.ad_id = referral["source_id"][:60]
                    att.ad_source_url = att.ad_source_url or referral["source_url"][:500]
                    att.ad_headline = att.ad_headline or referral["headline"][:255]
                    if names["campaign_name"] and not att.utm_campaign:
                        att.utm_campaign, att.utm_term, att.utm_content = (
                            names["campaign_name"], names["adset_name"], names["ad_name"])
                    db.add(att)
                    db.commit()
            print(f"   id do anúncio encontrado na UAZAPI: {found} de {len(rows)}")
            for name, n in campaigns.most_common(15):
                print(f"      {n:4}  {name[:80]}")
        if not apply:
            print("\nnada foi gravado: rode de novo com --aplicar pra gravar")
        else:
            print("\npronto: o Dashboard de tráfego já mostra esses leads nas campanhas")
    finally:
        db.close()


if __name__ == "__main__":
    main()
