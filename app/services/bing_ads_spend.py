"""📊 Gasto do Microsoft Advertising (Bing) no CRM, pelo mesmo caminho do Google Ads: um script que roda
dentro da conta do Microsoft Advertising do cliente (Ferramentas → Scripts), 1x por dia.

Sem API (que pede token de desenvolvedor): o script lê, dia a dia, o gasto, as impressões e os cliques de
cada grupo de anúncios dos últimos 30 dias (seletor com forDateRange + getStats, o que a Microsoft documenta)
e manda pra /webhooks/bing-ads/<id do cliente>?chave=<key_for>. O CRM troca esses dias (rodar de novo nunca
duplica). O gasto cai em campaign_spend (platform="bing") e aparece no 📊 Tráfego, casando com os leads
pelo nome da campanha (utm_campaign, com utm_source=bing).
Aparece em ⚙ Configurações → Integrações só no CRM com o recurso "bing_ads".
"""

from __future__ import annotations

import hashlib
import hmac

from app.config import SECRET_KEY

SOURCE = "bing_ads_script"


def key_for(tenant_id: str) -> str:
    """Chave do endereço de cada cliente (tirada do SECRET_KEY do servidor, fora do código)."""
    return hmac.new(SECRET_KEY.encode(), f"bing-ads|{tenant_id}".encode(), hashlib.sha256).hexdigest()[:32]


def valid_key(tenant_id: str, key: str) -> bool:
    return bool(key) and hmac.compare_digest(key_for(tenant_id), key)


def save(db, tenant_id: str, payload: dict) -> int:
    from app.services import google_ads_spend

    return google_ads_spend.save(db, tenant_id, payload, platform="bing", source=SOURCE)


def last_sync(db, tenant_id: str):
    """(último dia com gasto, total de linhas) pra mostrar no card."""
    from sqlalchemy import func

    from app.models import CampaignSpend

    return db.query(func.max(CampaignSpend.date), func.count(CampaignSpend.id)).filter(
        CampaignSpend.tenant_id == tenant_id, CampaignSpend.source == SOURCE).one()


SCRIPT = """// CRM da Agência Junta: manda o gasto das campanhas do Microsoft Advertising (Bing) pro CRM.
// Rode 1x (Executar) e programe pra rodar Diariamente.
var CRM_URL = "%(url)s";
var DIAS = 30;

function dataObj(d) { return { year: d.getFullYear(), month: d.getMonth() + 1, day: d.getDate() }; }
function dataIso(d) {
  var m = d.getMonth() + 1, x = d.getDate();
  return d.getFullYear() + "-" + (m < 10 ? "0" : "") + m + "-" + (x < 10 ? "0" : "") + x;
}

function main() {
  var hoje = new Date();
  var linhas = [];
  var de = "";
  for (var i = DIAS - 1; i >= 0; i--) {
    var d = new Date(hoje.getTime() - i * 24 * 60 * 60 * 1000);
    var dia = dataObj(d), data = dataIso(d);
    if (!de) de = data;
    var grupos = AdsApp.adGroups().forDateRange(dia, dia).get();
    while (grupos.hasNext()) {
      var g = grupos.next();
      var s = g.getStats();
      if (!s.getImpressions() && !s.getCost()) continue;
      linhas.push({
        date: data,
        campaign: g.getCampaign().getName(),
        adset: g.getName(),
        spend: s.getCost(),
        impressions: s.getImpressions(),
        clicks: s.getClicks()
      });
    }
  }
  var resposta = UrlFetchApp.fetch(CRM_URL, {
    method: "POST",
    contentType: "application/json",
    headers: { "Content-Type": "application/json" },
    payload: JSON.stringify({ from: de, rows: linhas })
  });
  Logger.log("CRM respondeu " + resposta.getResponseCode() + ": " + resposta.getContentText());
}
"""


def endpoint(tenant) -> str:
    from app.tenancy import public_url

    return f"{public_url(tenant)}/webhooks/bing-ads/{tenant.id}?chave={key_for(tenant.id)}"


def script_for(tenant) -> str:
    return SCRIPT % {"url": endpoint(tenant)}
