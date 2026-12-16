"""📸 Crescimento do perfil do Instagram (recurso "instagram_perfil"). Cruza duas fontes:
  - Meta Business (Graph API do Instagram): seguidores, novos seguidores por dia e alcance do perfil;
  - gerenciador de anúncios (CampaignSpend.follows): quantos desses seguidores o Meta atribui aos anúncios.
Orgânicos = novos seguidores − os dos anúncios. Usa o mesmo token META_ADS_ACCESS_TOKEN dos anúncios; se ele não tiver a
permissão de insights do Instagram, a tela mostra o aviso em vez de números inventados."""

from __future__ import annotations

import datetime
import logging

import requests
from sqlalchemy import func

from app import features
from app.config import META_ADS_ACCESS_TOKEN
from app.models import CampaignSpend, InstagramDaily, Tenant
from app.services.meta_spend import GRAPH, MetaError, _clean_ids, _get

logger = logging.getLogger("instagram_perfil")
DAYS = 30  # o Meta só entrega os últimos 30 dias de "seguidores por dia"
status: dict = {}  # tenant.id -> {"at": datetime, "error": str}


def enabled(tenant) -> bool:
    return features.has(tenant, "instagram_perfil")


def detect_account(db, tenant: Tenant) -> str:
    """Conta do Instagram ligada à conta de anúncios do cliente (a primeira)."""
    for account in _clean_ids(tenant.meta_ad_accounts):
        data = _get(f"{GRAPH}/act_{account}/instagram_accounts", {"fields": "id,username", "limit": 5})
        for item in data.get("data", []):
            tenant.instagram_account_id = str(item.get("id", ""))
            tenant.instagram_username = str(item.get("username", ""))[:80]
            db.commit()
            return tenant.instagram_account_id
    return ""


def _series(ig_id: str, metric: str, since: datetime.date, until: datetime.date) -> dict:
    """{data: valor} de uma métrica diária."""
    data = _get(f"{GRAPH}/{ig_id}/insights", {
        "metric": metric, "period": "day",
        "since": since.isoformat(), "until": (until + datetime.timedelta(days=1)).isoformat()})
    out = {}
    for block in data.get("data", []):
        for v in block.get("values", []):
            day = str(v.get("end_time", ""))[:10]  # o Meta data o dia pelo FIM do período
            if day:
                out[datetime.date.fromisoformat(day) - datetime.timedelta(days=1)] = int(v.get("value") or 0)
    return out


def sync_tenant(db, tenant: Tenant) -> int:
    """Busca e grava os últimos DAYS dias. Devolve quantos dias gravou. Erro vira aviso na tela (nunca derruba a busca de anúncios)."""
    if not (enabled(tenant) and META_ADS_ACCESS_TOKEN):
        return 0
    try:
        ig_id = tenant.instagram_account_id or detect_account(db, tenant)
        if not ig_id:
            raise MetaError("Não achei um Instagram ligado à conta de anúncios deste cliente.")
        profile = _get(f"{GRAPH}/{ig_id}", {"fields": "followers_count,username"})
        today = datetime.date.today()
        since = today - datetime.timedelta(days=DAYS - 1)
        gains = _series(ig_id, "follower_count", since, today)
        reach = _series(ig_id, "reach", since, today)
        total = int(profile.get("followers_count") or 0)
        if profile.get("username"):
            tenant.instagram_username = str(profile["username"])[:80]
        db.query(InstagramDaily).filter(InstagramDaily.tenant_id == tenant.id, InstagramDaily.date >= since).delete(synchronize_session=False)
        followers, day = total, today
        while day >= since:  # seguidores no fim de cada dia: de trás pra frente, a partir do total de hoje
            db.add(InstagramDaily(tenant_id=tenant.id, date=day, followers=followers, new_followers=gains.get(day, 0), reach=reach.get(day, 0)))
            followers -= gains.get(day, 0)
            day -= datetime.timedelta(days=1)
        db.commit()
        status[tenant.id] = {"at": datetime.datetime.utcnow(), "error": ""}
        return DAYS
    except (MetaError, requests.RequestException, ValueError) as exc:
        db.rollback()
        status[tenant.id] = {"at": datetime.datetime.utcnow(), "error": str(exc)[:300]}
        logger.warning("instagram_perfil: %s falhou: %s", tenant.name, exc)
        return 0


def build(db, tenant: Tenant, days: int = 30) -> dict:
    """Números da tela: por dia (novos, pelo anúncio, orgânicos, alcance) e totais do período."""
    today = datetime.date.today()
    since = today - datetime.timedelta(days=days - 1)
    rows = {r.date: r for r in db.query(InstagramDaily).filter(InstagramDaily.tenant_id == tenant.id, InstagramDaily.date >= since)}
    ads = dict(db.query(CampaignSpend.date, func.sum(CampaignSpend.follows)).filter(
        CampaignSpend.tenant_id == tenant.id, CampaignSpend.date >= since).group_by(CampaignSpend.date).all())
    series = []
    for i in range(days):
        d = since + datetime.timedelta(days=i)
        r = rows.get(d)
        new = r.new_followers if r else 0
        by_ads = int(ads.get(d) or 0)
        series.append({"date": d, "followers": r.followers if r else None, "new": new, "ads": min(by_ads, new) if r else by_ads,
                       "organic": max(new - by_ads, 0), "reach": r.reach if r else 0})
    first = next((s["followers"] for s in series if s["followers"] is not None), None)
    last = next((s["followers"] for s in reversed(series) if s["followers"] is not None), None)
    new_total, ads_total = sum(s["new"] for s in series), sum(s["ads"] for s in series)
    start = (first - series[0]["new"]) if first is not None else None
    return {
        "username": tenant.instagram_username, "followers": last, "new": new_total, "ads": ads_total,
        "organic": max(new_total - ads_total, 0), "reach": sum(s["reach"] for s in series),
        "growth": (new_total / start * 100) if start else None, "series": series,
        "max_new": max([s["new"] for s in series] + [1]), "has_data": bool(rows),
        "status": status.get(tenant.id),
    }
