"""👀 Visão simples do tráfego (pra doutora): quanto investiu, quantas pessoas chegaram e o que cada frente trouxe.
Sem tabela de campanha, sem alerta técnico: isso fica na visão completa do tráfego."""

from __future__ import annotations

from app.services import ficha_clinica


def build(tenant, tree: dict) -> dict:
    total = tree["total"]
    fronts = {f: {"front": f, "spend": 0.0, "contacts": 0, "people": 0, "follows": 0, "campaigns": 0}
              for f in ficha_clinica.fronts(tenant)}
    fronts[""] = {"front": "Sem frente definida", "spend": 0.0, "contacts": 0, "people": 0, "follows": 0, "campaigns": 0}
    for camp in tree["campaigns"]:
        row = fronts[ficha_clinica.campaign_front(tenant, camp["name"]) or ""]
        row["spend"] += camp["spend"]
        row["contacts"] += camp["meta_conversations"]
        row["people"] += camp["leads"]
        row["follows"] += camp["follows"]
        row["campaigns"] += 1
    rows = []
    for row in fronts.values():
        if row["front"] == "Sem frente definida" and not row["campaigns"]:
            continue
        row["per_contact"] = row["spend"] / row["people"] if row["people"] and row["spend"] else None
        row["per_follower"] = row["spend"] / row["follows"] if row["follows"] and row["spend"] else None
        rows.append(row)
    return {
        "spend": total["spend"], "contacts": total["meta_conversations"], "people": total["leads"], "won": total["won"],
        "per_contact": total["spend"] / total["leads"] if total["leads"] and total["spend"] else None,
        "fronts": rows,
    }
