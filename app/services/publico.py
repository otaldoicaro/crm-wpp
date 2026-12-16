"""🧊🔥 Público frio / quente, lido do NOME da campanha (ex: "… | t4-frio | …" = frio; "… | t3-envt | …" = quente,
público de envolvimento). Só olha o nome; não depende de nada do Meta."""

from __future__ import annotations

from sqlalchemy import or_

FRIO_LIKE = ("%t4-%", "%frio%")
QUENTE_LIKE = ("%t3-%", "%quente%", "%envolvimento%")


def of(campaign: str) -> str:
    """'frio', 'quente' ou '' (nome sem a marcação)."""
    n = (campaign or "").lower()
    if "t3-" in n or "quente" in n or "envolvimento" in n:
        return "quente"
    if "t4-" in n or "frio" in n:
        return "frio"
    return ""


LABEL = {"frio": "Frio", "quente": "Quente", "": "—"}


def condition(kind: str, column):
    """Condição SQL sobre a coluna do nome da campanha (UtmAttribution.utm_campaign)."""
    patterns = QUENTE_LIKE if kind == "quente" else FRIO_LIKE
    return or_(*[column.ilike(p) for p in patterns])
