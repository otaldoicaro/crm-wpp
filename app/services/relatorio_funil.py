"""📋 Relatório do funil (recurso "relatorio_funil"): o resumo que a clínica manda no grupo, calculado do CRM.

  Investimento · Valor por lead · Leads agência · Leads clínica · Leads de fora · Agendamento · Comparecimento ·
  Fechamento · Faturamento por dentista · Ticket médio

Definições (combinadas com o cliente, ver docs/clientes/ortoclinic.md):
  - Leads - agência = quem chegou por anúncio (campanha, clique pro WhatsApp ou anúncio identificado);
  - Leads - clínica = os da agência, menos "Contato inválido" e "Nunca respondeu" (a base dos percentuais);
  - Leads de fora = entre os da clínica, os perdidos como "Fora do perfil / região";
  - Agendamento = chegou em "Avaliação agendada" (ou depois); Comparecimento = agenda marcada como "veio";
  - Fechamento = etapa Fechada; Faturamento = soma do valor do tratamento da ficha (por dentista que atendeu).
Os dias de antes do CRM entrar no ar podem ser lançados à mão (Tenant.ficha_opcoes["relatorios_manuais"])."""

from __future__ import annotations

import datetime
import json
import uuid

from sqlalchemy import func

from app import features
from app.models import Appointment, CampaignSpend
from app.segments import INVALID_REASON, NEVER_REPLIED_REASON
from app.services import ficha_clinica, funnel
from app.timeutil import to_local

OUT_REASON = "Fora do perfil / região"
MAX_MANUAL = 24


def enabled(tenant) -> bool:
    return features.has(tenant, "relatorio_funil")


def _has_ad(lead) -> bool:
    att = getattr(lead, "attribution", None)
    return bool(att and (att.utm_campaign or att.ctwa_clid or att.ad_id))


def _day(value) -> str:
    return to_local(value).strftime("%d/%m") if value else ""


def _derive(r: dict) -> dict:
    """Percentuais, valor por lead e ticket (os do texto), a partir dos números brutos."""
    base = r["leads_cl"]

    def pct(n):
        return round(100 * n / base) if base else 0

    r["valor_lead"] = r["invest"] / r["leads_ag"] if r["leads_ag"] else 0
    r["pct_fora"], r["pct_agend"], r["pct_comp"] = pct(r["fora"]), pct(r["agend"]), pct(r["comp"])
    r["ticket"] = r["fat"] / r["fech"] if r["fech"] else 0
    return r


def build(db, tenant, leads: list, stages: list, range_from, range_to) -> dict:
    """Relatório do período, dos leads que entraram nele (os mesmos do resto do Dashboard)."""
    ads = [lead for lead in leads if _has_ad(lead)]
    clinic = [lead for lead in ads if lead.loss_reason not in (INVALID_REASON, NEVER_REPLIED_REASON)]
    scheduled = funnel.stage_named(stages, "Avaliação agendada", "Agendada")
    lv = funnel.levels(stages)
    agend = sum(1 for lead in clinic if scheduled is not None and ((lead.reached_order or 0) >= scheduled.order
                                                                  or lead.stage_id in lv["won_ids"]))
    ids = [lead.id for lead in clinic]
    came = db.query(func.count(func.distinct(Appointment.lead_id))).filter(
        Appointment.tenant_id == tenant.id, Appointment.status == "veio", Appointment.lead_id.in_(ids or [""])).scalar() or 0
    won = [lead for lead in clinic if lead.stage_id in lv["won_ids"]]
    per_dentist: dict = {}
    total = 0.0
    for lead in won:
        p = ficha_clinica.load(lead)
        value = float(p.get("valor_tratamento") or 0)
        total += value
        name = p.get("dentista") or "Sem dentista informado"
        per_dentist[name] = per_dentist.get(name, 0.0) + value
    order = ficha_clinica.options(tenant).get("dentistas", [])
    dentists = [(n, per_dentist.get(n, 0.0)) for n in order] + [(n, v) for n, v in per_dentist.items() if n not in order]
    spend_q = db.query(func.sum(CampaignSpend.spend)).filter(CampaignSpend.tenant_id == tenant.id)
    if range_from:
        spend_q = spend_q.filter(CampaignSpend.date >= to_local(range_from).date())
    if range_to:
        spend_q = spend_q.filter(CampaignSpend.date <= to_local(range_to).date())
    first = _day(range_from) or "início"
    last = _day(range_to) or _day(datetime.datetime.utcnow())
    return _derive({
        "periodo": f"{first} a {last}", "invest": float(spend_q.scalar() or 0), "leads_ag": len(ads), "leads_cl": len(clinic),
        "fora": sum(1 for lead in clinic if lead.loss_reason == OUT_REASON), "agend": agend, "comp": int(came),
        "fech": len(won), "fat": total, "dentistas": dentists,
    })


def brl(value) -> str:
    return "R$" + f"{float(value or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def text(r: dict, title: str) -> str:
    """A mensagem pro grupo, no formato que a clínica já usa."""
    lines = [
        f"FUNIL DE VENDAS {title.upper()}", f"Período: {r['periodo']}", f"Investimento: {brl(r['invest'])}",
        f"Valor leads: {brl(r['valor_lead'])}", f"Leads - agência: {r['leads_ag']}", f"Leads - clínica: {r['leads_cl']}",
        f"Leads de fora: {r['fora']} ({r['pct_fora']}%)", f"*Agendamento: {r['agend']} ({r['pct_agend']}%)",
        f"*Comparecimento: {r['comp']} ({r['pct_comp']}%)", f"*Fechamento: {r['fech']}",
    ]
    lines += [f"{name}: {brl(value)}" for name, value in r.get("dentistas", [])]
    lines += [f"Faturamento: {brl(r['fat'])}", f"*TICKET MÉDIO: {brl(r['ticket'])}"]
    return "\n".join(lines)


# ---- período lançado à mão (dias de antes do CRM, ou ajustes) ----
def _raw(tenant) -> dict:
    try:
        data = json.loads(getattr(tenant, "ficha_opcoes", "") or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def manual_list(tenant) -> list:
    items = _raw(tenant).get("relatorios_manuais")
    return [_derive(dict(i)) for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def _num(value) -> float:
    from app.services.ficha_clinica import money

    return money(value) or 0.0


def save_manual(tenant, form) -> str:
    """Grava um período lançado à mão. Devolve o erro, ou ""."""
    period = " ".join(str(form.get("periodo", "")).split())[:40]
    if not period:
        return "Informe o período (ex: 01/12 a 21/12)."
    dentists = []
    for line in str(form.get("dentistas", "")).splitlines()[:20]:
        name, _, value = line.partition(":")
        if name.strip():
            dentists.append([" ".join(name.split())[:60], _num(value)])
    report = {
        "id": uuid.uuid4().hex[:10], "periodo": period, "invest": _num(form.get("invest")),
        "leads_ag": int(_num(form.get("leads_ag"))), "leads_cl": int(_num(form.get("leads_cl"))),
        "fora": int(_num(form.get("fora"))), "agend": int(_num(form.get("agend"))), "comp": int(_num(form.get("comp"))),
        "fech": int(_num(form.get("fech"))), "fat": _num(form.get("fat")) or sum(v for _, v in dentists), "dentistas": dentists,
    }
    data = _raw(tenant)
    data["relatorios_manuais"] = ([report] + list(data.get("relatorios_manuais") or []))[:MAX_MANUAL]
    tenant.ficha_opcoes = json.dumps(data, ensure_ascii=False)
    return ""


def delete_manual(tenant, report_id: str) -> None:
    data = _raw(tenant)
    data["relatorios_manuais"] = [i for i in data.get("relatorios_manuais") or [] if isinstance(i, dict) and i.get("id") != report_id]
    tenant.ficha_opcoes = json.dumps(data, ensure_ascii=False)
