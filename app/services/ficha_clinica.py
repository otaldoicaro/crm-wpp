"""📋 Ficha do lead da clínica (recurso "ficha_clinica"). Guarda tudo em Lead.profile (JSON) e a frente em Lead.front.
As listas de procedimentos e objeções são do cliente: o admin adiciona/tira em ⚙ Configurações (Tenant.ficha_opcoes).
Valor que já foi salvo continua aparecendo mesmo se a opção for tirada da lista depois."""

from __future__ import annotations

import json
import re

FRENTES = ["Paciente particular", "Paciente modelo", "Mentoria"]
MENTORIA = "Mentoria"
DEFAULTS = {
    "procedimentos": ["Full Face", "Preenchimento", "Bioestimulador", "Toxina", "Outro"],
    "objecoes": ["Preço", "Quer pensar", "Distância", "Medo", "Sem horário"],
}


def _raw(tenant) -> dict:
    try:
        data = json.loads(getattr(tenant, "ficha_opcoes", "") or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _norm(name: str) -> str:
    return " ".join(str(name or "").lower().split())[:160]


def campaign_map(tenant) -> dict:
    """{nome da campanha em minúsculas: frente} já confirmado pelo admin no painel de Tráfego."""
    raw = _raw(tenant).get("frente_campanha")
    return {k: v for k, v in raw.items() if v in FRENTES} if isinstance(raw, dict) else {}


def guess(name: str) -> str:
    """Frente que o NOME da campanha deixa claro ('' se não dá pra saber: aí o painel pergunta)."""
    n = _norm(name)
    if "mentor" in n:
        return MENTORIA
    if "modelo" in n:
        return "Paciente modelo"
    if "particular" in n:
        return "Paciente particular"
    return ""


def campaign_front(tenant, name: str) -> str:
    """Confirmada pelo admin; senão a que o nome da campanha deixa clara; senão ''."""
    return campaign_map(tenant).get(_norm(name)) or guess(name)


def set_campaign_front(tenant, name: str, front: str) -> None:
    data = _raw(tenant)
    mapping = dict(data.get("frente_campanha") or {})
    if front in FRENTES:
        mapping[_norm(name)] = front
    else:
        mapping.pop(_norm(name), None)
    data["frente_campanha"] = mapping
    tenant.ficha_opcoes = json.dumps(data, ensure_ascii=False)


def apply_to_lead(db, lead) -> bool:
    """Lead de campanha com frente conhecida entra já marcado (só se ainda não tem frente)."""
    from app import features
    from app.models import Tenant

    att = getattr(lead, "attribution", None)
    if lead.front or att is None or not att.utm_campaign:
        return False
    tenant = db.get(Tenant, lead.tenant_id)
    if not features.has(tenant, "frentes"):
        return False
    front = campaign_front(tenant, att.utm_campaign)
    if not front:
        return False
    lead.front = front
    db.commit()
    return True


def options(tenant) -> dict:
    try:
        saved = json.loads(getattr(tenant, "ficha_opcoes", "") or "{}")
    except ValueError:
        saved = {}
    return {k: [str(x).strip()[:60] for x in saved.get(k, DEFAULTS[k]) if str(x).strip()] or list(DEFAULTS[k]) for k in DEFAULTS}


def save_options(tenant, form) -> None:
    data = _raw(tenant)  # guarda o resto (ex: frente de cada campanha)
    for key in DEFAULTS:
        seen, items = set(), []
        for line in str(form.get(key, "")).splitlines():
            line = " ".join(line.split())[:60]
            if line and line.lower() not in seen:
                seen.add(line.lower())
                items.append(line)
        data[key] = items[:40] or list(DEFAULTS[key])
    tenant.ficha_opcoes = json.dumps(data, ensure_ascii=False)


def load(lead) -> dict:
    try:
        data = json.loads(lead.profile or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def money(value):
    text = re.sub(r"[^\d,.]", "", str(value or ""))
    if not text:
        return None
    text = text.replace(".", "").replace(",", ".") if "," in text else (text.replace(".", "") if re.search(r"\.\d{3}$", text) or text.count(".") > 1 else text)
    try:
        number = round(float(text), 2)
    except ValueError:
        return None
    return number if number >= 0 else None


def save_from_form(lead, tenant, form, keep_notes: bool = False) -> None:
    """Lê o formulário. Texto livre é cortado; frente só aceita as 3; os campos de mentoria só valem na frente Mentoria."""
    data = load(lead)
    opts = options(tenant)

    def pick(key, allowed):
        value = " ".join(str(form.get(key, "")).split())[:60]
        return value if (not value or value in allowed or value == data.get(key)) else data.get(key, "")

    data["procura"] = pick("procura", opts["procedimentos"])
    data["objecao"] = pick("objecao", opts["objecoes"])
    data["procedimento_fechado"] = pick("procedimento_fechado", opts["procedimentos"])
    for key in ("valor_consulta", "valor_tratamento", "valor_mentoria"):
        data[key] = money(form.get(key))
    data["profissao"] = " ".join(str(form.get("profissao", "")).split())[:80]
    if not keep_notes:  # quem só vê a partir de uma data não enxerga (nem sobrescreve) a anotação antiga da ficha
        data["notas"] = str(form.get("notas", "")).strip()[:5000]
    front = str(form.get("frente", ""))
    lead.front = front if front in FRENTES else ""
    lead.profile = json.dumps({k: v for k, v in data.items() if v not in ("", None)}, ensure_ascii=False)
