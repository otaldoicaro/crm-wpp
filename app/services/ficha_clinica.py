"""📋 Ficha do lead da clínica (recurso "ficha_clinica"). Guarda tudo em Lead.profile (JSON) e a frente em Lead.front.
As listas de procedimentos e objeções são do cliente: o admin adiciona/tira em ⚙ Configurações (Tenant.ficha_opcoes).
Valor que já foi salvo continua aparecendo mesmo se a opção for tirada da lista depois."""

from __future__ import annotations

import json
import re
import unicodedata

from app import segments

# Padrão (ramo "clínica de harmonização"). Cada ramo traz as suas em app/segments.py ("fronts", "front_keywords",
# "mentoria_front", "ficha_defaults"); o admin pode trocar a lista de frentes em ⚙ Configurações quando o ramo deixa
# ("fronts_editable"). Sem tenant, vale o padrão.
FRENTES = ["Paciente particular", "Paciente modelo", "Mentoria"]
MENTORIA = "Mentoria"
LEGACY_KEYWORDS = {"Mentoria": ("mentor",), "Paciente modelo": ("modelo",), "Paciente particular": ("particular",)}
DEFAULTS = {
    "procedimentos": ["Full Face", "Preenchimento", "Bioestimulador", "Toxina", "Outro"],
    "objecoes": ["Preço", "Quer pensar", "Distância", "Medo", "Sem horário"],
}


def _seg(tenant) -> dict:
    return segments.segment_for(tenant) if tenant is not None else {}


def fronts(tenant=None) -> list:
    """Frentes deste cliente: as que o admin salvou (se o ramo deixa), senão as do ramo, senão as padrão."""
    seg = _seg(tenant)
    if seg.get("fronts_editable"):
        saved = _raw(tenant).get("frentes")
        if isinstance(saved, list):
            items = [" ".join(str(x).split())[:40] for x in saved]
            items = list(dict.fromkeys(x for x in items if x))
            if items:
                return items
    return list(seg.get("fronts") or FRENTES)


def mentoria(tenant=None) -> str:
    """Nome da frente com campos de mentoria ('' = este cliente não tem)."""
    if tenant is None:
        return MENTORIA
    front = _seg(tenant).get("mentoria_front", "")
    return front if front in fronts(tenant) else ""


def _fold(name: str) -> str:
    text = unicodedata.normalize("NFD", str(name or "").lower())
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Mn").split())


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
    allowed = fronts(tenant)
    return {k: v for k, v in raw.items() if v in allowed} if isinstance(raw, dict) else {}


def guess(name: str, tenant=None) -> str:
    """Frente que o NOME da campanha deixa claro ('' se não dá pra saber: aí o painel pergunta).
    Palavras do ramo (front_keywords); sem elas, o nome da própria frente dentro do nome da campanha."""
    n = _fold(name)
    allowed = fronts(tenant)
    words = _seg(tenant).get("front_keywords") or (LEGACY_KEYWORDS if tenant is None else {})
    for front, keys in words.items():
        if front in allowed and any(k in n for k in keys):
            return front
    if tenant is not None:
        for front in allowed:
            if _fold(front) in n:
                return front
    return ""


def campaign_front(tenant, name: str) -> str:
    """Confirmada pelo admin; senão a que o nome da campanha deixa clara; senão ''."""
    return campaign_map(tenant).get(_norm(name)) or guess(name, tenant)


def set_campaign_front(tenant, name: str, front: str) -> None:
    data = _raw(tenant)
    mapping = dict(data.get("frente_campanha") or {})
    if front in fronts(tenant):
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


def _keys(tenant=None) -> tuple:
    """Listas editáveis da ficha: procedimentos e objeções, mais "dentistas" nos ramos que usam (quem atendeu)."""
    extra = tuple(k for k in (_seg(tenant).get("ficha_defaults") or {}) if k not in DEFAULTS)
    return tuple(DEFAULTS) + extra


def defaults(tenant=None) -> dict:
    mine = _seg(tenant).get("ficha_defaults") or {}
    return {k: list(mine.get(k) or DEFAULTS.get(k, [])) for k in _keys(tenant)}


def options(tenant) -> dict:
    saved, base = _raw(tenant), defaults(tenant)
    return {k: [str(x).strip()[:60] for x in saved.get(k, base[k]) if str(x).strip()] or list(base[k]) for k in base}


def save_options(tenant, form) -> None:
    data = _raw(tenant)  # guarda o resto (ex: frente de cada campanha)
    base = defaults(tenant)
    if _seg(tenant).get("fronts_editable") and "frentes" in form:  # lista de frentes (uma por linha)
        items = list(dict.fromkeys(" ".join(line.split())[:40] for line in str(form.get("frentes", "")).splitlines()))
        data["frentes"] = [x for x in items if x][:20] or list(_seg(tenant).get("fronts") or FRENTES)
    for key in base:
        seen, items = set(), []
        for line in str(form.get(key, "")).splitlines():
            line = " ".join(line.split())[:60]
            if line and line.lower() not in seen:
                seen.add(line.lower())
                items.append(line)
        data[key] = items[:40] or list(base[key])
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
    if "dentistas" in opts:  # quem atendeu (relatório do funil: faturamento por dentista)
        data["dentista"] = pick("dentista", opts["dentistas"])
    data["procedimento_fechado"] = pick("procedimento_fechado", opts["procedimentos"])
    for key in ("valor_consulta", "valor_tratamento", "valor_mentoria"):
        data[key] = money(form.get(key))
    data["profissao"] = " ".join(str(form.get("profissao", "")).split())[:80] if mentoria(tenant) else data.get("profissao", "")
    if not keep_notes:  # quem só vê a partir de uma data não enxerga (nem sobrescreve) a anotação antiga da ficha
        data["notas"] = str(form.get("notas", "")).strip()[:5000]
    front = str(form.get("frente", ""))
    lead.front = front if front in fronts(tenant) else ""
    lead.profile = json.dumps({k: v for k, v in data.items() if v not in ("", None)}, ensure_ascii=False)
