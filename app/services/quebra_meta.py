"""🚨 Alerta de diferença: conversas iniciadas que o Meta conta x pessoas que realmente chegaram
no WhatsApp (leads do CRM ligados à campanha/conjunto). Só aparece no painel de Tráfego."""

from __future__ import annotations

from app import features
from app.models import KpiGoal

METRIC = "limite_quebra"  # guardado em KpiGoal (target = % do limite)
DEFAULT_LIMIT = 20.0
MIN_BASE = 5  # com menos conversas que isso a diferença é só ruído: não alerta


def enabled(tenant) -> bool:
    return features.has(tenant, "alerta_quebra_meta")


def limit(db, tenant_id: str) -> float:
    goal = db.query(KpiGoal).filter(KpiGoal.tenant_id == tenant_id, KpiGoal.metric == METRIC).first()
    return goal.target if goal and goal.target > 0 else DEFAULT_LIMIT


def check(meta: int, people: int, limit_pct: float):
    """None se está dentro do limite; senão {gap, meta, people, more}. gap = diferença ÷ o maior dos dois."""
    meta, people = meta or 0, people or 0
    big = max(meta, people)
    if big < MIN_BASE:
        return None
    gap = abs(meta - people) / big * 100
    if gap <= limit_pct:
        return None
    return {"gap": gap, "meta": meta, "people": people,
            "more": "Meta contou mais" if meta > people else "WhatsApp tem mais"}


def alerts(tree: dict, limit_pct: float) -> list:
    """Linhas fora do limite, por campanha e por conjunto: [{level, campaign, name, gap, meta, people, more}]."""
    out = []
    for camp in (tree or {}).get("campaigns", []):
        found = check(camp["meta_conversations"], camp["leads"], limit_pct)
        if found:
            out.append({**found, "level": "Campanha", "campaign": camp["name"], "name": camp["name"]})
        for adset in camp["children"]:
            found = check(adset["meta_conversations"], adset["leads"], limit_pct)
            if found:
                out.append({**found, "level": "Conjunto", "campaign": camp["name"], "name": adset["name"]})
    return sorted(out, key=lambda a: a["gap"], reverse=True)
