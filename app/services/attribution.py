"""Captura de origem dos leads.

Três caminhos diferentes convergem para o mesmo registro (UtmAttribution):

1. Formulário do site: UTMs + fbclid/gclid vêm direto no POST do formulário
   (o site precisa repassar os parâmetros da URL, ver `parse_site_form_utms`).

2. Anúncio "Clique para WhatsApp" da Meta: o próprio webhook da Cloud API
   entrega um objeto `referral` na primeira mensagem com `ctwa_clid`, id do
   anúncio, etc. Não precisa de nenhuma ponte — é nativo.

3. Google Ads -> WhatsApp: não existe equivalente nativo, então usamos uma
   landing page (bridge) que guarda o gclid/UTMs num `ClickBridge` com um
   código curto, embute esse código na mensagem pré-preenchida do wa.me, e
   aqui casamos o código quando a mensagem chega no webhook.
"""

from __future__ import annotations

import random
import re
import string

from sqlalchemy.orm import Session

from app.models import ClickBridge, Lead, UtmAttribution
from app.services.meta_ads_lookup import fetch_ad_names

TRACKING_TAG_RE = re.compile(r"#([A-Z0-9]{6,10})\b")


def generate_tracking_code(db: Session, length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    while True:
        code = "".join(random.choices(alphabet, k=length))
        if not db.query(ClickBridge).filter(ClickBridge.tracking_code == code).first():
            return code


def build_whatsapp_bridge_link(phone_e164: str, tracking_code: str, prefilled_text: str) -> str:
    """Monta o link wa.me com o texto pré-preenchido + código de rastreio embutido.

    O código vai visível no fim da mensagem (ex: "Quero saber mais! #A1B2C3D4").
    Isso é intencional: precisa sobreviver ao envio real da mensagem para o
    número aparecer no corpo do texto que chega no webhook.
    """
    import urllib.parse

    phone_digits = re.sub(r"\D", "", phone_e164)
    text = f"{prefilled_text} #{tracking_code}"
    return f"https://wa.me/{phone_digits}?text={urllib.parse.quote(text)}"


def extract_tracking_code(message_body: str) -> str | None:
    match = TRACKING_TAG_RE.search(message_body or "")
    return match.group(1) if match else None


def normalize_br_phone(raw: str) -> str:
    """'(21) 99999-1234' -> '5521999991234' (só dígitos, com DDI 55)."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) in (10, 11):
        digits = "55" + digits
    return digits


def _phone_variants(phone: str) -> set:
    """WhatsApp às vezes entrega celular sem o 9º dígito (5521 9xxxx-xxxx vs 5521 xxxx-xxxx)."""
    variants = {phone}
    if phone.startswith("55") and len(phone) == 13 and phone[4] == "9":
        variants.add(phone[:4] + phone[5:])
    if phone.startswith("55") and len(phone) == 12:
        variants.add(phone[:4] + "9" + phone[4:])
    return variants


URL_PARAMS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "gclid", "fbclid")


def from_urls(text: str) -> dict:
    """UTMs e gclid/fbclid que vieram só dentro do endereço da página (ex: o Leadster manda a URL do
    site com ?utm_campaign=...&gclid=..., sem os campos separados). {} se não tiver nenhum."""
    from urllib.parse import parse_qs, urlsplit

    found = {}
    for url in re.findall(r"https?://\S+", text or ""):
        query = parse_qs(urlsplit(url).query)
        for key in URL_PARAMS:
            value = (query.get(key) or [""])[-1].strip()
            if value and key not in found:
                found[key] = value[:250]
    return found


def bing_click(*texts) -> bool:
    """📊 Clique de anúncio do Bing (o Microsoft põe ?msclkid=... no endereço) em algum desses textos/valores."""
    return any(re.search(r"(^|[?&\s])msclkid=\w", str(t or "")) or str(t or "").startswith("msclkid=") for t in texts)


def mark_bing(tenant, data: dict, *texts) -> None:
    """Recurso "bing_ads": lead que veio de clique no Bing e chegou sem utm_source/gclid vira Bing (cpc)."""
    from app import features

    if (tenant is not None and features.has(tenant, "bing_ads") and not data.get("utm_source") and not data.get("gclid")
            and bing_click(*texts)):
        data["utm_source"], data["utm_medium"] = "bing", data.get("utm_medium") or "cpc"


def is_empty(att: UtmAttribution | None) -> bool:
    """Origem sem nada que diga de onde veio (ex: clique no link do site sem UTM): pode ser trocada."""
    return att is None or not any((att.utm_source, att.utm_campaign, att.gclid, att.fbclid, att.fbc, att.ctwa_clid, att.ad_id))


def _drop_empty(db: Session, lead: Lead) -> bool:
    """Apaga a origem vazia do lead pra gravar a de verdade. False = o lead já tem origem de verdade."""
    att = db.query(UtmAttribution).filter(UtmAttribution.lead_id == lead.id).first()
    if att is None:
        return True
    if not is_empty(att):
        return False
    db.delete(att)
    db.flush()
    db.expire(lead, ["attribution"])
    return True


def attribution_from_click_bridge(db: Session, lead: Lead, message_body: str) -> UtmAttribution | None:
    import datetime

    code = extract_tracking_code(message_body)
    bridge = None
    if code:
        bridge = db.query(ClickBridge).filter(ClickBridge.tracking_code == code).first()
    if bridge is None and lead.phone:
        # sem código na mensagem (a pessoa apagou?): casa pelo telefone do formulário, clique das últimas 24h
        since = datetime.datetime.utcnow() - datetime.timedelta(hours=24)
        bridge = (
            db.query(ClickBridge)
            .filter(
                ClickBridge.tenant_id == lead.tenant_id,
                ClickBridge.lead_phone.in_(_phone_variants(lead.phone)),
                ClickBridge.consumed_at.is_(None),
                ClickBridge.created_at >= since,
            )
            .order_by(ClickBridge.created_at.desc())
            .first()
        )
        code = bridge.tracking_code if bridge else None
    if not bridge or bridge.consumed_at:
        return None
    if not any((bridge.utm_source, bridge.utm_campaign, bridge.gclid, bridge.fbclid, bridge.ad_id)) and lead.attribution is not None:
        return None  # clique sem origem não apaga nada
    if not _drop_empty(db, lead):
        return None

    attribution = UtmAttribution(
        lead_id=lead.id,
        utm_source=bridge.utm_source,
        utm_medium=bridge.utm_medium,
        utm_campaign=bridge.utm_campaign,
        utm_content=bridge.utm_content,
        utm_term=bridge.utm_term,
        gclid=bridge.gclid,
        fbclid=bridge.fbclid,
        ad_id=bridge.ad_id or "",
        tracking_code=code,
    )
    bridge.consumed_at = datetime.datetime.utcnow()
    db.add(bridge)
    db.add(attribution)
    db.commit()
    db.refresh(attribution)
    _front(db, lead)
    return attribution


def _front(db: Session, lead: Lead) -> None:
    """🎯 Recurso "frentes": lead de campanha com frente conhecida já entra marcado."""
    try:
        from app.services import ficha_clinica

        ficha_clinica.apply_to_lead(db, lead)
    except Exception:  # nunca atrapalha a chegada do lead
        db.rollback()


def attribution_from_ctwa_referral(db: Session, lead: Lead, referral: dict) -> UtmAttribution:
    """`referral` é o objeto que a Cloud API manda no webhook quando o lead
    veio de um anúncio "Clique para WhatsApp" da Meta. Formato típico:
    {"source_id": "<ad_id>", "source_url": "...", "headline": "...",
     "ctwa_clid": "..."}
    """
    if not _drop_empty(db, lead):
        return lead.attribution
    ad_id = referral.get("source_id", "")
    ad_names = fetch_ad_names(ad_id)

    attribution = UtmAttribution(
        lead_id=lead.id,
        ctwa_clid=referral.get("ctwa_clid", ""),
        ad_id=ad_id,
        ad_source_url=referral.get("source_url", ""),
        ad_headline=referral.get("headline", ""),
        utm_source="meta_ctwa",
        utm_medium="whatsapp_ad",
        utm_campaign=ad_names["campaign_name"],
        utm_content=ad_names["ad_name"],
        utm_term=ad_names["adset_name"],
    )
    db.add(attribution)
    db.commit()
    db.refresh(attribution)
    _front(db, lead)
    return attribution


def attribution_from_site_form(db: Session, lead: Lead, form_data: dict) -> UtmAttribution:
    attribution = UtmAttribution(
        lead_id=lead.id,
        utm_source=form_data.get("utm_source", ""),
        utm_medium=form_data.get("utm_medium", ""),
        utm_campaign=form_data.get("utm_campaign", ""),
        utm_content=form_data.get("utm_content", ""),
        utm_term=form_data.get("utm_term", ""),
        gclid=form_data.get("gclid", ""),
        fbclid=form_data.get("fbclid", ""),
        fbc=form_data.get("fbc", ""),
        fbp=form_data.get("fbp", ""),
    )
    db.add(attribution)
    db.commit()
    db.refresh(attribution)
    _front(db, lead)
    return attribution
