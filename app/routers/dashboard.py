import base64
import contextvars
import datetime
from types import SimpleNamespace
import json
import logging
import os
import re
import threading
from urllib.parse import quote, unquote, urlencode
import time
from typing import List, Optional

import requests
from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db import get_db
from app.deps import current_tenant, current_user_required
from app.services import companies
from app.services.inbox_state import NOT_SALES_TAGS
from app.models import StageTrigger, CampaignSpend, Conversation, ConversionEvent, KpiGoal, Lead, LeadComment, Message, PipelineStage, Tenant, User, WhatsAppNumber
from app import features, segments
from app.services import teams, uazapi_client
from app.services import mql_report
from app.services import after_hours, autofollow, autostage, car_deal, channels, comments, deals, handover, invalid_contact, lead_profile, ficha_clinica, trash, notify, products, evolution_client, ownership, receipts, first_contact, followup, funnel, inbox_state, media_store, messaging, meta_spend, publico, quebra_meta, relatorio_funil, visao_cliente, new_conversations, response_times, suggestions, traffic, triggers
from app.services.conversions.dispatcher import dispatch_stage_conversion
from app.routers.quick_replies import replies_for_js
from app.services.people import removed_user_ids, team_members
from app.services.platform import PLATFORM_LABEL, resolve_platform
from app.services.messaging import media_kind_for_mime
from app.templating import templates
from app.timeutil import fmt_local, local_to_utc, to_local

logger = logging.getLogger("dashboard")
router = APIRouter()

STAGE_COLOR_PALETTE = ["#4285F4", "#f2a71b", "#8b5cf6", "#22c55e", "#e21b3c", "#06b6d4", "#ec4899"]


def _stage_colors(stages: list[PipelineStage]) -> dict[str, str]:
    return {stage.id: STAGE_COLOR_PALETTE[i % len(STAGE_COLOR_PALETTE)] for i, stage in enumerate(stages)}


# o que as telas de lista usam de cada lead, carregado em lote
LEAD_CARD_LOAD = (selectinload(Lead.attribution), selectinload(Lead.conversations), joinedload(Lead.assigned_user))

PIPELINE_COL_LIMIT = 30  # cartões por coluna; "ver mais" soma de 30 em 30


def _own_number_ids(db: Session, user: User) -> list:
    return [nid for (nid,) in db.query(WhatsAppNumber.id).filter(WhatsAppNumber.owner_user_id == user.id)]


def _visible_lead(db: Session, tenant: Tenant, user: User, lead_id: str) -> Optional[Lead]:
    """Lead pelo id, se esta pessoa pode ver: admin vê todos; vendedor os dele, os que têm conversa
    no WhatsApp dele (cliente que fala com 2 vendedores) e os dos colegas da equipe dele (👥)."""
    query = db.query(Lead).filter(Lead.id == lead_id, Lead.tenant_id == tenant.id)
    if user.role != "admin":
        peers = teams.peer_ids(db, user)
        query = query.filter(or_(Lead.assigned_user_id == user.id, Lead.conversations.any(
            Conversation.whatsapp_number_id.in_(_own_number_ids(db, user))),
            *([teams.shared_condition(peers)] if peers else [])))
    return query.first()


def _since_scope(user: User) -> bool:
    """🔐 Perfil "só a partir de uma data": a anotação da ficha (sem data guardada) fica escondida; ele anota nos comentários."""
    from app.services import access

    scope = access.scope_for(user)
    return bool(scope and scope.since is not None)


def _passed_away(lead: Lead, user: User) -> bool:
    """↪ Vendedor que passou este lead pra outro (e não é mais dele): só consulta na aba "Repassados"."""
    return (user.role != "admin" and bool(lead.assigned_user_id) and lead.assigned_user_id != user.id
            and user.id in (lead.passed_by or "").split(","))


def _visible_conversation(db: Session, tenant: Tenant, user: User, conversation) -> Optional[Lead]:
    """Lead da conversa, se esta pessoa pode ver ESSA conversa (🔒 Time/Outro: só a do WhatsApp dela)."""
    if conversation is None or conversation.tenant_id != tenant.id:
        return None
    lead = _visible_lead(db, tenant, user, conversation.lead_id)
    return lead if lead is not None and conversation in handover.visible_conversations(lead, user) else None


def _period_bounds(date_range: str, date_from: str, date_to: str):
    """(início, fim) em UTC pros filtros de período; None = sem limite."""
    if date_range == "custom":
        parsed_from, parsed_to = _parse_date(date_from), _parse_date(date_to)
        return (
            local_to_utc(datetime.datetime.combine(parsed_from, datetime.time.min)) if parsed_from else None,
            local_to_utc(datetime.datetime.combine(parsed_to, datetime.time.max)) if parsed_to else None,
        )
    return _range_from(datetime.datetime.utcnow(), date_range), None


ORDER_LABELS = [("recentes", "Mais recentes primeiro"), ("espera", "Esperando há mais tempo primeiro")]


def _waiting_order() -> list:
    """Ordem "esperando há mais tempo": primeiro quem espera resposta nossa (do que espera há
    mais tempo pro mais novo), depois o resto. Mesma regra do "⏳ aguardando há X"."""
    never_answered = and_(Lead.first_response_at.is_(None), Lead.settled_at.is_(None))
    waiting = or_(never_answered, response_times.awaiting_reply_sql())
    since = case((Lead.first_response_at.is_(None), Lead.created_at), else_=Lead.last_inbound_at)
    return [case((waiting, 0), else_=1), since.asc()]


PIPE_ORDER_LABELS = [("recentes", "Mais recentes"), ("antigos", "Mais antigos"), ("espera", "Esperando há mais tempo")]
PIPE_COL_ORDER_COOKIE = "pipeline_ordem_col"


def _pipeline_order(mode: str) -> list:
    """Ordem dos cards numa coluna. "Recentes/antigos" = pela entrada do lead NESTA etapa."""
    entered = func.coalesce(Lead.stage_entered_at, Lead.created_at)
    if mode == "antigos":
        return [entered.asc()]
    if mode == "espera":
        return _waiting_order() + [entered.asc()]
    return [entered.desc()]


def _pipeline_col_orders(request: Request, stages: list) -> dict:
    """Ordem escolhida em cada coluna ({etapa: modo}); trocar a ordem geral zera as das colunas.
    ?oc=<etapa>:<modo> muda uma coluna (modo vazio = volta a seguir a geral)."""
    valid = dict(PIPE_ORDER_LABELS)
    if "ordem" in request.query_params:
        return {}
    orders = {}
    for item in request.cookies.get(PIPE_COL_ORDER_COOKIE, "").split(","):
        stage_id, _, mode = item.partition(":")
        if stage_id and mode in valid:
            orders[stage_id] = mode
    for item in request.query_params.getlist("oc"):
        stage_id, _, mode = item.partition(":")
        if mode in valid:
            orders[stage_id] = mode
        else:
            orders.pop(stage_id, None)
    ids = {st.id for st in stages}
    return {k: v for k, v in orders.items() if k in ids}


def _order_choice(request: Request, cookie: str) -> str:
    value = request.query_params.get("ordem", request.cookies.get(cookie, "recentes"))
    return value if value in dict(ORDER_LABELS) else "recentes"


@router.get("/", response_class=HTMLResponse)
def pipeline_view(
    request: Request,
    date_range: str = "30d",
    date_from: str = "",
    date_to: str = "",
    seller: str = "",
    col: str = "",
    n: int = PIPELINE_COL_LIMIT,
    q: str = "",
    filtro: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Quadro do Pipeline. 🔎 q = procura o lead por nome ou telefone em qualquer período. Por padrão só leads que chegaram nos últimos 30 dias, sem
    arquivados, e no máximo 30 cartões por coluna (o total aparece no topo da coluna)."""
    stages = db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id).order_by(PipelineStage.order).all()
    # filtros lembrados: voltar pelo menu "Pipeline" abre do jeito que a pessoa deixou
    qp = request.query_params
    saved = (request.cookies.get("pipeline_filtro", "") + "|||||||").split("|")
    if not any(k in qp for k in ("date_range", "date_from", "date_to", "seller", "atrasados")):
        date_range, date_from, date_to, seller = saved[0] or date_range, saved[1], saved[2], saved[3]
        atrasados_saved = saved[4] == "1"
    else:
        atrasados_saved = qp.get("atrasados") == "1"
    # 💡 avisos / ⭐ favoritas / etiqueta (lead ou cliente): lembrados como os outros filtros
    aviso = qp.get("aviso", saved[5]) if qp.get("aviso", saved[5]) in dict(INBOX_AVISOS) else ""
    fav = "1" if qp.get("fav", saved[6]) == "1" else ""
    etiqueta = qp.get("etiqueta", saved[7]) if qp.get("etiqueta", saved[7]) in ("", "lead", "cliente") else ""
    range_from, range_to = _period_bounds(date_range, date_from, date_to)
    ordem = request.query_params.get("ordem", request.cookies.get("pipeline_ordem", "recentes"))
    if ordem not in dict(PIPE_ORDER_LABELS):
        ordem = "recentes"
    col_orders = _pipeline_col_orders(request, stages)

    base = db.query(Lead).filter(
        Lead.tenant_id == tenant.id, Lead.archived_at.is_(None), Lead.deleted_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS),
        Lead.is_group.is_(False), companies.not_joined(tenant),  # 🏢 contato juntado aparece dentro do card da empresa
    )
    q = q.strip()[:80]
    if q:  # 🔎 procurar um lead: em qualquer período, pra ver em que etapa ele está
        digits = "".join(ch for ch in q if ch.isdigit())
        base = base.filter(companies.search_condition(q))  # nome do contato, telefone ou empresa
    if range_from and not q:
        base = base.filter(Lead.created_at >= range_from)
    if range_to and not q:
        base = base.filter(Lead.created_at <= range_to)
    if user.role != "admin":
        seller = user.id  # cada vendedor vê só o pipeline dele
    if seller:
        base = base.filter(Lead.assigned_user_id == seller)
    atrasados = atrasados_saved
    if atrasados:  # só quem está parado na etapa, com follow-up pendente ou próximo contato vencido
        base = base.filter(followup.late_condition(tenant, stages))
    if aviso and _aviso_condition(db, tenant, aviso) is not None:
        base = base.filter(_aviso_condition(db, tenant, aviso))
    if fav:
        base = inbox_state.favorite_filter(base, user)
    if etiqueta:
        base = base.filter(Lead.tag == ("" if etiqueta == "lead" else "cliente"))

    side_on = features.has(tenant, "menu_lateral")  # 🧭 filtros rápidos do funil da clínica
    filtro = filtro if side_on and filtro in ("resposta", "mql", "sql", "frio", "quente") else ""
    if filtro == "resposta":  # a última mensagem é do cliente e ninguém respondeu ainda
        base = base.filter(Lead.last_inbound_at.isnot(None),
                           or_(Lead.last_outbound_at.is_(None), Lead.last_inbound_at > Lead.last_outbound_at))
    elif filtro in ("mql", "sql"):
        names = ("qualificado", "qualificada") if filtro == "mql" else ("agendada",)
        base = base.filter(Lead.stage_id.in_([st.id for st in stages if st.name.lower() in names]))
    elif filtro:
        from app.models import UtmAttribution

        base = base.filter(Lead.id.in_(select(UtmAttribution.lead_id).where(publico.condition(filtro, UtmAttribution.utm_campaign))))
    totals = dict(base.with_entities(Lead.stage_id, func.count(Lead.id)).group_by(Lead.stage_id).all())
    leads_by_stage: dict[str, list[Lead]] = {}
    for stage in stages:
        limit = max(n, PIPELINE_COL_LIMIT) if col == stage.id else PIPELINE_COL_LIMIT
        leads_by_stage[stage.id] = (
            base.filter(Lead.stage_id == stage.id)
            .options(*LEAD_CARD_LOAD)  # carrega origem/conversas/atendente junto (sem 1 consulta por cartão)
            .order_by(*_pipeline_order(col_orders.get(stage.id, ordem)))
            .limit(limit)
            .all()
        )
    shown = [lead for col_leads in leads_by_stage.values() for lead in col_leads]
    lead_platforms = {lead.id: resolve_platform(lead.attribution) for lead in shown}
    company_contacts = companies.contacts_by_main(db, tenant.id, [lead.id for lead in shown]) if companies.enabled(tenant) else {}
    archived_count = (
        db.query(func.count(Lead.id))
        .filter(Lead.tenant_id == tenant.id, Lead.archived_at.isnot(None), Lead.deleted_at.is_(None))
        .scalar()
    )

    response = templates.TemplateResponse(
        request,
        "pipeline.html",
        {
            "tenant": tenant,
            "user": user,
            "active_nav": "pipeline",
            "stages": stages,
            "leads_by_stage": leads_by_stage,
            "company_contacts": company_contacts,
            "totals": totals,
            "col_limit": PIPELINE_COL_LIMIT,
            "col": col,
            "n": n,
            "date_range": date_range,
            "date_from": date_from,
            "date_to": date_to,
            "date_range_labels": DATE_RANGE_LABELS,
            "seller": seller,
            "sellers": team_members(db, tenant.id),
            "archived_count": archived_count,
            "just_deleted": request.query_params.get("excluido") == "1",
            "novo_erro": request.query_params.get("novo_erro", "")[:300],
            "stage_colors": _stage_colors(stages),
            "lead_platforms": lead_platforms,
            "platform_labels": PLATFORM_LABEL,
            "ordem": ordem,
            "order_labels": PIPE_ORDER_LABELS,
            "col_orders": col_orders,
            "atrasados": atrasados,
            "aviso": aviso,
            "avisos": INBOX_AVISOS,
            "fav": fav,
            "etiqueta": etiqueta,
            "q": q,
            "filtro": filtro,
            "side_on": side_on,
            "found": sum(totals.values()) if q else 0,
        },
    )
    response.set_cookie("pipeline_ordem", ordem, httponly=True, samesite="lax")
    response.set_cookie(PIPE_COL_ORDER_COOKIE, ",".join(f"{k}:{v}" for k, v in col_orders.items()), httponly=True, samesite="lax")
    response.set_cookie(
        "pipeline_filtro", f"{date_range}|{date_from}|{date_to}|{seller if user.role == 'admin' else ''}|{'1' if atrasados else ''}|{aviso}|{fav}|{etiqueta}",
        httponly=True, samesite="lax",
    )
    return response


@router.get("/arquivados", response_class=HTMLResponse)
def archived_view(
    request: Request,
    busca: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    query = db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.archived_at.isnot(None), Lead.deleted_at.is_(None))
    if user.role != "admin":
        query = query.filter(Lead.assigned_user_id == user.id)
    busca = busca.strip()
    if busca:
        digits = "".join(ch for ch in busca if ch.isdigit())
        conditions = [Lead.name.ilike(f"%{busca}%"), Lead.company.ilike(f"%{busca}%")]  # 🏢 nome, telefone ou empresa
        if digits:
            conditions.append(Lead.phone.like(f"%{digits}%"))
        query = query.filter(or_(*conditions))
    total = query.count()
    leads = query.order_by(Lead.archived_at.desc()).limit(200).all()
    stages = {s.id: s for s in db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id)}
    return templates.TemplateResponse(
        request,
        "arquivados.html",
        {
            "tenant": tenant,
            "user": user,
            "active_nav": "pipeline",
            "leads": leads,
            "total": total,
            "busca": busca,
            "stage_by_id": stages,
        },
    )


@router.post("/leads/{lead_id}/arquivo")
def toggle_archive(
    lead_id: str,
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Arquiva (sai do Pipeline) ou restaura um lead manualmente."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    lead.archived_at = None if lead.archived_at else datetime.datetime.utcnow()
    db.add(lead)
    db.commit()
    return RedirectResponse(url=voltar if voltar.startswith("/") else "/", status_code=302)


@router.post("/leads/{lead_id}/excluir")
def delete_lead(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Manda o lead pra Lixeira (some de tudo). Fica registrado quem excluiu e quando."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    lead.deleted_at = datetime.datetime.utcnow()
    lead.deleted_by_user_id = user.id
    db.add(lead)
    db.commit()
    return RedirectResponse(url="/?excluido=1", status_code=302)


@router.post("/leads/excluir-em-massa")
def bulk_delete_leads(
    lead_ids: list[str] = Form(default=[]),
    voltar: str = Form("/dashboard"),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Admin: manda vários leads pra Lixeira de uma vez (cada um registra quem/quando)."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin pode excluir em massa")
    now = datetime.datetime.utcnow()
    count = (
        db.query(Lead)
        .filter(Lead.tenant_id == tenant.id, Lead.id.in_(lead_ids), Lead.deleted_at.is_(None))
        .update({Lead.deleted_at: now, Lead.deleted_by_user_id: user.id}, synchronize_session=False)
        if lead_ids
        else 0
    )
    db.commit()
    back = voltar if voltar.startswith("/") else "/dashboard"
    return RedirectResponse(url=f"{back}{'&' if '?' in back else '?'}excluidos={count}", status_code=302)


@router.get("/lixeira", response_class=HTMLResponse)
def trash_view(
    request: Request,
    busca: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin vê a Lixeira")
    query = db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.deleted_at.isnot(None))
    busca = busca.strip()
    if busca:
        digits = "".join(ch for ch in busca if ch.isdigit())
        conditions = [Lead.name.ilike(f"%{busca}%"), Lead.company.ilike(f"%{busca}%")]  # 🏢 nome, telefone ou empresa
        if digits:
            conditions.append(Lead.phone.like(f"%{digits}%"))
        query = query.filter(or_(*conditions))
    total = query.count()
    return templates.TemplateResponse(
        request,
        "lixeira.html",
        {
            "tenant": tenant,
            "user": user,
            "active_nav": "pipeline",
            "leads": query.order_by(Lead.deleted_at.desc()).limit(200).all(),
            "total": total,
            "keep_days": trash.KEEP_DAYS,
            "purge_date": trash.purge_date,
            "busca": busca,
        },
    )


@router.post("/leads/{lead_id}/restaurar")
def restore_lead(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin pode restaurar da Lixeira")
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    lead.deleted_at = None
    db.add(lead)
    db.commit()
    return RedirectResponse(url="/lixeira?salvo=1", status_code=302)


@router.get("/leads/{lead_id}", response_class=HTMLResponse)
def lead_detail(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead:
        return RedirectResponse(url="/")

    stages = db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id).order_by(PipelineStage.order).all()

    return templates.TemplateResponse(
        request,
        "lead_detail.html",
        {
            "tenant": tenant,
            "user": user,
            "active_nav": "pipeline",
            "lead": lead,
            "stages": stages,
            "won_stage_ids": [s.id for s in stages if s.is_won],
            "won_stage_name": next((s.name for s in stages if s.is_won), "Ganho"),
            "voltar": request.query_params.get("voltar", ""),
            "platform": resolve_platform(lead.attribution),
            "platform_label": PLATFORM_LABEL[resolve_platform(lead.attribution)],
            "people": team_members(db, tenant.id, only_active=True)
            if user.role == "admin" or (features.has(tenant, "passar_so_na_ficha") and _can_transfer(user, tenant)) else [],
            "start_numbers": _start_numbers(db, tenant, user, lead),
            "wa_link": _wa_link(lead),
            "deal_info": None if lead.is_group else deals.summary(db, lead),
            "start_error": request.query_params.get("erro_envio", ""),
            "comments": [] if lead.is_group else comments.thread(db, lead),
            "owner_history": ownership.history(lead),
            "lead_messages": handover.visible_messages(lead, user),
            "profile_cfg": lead_profile.config(tenant),
            "profile": lead_profile.load(lead),
            "lead_origin": lead_profile.origin(lead, lead_profile.config(tenant)),
            "contract_total": lead_profile.contract_total(lead_profile.load(lead)),
            "ficha_cl": {"p": ficha_clinica.load(lead), "opts": ficha_clinica.options(tenant), "frentes": ficha_clinica.fronts(tenant),
                         "mentoria": ficha_clinica.mentoria(tenant), "hide_notes": _since_scope(user)}
            if features.has(tenant, "ficha_clinica") and not lead.is_group else None,
        },
    )


@router.post("/leads/novo")
def create_manual_lead(
    nome: str = Form(""),
    empresa: str = Form(""),
    telefone: str = Form(""),
    email: str = Form(""),
    origem: str = Form(""),
    indicado_por: str = Form(""),
    origem_detalhe: str = Form(""),
    vendedor: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✍️ Cadastra um lead na mão (ainda não está no WhatsApp: indicação, prospecção ativa, evento).
    Entra em "Lead sem conversa", com o vendedor de quem cadastrou (admin escolhe). Telefone que já é
    de um lead: abre esse lead em vez de duplicar."""
    from urllib.parse import quote as _q

    from app.services.attribution import normalize_br_phone
    from app.services.lead_match import find_lead_by_phone

    if user.read_only:
        raise HTTPException(status_code=403)
    nome, email = nome.strip()[:160], email.strip().lower()[:255]
    if not nome:
        return RedirectResponse(url="/?novo=1&novo_erro=" + _q("Escreva o nome da pessoa."), status_code=303)
    phone = normalize_br_phone(telefone)
    if phone and len(phone) < 12:
        return RedirectResponse(url="/?novo=1&novo_erro=" + _q("Confira o WhatsApp: precisa do DDD (ex: 14 99999-9999)."), status_code=303)
    existing = find_lead_by_phone(db, tenant.id, phone) if phone else None
    if existing is None and email:
        existing = (db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.email == email, Lead.deleted_at.is_(None))
                    .order_by(Lead.created_at).first())
    if existing is not None and existing.deleted_at is None:
        return RedirectResponse(url=f"/leads/{existing.id}?ja_existe=1", status_code=303)

    seller = user
    if user.role == "admin" and vendedor:
        seller = next((p for p in team_members(db, tenant.id, only_active=True) if p.id == vendedor), user)
    stage = funnel.entry_stage(db, tenant.id, with_chat=False)
    lead = Lead(tenant_id=tenant.id, name=nome, phone=phone, email=email, source="manual",
                stage_id=stage.id if stage else None, assigned_user_id=seller.id)
    cfg = lead_profile.config(tenant)
    if cfg is not None:
        profile = {}
        if empresa.strip():
            profile["empresa"] = empresa.strip()[:300]
        origins = next((s["campos"][0][3] for s in cfg.get("secoes") or [] if s["id"] == "origem"), [])
        if origem in origins:
            profile["origem"] = origem
            if indicado_por.strip() and origem == "Indicação de cliente":
                profile["indicado_por"] = indicado_por.strip()[:300]
            if origem_detalhe.strip():
                profile["origem_detalhe"] = origem_detalhe.strip()[:1000]
        lead.profile = json.dumps(profile, ensure_ascii=False)
    if stage is not None:
        lead.stage_entered_at, lead.reached_order = datetime.datetime.utcnow(), stage.order
    db.add(lead)
    db.commit()
    return RedirectResponse(url=f"/leads/{lead.id}?novo=1#ficha", status_code=303)


@router.post("/leads/{lead_id}/ficha")
async def save_lead_profile(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📋 Salva a ficha do lead (ramo com "lead_profile": empresa, faturamento, nichos, serviços...)."""
    lead = _visible_lead(db, tenant, user, lead_id)
    cfg = lead_profile.config(tenant)
    if not lead or cfg is None or user.read_only:
        return RedirectResponse(url="/", status_code=302)
    form = await request.form()
    lead.profile = json.dumps(lead_profile.from_form(form, cfg), ensure_ascii=False)
    monthly = lead_profile.load(lead).get("mensalidade")
    if monthly and lead_profile.sells_monthly(tenant) and lead.stage and lead.stage.is_won:
        lead.deal_value = monthly  # 💰 mudou a mensalidade na ficha de uma venda: o Dashboard acompanha
    db.add(lead)
    db.commit()
    return RedirectResponse(url=f"/leads/{lead_id}?salvo=1#ficha", status_code=302)


def _start_numbers(db: Session, tenant: Tenant, user: User, lead: Lead) -> list:
    """WhatsApps conectados que podem mandar a 1ª mensagem: o do vendedor do lead primeiro.
    Vendedor só usa o(s) dele; admin escolhe qualquer um."""
    numbers = [
        n for n in db.query(WhatsAppNumber).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True))
        .order_by(WhatsAppNumber.label)
        if n.provider != "instagram" and (not n.qr_based or n.connection_state == "open")
    ]
    if user.role != "admin":
        numbers = [n for n in numbers if n.owner_user_id == user.id]
    numbers.sort(key=lambda n: n.owner_user_id != lead.assigned_user_id)
    return numbers


def _wa_link(lead: Lead) -> str:
    digits = "".join(ch for ch in (lead.phone or "") if ch.isdigit())
    if not digits or lead.is_group:
        return ""
    first = (lead.name or "").split(" ")[0]
    return f"https://wa.me/{digits}?" + urlencode({"text": f"Olá{', ' + first if first else ''}! Tudo bem?"})


@router.post("/leads/{lead_id}/iniciar")
def start_conversation(
    lead_id: str,
    whatsapp_number_id: str = Form(...),
    body: str = Form(...),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Manda a 1ª mensagem pro lead (ex: preencheu o formulário/clicou no link mas nunca chamou
    no WhatsApp). A conversa passa a existir e aparece no Inbox."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    number = next((n for n in _start_numbers(db, tenant, user, lead) if n.id == whatsapp_number_id), None)
    if number is None or not body.strip():
        raise HTTPException(status_code=400, detail="Escolha um WhatsApp conectado e escreva a mensagem")
    ok, wa_id, secret = messaging.send_text(number, lead.phone, body.strip())
    if not ok:
        return RedirectResponse(
            url=f"/leads/{lead_id}?erro_envio=" + quote("O WhatsApp " + number.label + " não conseguiu enviar. Confira se o número do lead está certo e se o WhatsApp está conectado."),
            status_code=302,
        )
    # quem atende passa a ser o dono do WhatsApp que mandou (número compartilhado/sem dono: quem clicou)
    owner = number.owner if number.owner_user_id and number.owner and number.owner.is_active else None
    previous = lead.assigned_user_id
    lead.assigned_user_id = owner.id if owner else user.id
    ownership.changed(db, lead, previous, f"{user.name} mandou a 1ª mensagem pelo WhatsApp {number.label}")
    # consulta de novo: o aviso do WhatsApp sobre essa mesma mensagem pode já ter criado a conversa
    conversation = (
        db.query(Conversation).filter(Conversation.lead_id == lead.id, Conversation.whatsapp_number_id == number.id).first()
    )
    if conversation is None:
        conversation = Conversation(tenant_id=tenant.id, lead_id=lead.id, whatsapp_number_id=number.id, assigned_user_id=lead.assigned_user_id)
        db.add(conversation)
        db.flush()
    conversation.assigned_user_id = lead.assigned_user_id
    response_times.mark_outbound(lead)
    _record_outbound(db, conversation, user, wa_id, body.strip(), secret=secret)
    return RedirectResponse(url=f"/inbox/{lead_id}", status_code=302)


@router.post("/leads/{lead_id}/update")
def update_lead(
    lead_id: str,
    name: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    stage_id: str = Form(...),
    deal_value: str = Form(""),
    valor_contrato: Optional[str] = Form(None),  # 💰 ramo que vende por mensalidade: total do contrato
    loss_reason: str = Form(""),
    loss_detail: str = Form(""),
    pay_mode: Optional[str] = Form(None),  # venda parcelada (features "pagamento_parcelado")
    down_payment: str = Form(""),
    installments: str = Form(""),
    installment_value: str = Form(""),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    lead = _visible_lead(db, tenant, user, lead_id)
    stage = db.query(PipelineStage).filter(PipelineStage.id == stage_id, PipelineStage.tenant_id == tenant.id).first()
    if not lead:
        return RedirectResponse(url="/", status_code=302)

    stage_changed = stage and lead.stage_id != stage.id
    if stage_changed and funnel.is_automatic(stage):
        return RedirectResponse(url=f"/leads/{lead_id}?erro=" + quote(funnel.AUTOMATIC_MSG), status_code=302)
    loss_error = funnel.check_loss(db, lead, stage, loss_reason) if stage and stage.is_lost and (stage_changed or loss_reason != lead.loss_reason) else None
    if loss_error:
        return RedirectResponse(url=f"/leads/{lead_id}?erro=" + quote(loss_error), status_code=302)
    lead.name = name
    lead.phone = phone
    lead.email = email
    if stage and stage.is_lost:
        lead.loss_reason, lead.loss_detail = loss_reason, loss_detail.strip()
    try:
        lead.deal_value = _parse_brl(deal_value) or None  # aceita 850,00 / 1.250,50 / 850.0
    except ValueError:
        pass  # valor ilegível: mantém o que estava (antes apagava)
    if lead_profile.sells_monthly(tenant):  # 💰 valor da venda = mensalidade; o total do contrato vai pra ficha
        try:
            contract = _parse_brl(valor_contrato) if valor_contrato is not None else None
        except ValueError:
            contract = None
        if lead.deal_value or contract is not None:
            lead_profile.save_sale(lead, lead.deal_value, contract)
    if stage:
        funnel.set_stage(lead, stage)
    if pay_mode is not None and features.has(tenant, "pagamento_parcelado"):
        car_deal.save_form(lead, pay_mode, down_payment, installments, installment_value, _parse_brl)
    db.add(lead)
    db.commit()

    if stage_changed and stage.conversion_event_name:
        dispatch_stage_conversion(db, lead, stage.conversion_event_name)

    back = f"/inbox/{lead_id}" if voltar == "inbox" else f"/leads/{lead_id}"
    return RedirectResponse(url=f"{back}?salvo=1", status_code=302)


@router.post("/leads/{lead_id}/stage")
def change_stage(
    lead_id: str,
    request: Request,
    stage_id: str = Form(...),
    ajax: str = Form(""),
    loss_reason: str = Form(""),
    loss_detail: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    lead = _visible_lead(db, tenant, user, lead_id)
    stage = db.query(PipelineStage).filter(PipelineStage.id == stage_id, PipelineStage.tenant_id == tenant.id).first()
    if lead and stage and lead.stage_id != stage.id and funnel.is_automatic(stage):
        if ajax:
            return JSONResponse({"ok": False, "error": funnel.AUTOMATIC_MSG}, status_code=400)
        return RedirectResponse(url="/?erro=" + quote(funnel.AUTOMATIC_MSG), status_code=302)
    loss_error = funnel.check_loss(db, lead, stage, loss_reason) if lead and stage and lead.stage_id != stage.id else None
    if loss_error:
        if ajax:
            return JSONResponse({"ok": False, "error": loss_error}, status_code=400)
        return RedirectResponse(url="/?erro=" + quote(loss_error), status_code=302)
    if lead and stage:
        funnel.set_stage(lead, stage)
        if stage.is_lost:
            lead.loss_reason, lead.loss_detail = loss_reason, loss_detail.strip()
        db.add(lead)
        db.commit()
        if stage.conversion_event_name:
            dispatch_stage_conversion(db, lead, stage.conversion_event_name)
    if ajax:
        return JSONResponse({"ok": True})
    return RedirectResponse(url="/", status_code=302)


CAMP_PAGE = 20  # leads por vez na tela da campanha ("Ver mais" traz os próximos)


@router.get("/dashboard/campanha", response_class=HTMLResponse)
def campaign_leads(
    request: Request,
    c: str = "",
    s: str = "",
    a: str = "",
    date_range: str = "30d",
    date_from: str = "",
    date_to: str = "",
    seller: str = "",
    q: str = "",
    etapa: str = "",
    offset: int = 0,
    parcial: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Os leads de uma campanha (ou conjunto/anúncio) do Dashboard, com a etapa de cada um;
    clicando, a conversa do Inbox abre do lado (dá pra responder, mudar etapa, comentar...).
    A lista vem de CAMP_PAGE em CAMP_PAGE ("Ver mais" pede o próximo pedaço com parcial=1)."""
    stages = db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id).order_by(PipelineStage.order).all()
    range_from, range_to = _period_bounds(date_range, date_from, date_to)
    query = db.query(Lead).filter(
        Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS), Lead.is_group.is_(False),
        companies.not_joined(tenant),  # 🏢 contato juntado ao card da empresa não conta de novo
    )
    if range_from:
        query = query.filter(Lead.created_at >= range_from)
    if range_to:
        query = query.filter(Lead.created_at <= range_to)
    if user.role != "admin":
        seller = user.id  # vendedor vê só os leads dele de cada campanha
    if seller:
        query = query.filter(Lead.assigned_user_id == seller)
    leads = query.options(*LEAD_CARD_LOAD).all()
    tree = traffic.build(
        db, tenant.id, leads,
        to_local(range_from).date() if range_from else None, to_local(range_to).date() if range_to else None,
        funnel.is_qualified(stages, tenant), {st.id for st in stages if st.is_won}, funnel.is_opportunity(stages),
    )
    trail = traffic.find(tree, c, s, a)
    if trail is None:
        raise HTTPException(status_code=404, detail="Campanha não encontrada nesse período")
    node = trail[-1]
    wanted = set(node["lead_ids"])
    chosen = sorted((lead for lead in leads if lead.id in wanted), key=lambda lead: lead.created_at, reverse=True)
    q = q.strip()[:100]
    if q:  # 🔎 nome, telefone ou qualquer texto da conversa
        digits = "".join(ch for ch in q if ch.isdigit())
        by_text = set()
        if len(q) >= 3 and chosen:
            by_text = {lid for (lid,) in db.query(Conversation.lead_id).join(Message, Message.conversation_id == Conversation.id)
                       .filter(Conversation.lead_id.in_([l.id for l in chosen]),
                               or_(Message.body.ilike(f"%{q}%"), Message.transcript.ilike(f"%{q}%"))).distinct()}
        needle = q.lower()
        chosen = [l for l in chosen if needle in (l.name or "").lower() or (len(digits) >= 4 and digits in (l.phone or "")) or l.id in by_text]
    stage_by_id = {st.id: st for st in stages}
    stage_counts = {st.id: sum(1 for lead in chosen if lead.stage_id == st.id) for st in stages}
    total = len(chosen)
    if etapa in stage_by_id:
        chosen = [lead for lead in chosen if lead.stage_id == etapa]
    else:
        etapa = ""
    offset = max(0, offset)
    page = chosen[offset:offset + CAMP_PAGE]
    # negócio antigo (recompra): a conversa fica no negócio mais recente da pessoa, então abre ele
    open_id = {}
    for lead in page:
        if not lead.conversations:
            newest = next((d for d in reversed(deals.history(db, lead)) if d.conversations), None)
            open_id[lead.id] = newest.id if newest else lead.id
    item_ctx = {"leads": page, "stage_by_id": stage_by_id, "open_id": open_id,
                "next_offset": offset + CAMP_PAGE if offset + CAMP_PAGE < len(chosen) else None, "filtered_total": len(chosen)}
    if parcial:
        return templates.TemplateResponse(request, "_camp_items.html", {"tenant": tenant, "user": user, **item_ctx})
    return templates.TemplateResponse(
        request,
        "campanha_leads.html",
        {
            **item_ctx,
            "total": total,
            "etapa": etapa,
            "tenant": tenant,
            "user": user,
            "active_nav": "dashboard",
            "trail": trail,
            "node": node,
            "stages": stages,
            "stage_counts": stage_counts,
            "q": q,
            "camp_params": {"c": c, "s": s, "a": a, "date_range": date_range, "date_from": date_from, "date_to": date_to, "seller": seller},
            "back": "/dashboard?" + urlencode({"aba": "trafego", "date_range": date_range, "date_from": date_from, "date_to": date_to, "seller": seller}) + "#trafego",
        },
    )


@router.get("/prazos")
def deadlines_page():
    """Endereço antigo: os prazos agora ficam em ⚙ Configurações."""
    return RedirectResponse(url="/configuracoes?aba=prazos", status_code=302)


def _wa_label_names(db, tenant) -> list:
    """🏷️ Etiquetas pra marcar como "de venda": as dos WhatsApps conectados + as já escolhidas."""
    from app.services import wa_labels

    try:
        known = wa_labels.tenant_label_names(db, tenant.id)
    except Exception:  # Evolution fora do ar: mostra só as escolhidas
        known = []
    saved = [x.strip() for x in (tenant.wa_sale_labels or "").split(",") if x.strip()]
    names = {wa_labels.plain(n): n for n in saved}
    for name in known:
        names.setdefault(wa_labels.plain(name), name)
    return sorted(names.values(), key=wa_labels.plain)


@router.get("/configuracoes", response_class=HTMLResponse)
def settings_page(
    request: Request,
    aba: str = "prazos",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """⚙ Configurações (admin): ⏰ Prazos e automações (prazos das etapas, follow-up, horário comercial,
    mensagem automática, recursos) e 🔌 Integrações (eventos pro Meta, WhatsApps/WABA, contas de anúncio)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    aba = aba if aba in ("prazos", "mensagens", "recursos", "integracoes") else "prazos"
    ctx = {"tenant": tenant, "user": user, "active_nav": "config", "aba": aba, "is_admin": True}
    if aba != "integracoes":  # as 3 abas são um formulário só (salva tudo junto); a aba só escolhe o que aparece
        ctx.update({
            "feature_groups": features.grouped(tenant), "menu": features.menu(tenant),
            "has_dispatch": db.query(WhatsAppNumber.id).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True),
                                                               WhatsAppNumber.dispatch.is_(True)).first() is not None,
            "stages": funnel._stages(db, tenant.id),
            "ficha_opts": ficha_clinica.options(tenant) if features.has(tenant, "ficha_clinica") else None,
            "ficha_frentes": ficha_clinica.fronts(tenant),
            "triggers": db.query(StageTrigger).filter(StageTrigger.tenant_id == tenant.id).order_by(StageTrigger.created_at).all()
            if features.has(tenant, "mensagens_gatilho") else [],
            "hello_default": first_contact.default_text(tenant).replace("{empresa}", tenant.name),
            "hello_generic_default": first_contact.generic_text(SimpleNamespace(auto_hello_generic_text="", segment=tenant.segment))
            .replace("{empresa}", tenant.name),
            "hello_stage": first_contact.target_stage_name(tenant),
            "feature_list": features.FEATURES, "features_on": features.enabled(tenant),
            "autofu_default1": autofollow.default_text1(tenant), "autofu_only_first": features.has(tenant, autofollow.ONLY_FIRST), "autofu_default2": autofollow.DEFAULT_TEXT2,
            "after_hours_default": after_hours.default_text(tenant), "after_hours_label": after_hours.hours_label(tenant),
            "after_hours_detail_default": after_hours.detail_default(tenant),
            "wa_label_names": _wa_label_names(db, tenant) if aba == "prazos" else
            [x.strip() for x in (tenant.wa_sale_labels or "").split(",") if x.strip()],
        })
    else:
        ctx.update({
            "meta_accounts": tenant.meta_ad_accounts,
            "capi_events": db.query(ConversionEvent).filter(ConversionEvent.tenant_id == tenant.id, ConversionEvent.platform == "meta")
            .order_by(ConversionEvent.created_at.desc()).limit(12).all(),
            "capi_msg": request.query_params.get("capi", ""),
            "wa_numbers": db.query(WhatsAppNumber).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True),
                                                         WhatsAppNumber.provider != "instagram")
            .order_by(WhatsAppNumber.label).all(),
        })
    return templates.TemplateResponse(request, "configuracoes.html", ctx)


@router.post("/leads/{lead_id}/ficha-clinica")
async def save_clinic_profile(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📋 Salva a ficha da clínica (recurso "ficha_clinica")."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or user.read_only or lead.is_group or not features.has(tenant, "ficha_clinica"):
        return RedirectResponse(url="/", status_code=302)
    ficha_clinica.save_from_form(lead, tenant, await request.form(), keep_notes=_since_scope(user))
    db.add(lead)
    db.commit()
    return RedirectResponse(url=f"/leads/{lead_id}?salvo=1#ficha", status_code=302)


@router.post("/configuracoes/ficha")
async def save_clinic_options(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📋 Admin: listas de procedimentos e objeções da ficha da clínica."""
    if user.role != "admin" or user.read_only or not features.has(tenant, "ficha_clinica"):
        raise HTTPException(status_code=403)
    ficha_clinica.save_options(tenant, await request.form())
    db.add(tenant)
    db.commit()
    return RedirectResponse(url="/configuracoes?aba=prazos&ficha=1#ficha-opcoes", status_code=302)


@router.post("/configuracoes/gatilhos")
async def save_triggers(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """💬 Mensagens-gatilho (recurso "mensagens_gatilho"): cadastra, edita, desliga e apaga."""
    if user.role != "admin" or user.read_only or not features.has(tenant, "mensagens_gatilho"):
        raise HTTPException(status_code=403)
    form = await request.form()
    stage_ids = {st.id for st in funnel._stages(db, tenant.id)}
    for trig in db.query(StageTrigger).filter(StageTrigger.tenant_id == tenant.id).all():
        if form.get(f"apagar_{trig.id}"):
            db.delete(trig)
            continue
        trig.name = str(form.get(f"nome_{trig.id}", trig.name)).strip()[:80] or trig.name
        trig.text = str(form.get(f"texto_{trig.id}", trig.text)).strip()[:4000]
        stage_id = str(form.get(f"etapa_{trig.id}", ""))
        trig.stage_id = stage_id if stage_id in stage_ids else trig.stage_id
        trig.is_active = bool(form.get(f"ativo_{trig.id}"))
    for i in range(1, 4):
        name, text, stage_id = (str(form.get(f"novo_{k}_{i}", "")).strip() for k in ("nome", "texto", "etapa"))
        if name and text and stage_id in stage_ids:
            db.add(StageTrigger(tenant_id=tenant.id, name=name[:80], text=text[:4000], stage_id=stage_id))
    db.commit()
    return RedirectResponse(url="/configuracoes?aba=mensagens&gatilhos=1#gatilhos", status_code=302)


@router.post("/configuracoes/etapas")
async def save_stages(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🧭 Editor de etapas do funil deste cliente (renomear, ordem, criar, tirar movendo os leads)."""
    if user.role != "admin" or user.read_only:
        raise HTTPException(status_code=403)
    form = await request.form()

    def num(value, default):
        try:
            return float(str(value).replace(",", "."))
        except ValueError:
            return default

    existing = [(st, str(form.get(f"nome_{st.id}", st.name)), num(form.get(f"ordem_{st.id}"), st.order),
                 str(form.get(f"tirar_{st.id}", "")))
                for st in funnel._stages(db, tenant.id)]
    added = [(str(form.get(f"novo_nome_{i}", "")).strip(), num(form.get(f"novo_ordem_{i}"), 99))
             for i in range(1, 7) if str(form.get(f"novo_nome_{i}", "")).strip()]
    error = await run_in_threadpool(funnel.edit_stages, db, tenant, existing, added)
    msg = ("⚠️ " + error) if error else "✅ Etapas salvas."
    return RedirectResponse(url="/configuracoes?aba=prazos&etapas=" + msg.replace(" ", "+") + "#etapas", status_code=302)


@router.post("/prazos")
async def save_deadlines(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if user.role != "admin":
        raise HTTPException(status_code=403)
    form = await request.form()

    def hours(name: str, default: int = 0) -> int:
        try:
            return max(0, min(24 * 90, int(float(str(form.get(name, default)).replace(",", ".")))))
        except ValueError:
            return default

    def apply():
        for st in funnel._stages(db, tenant.id):
            if f"sla_{st.id}" in form:
                st.sla_hours = hours(f"sla_{st.id}")
        tenant.followup_hours = hours("followup_hours", 24) or 24
        if "next_step_form" in form:  # bloco só aparece no CRM que usa (features.menu)
            tenant.require_next_step = form.get("require_next_step") == "1"
        if "business_hours" in form:
            tenant.business_hours = str(form.get("business_hours", "")).strip()[:200] or response_times.DEFAULT_HOURS
        if "dispatch_daily_limit" in form:
            tenant.dispatch_daily_limit = max(1, min(200, hours("dispatch_daily_limit", 30) or 30))
        if "auto_hello_text" in form:  # 🤖 bloco só aparece no CRM que usa (features.menu)
            tenant.auto_hello_enabled = form.get("auto_hello_enabled") == "1"
            tenant.auto_hello_minutes = max(1, min(60, hours("auto_hello_minutes", 3) or 3))
            text = str(form.get("auto_hello_text", "")).replace("\r\n", "\n").strip()
            default = first_contact.default_text(tenant).replace("{empresa}", tenant.name)
            tenant.auto_hello_text = "" if text == default else text[:1500]  # igual ao padrão: segue o padrão
            generic = str(form.get("auto_hello_generic_text", "")).replace("\r\n", "\n").strip()
            generic_default = first_contact.generic_text(SimpleNamespace(auto_hello_generic_text="", segment=tenant.segment)).replace(
                "{empresa}", tenant.name)
            tenant.auto_hello_generic_text = "" if generic == generic_default else generic[:1500]
        for field, default in (("autofu_text1", autofollow.default_text1(tenant)), ("autofu_text2", autofollow.DEFAULT_TEXT2)):
            if field in form:
                value = str(form.get(field, "")).replace("\r\n", "\n").strip()
                setattr(tenant, field, "" if value == default else value[:1500])
        if "after_hours_text" in form:  # 🌙 igual ao padrão do ramo: segue o padrão
            value = str(form.get("after_hours_text", "")).replace("\r\n", "\n").strip()
            tenant.after_hours_text = "" if value == after_hours.default_text(tenant) else value[:1500]
        if "after_hours_detail_text" in form:
            value = str(form.get("after_hours_detail_text", "")).replace("\r\n", "\n").strip()
            tenant.after_hours_detail_text = "" if value == after_hours.detail_default(tenant) else value[:1500]
        if "agenda_confirm_text" in form:  # 📅 textos dos agendamentos (vazio/igual ao padrão = padrão do ramo)
            from app.services import agenda

            defaults = agenda.texts(tenant)
            for field, key in (("agenda_confirm_text", "confirm_default"), ("agenda_reminder_text", "reminder_default")):
                value = str(form.get(field, "")).replace("\r\n", "\n").strip()
                setattr(tenant, field, "" if value == defaults[key] else value[:1500])
            try:
                tenant.agenda_reminder_hours = max(0, min(12, int(str(form.get("agenda_reminder_hours") or "0"))))
            except ValueError:
                pass
        if "campaign_tags" in form:  # 🤝 selos de campanha ("PARC = 🤝 PARCEIROS")
            lines = [ln.strip() for ln in str(form.get("campaign_tags", "")).replace("\r\n", "\n").split("\n") if ln.strip()]
            tenant.campaign_tags = "\n".join(lines)[:1000]
        if "wa_labels_form" in form:  # 🏷️ etiquetas do WhatsApp que contam como venda
            picked = [str(x).strip() for x in form.getlist("wa_sale_label") if str(x).strip()]
            extra = [x.strip() for x in str(form.get("wa_sale_labels_extra", "")).split(",") if x.strip()]
            seen, names = set(), []
            for name in picked + extra:
                if name.lower() not in seen:
                    seen.add(name.lower())
                    names.append(name.replace(",", " "))
            tenant.wa_sale_labels = ", ".join(names)[:1000]
        if form.get("features_form") == "1":
            was_on = autofollow.is_on(tenant)
            # o que aparece hoje continua aparecendo (desligar não some com a opção da tela)
            tenant.features_menu = features.store_menu(features.menu(tenant))
            tenant.features = features.store_from_screen(tenant, form.getlist("feature"))
            funnel.apply_features(db, tenant)  # 📅 Agendamento / ❄️ Lead frio
            if autofollow.is_on(tenant) != was_on:
                tenant.autofu_since = None  # ligou agora: vale só daqui pra frente (autofollow.run marca a hora)
        db.commit()

    await run_in_threadpool(apply)
    aba = form.get("aba") if form.get("aba") in ("prazos", "mensagens", "recursos") else "prazos"
    return RedirectResponse(url=f"/configuracoes?aba={aba}&salvo=1", status_code=302)


@router.post("/leads/{lead_id}/proximo-contato")
def set_next_step(
    lead_id: str,
    quando: str = Form(""),
    nota: str = Form(""),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📅 Próximo contato agendado (data/hora local)."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    try:
        lead.next_action_at = local_to_utc(datetime.datetime.fromisoformat(quando)) if quando else None
    except ValueError:
        return RedirectResponse(url=f"/leads/{lead_id}?erro=" + quote("Data inválida."), status_code=302)
    lead.next_action_note = nota.strip()[:255]
    db.commit()
    return RedirectResponse(url=voltar if voltar.startswith("/") else f"/inbox/{lead_id}", status_code=302)


@router.post("/dashboard/meta-contas")
def set_meta_accounts(
    contas: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Contas de anúncio do Meta deste cliente (normalmente detectadas sozinhas)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    ids = [p for p in re.split(r"[\s,;]+", contas.replace("act_", "")) if p.isdigit()]
    tenant.meta_ad_accounts = ",".join(dict.fromkeys(ids))
    db.commit()
    threading.Thread(target=meta_spend.sync_all, kwargs={"days": meta_spend.FIRST_SYNC_DAYS}, daemon=True).start()
    return RedirectResponse(url="/configuracoes?aba=integracoes&salvo=1", status_code=302)


@router.post("/dashboard/meta-eventos")
def save_meta_events(
    pixel: str = Form(""),
    token: str = Form(""),
    teste: str = Form(""),
    waba: str = Form(""),
    ligado: str = Form(""),
    acao: str = Form("salvar"),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📤 Configura o envio de Oportunidade/Venda pro Meta DESTE cliente. Salvar sempre confere o
    pixel de novo; se não for das contas de anúncio do cliente, o envio fica desligado."""
    from app.services.conversions import meta_capi

    if user.role != "admin":
        raise HTTPException(status_code=403)
    back = "/configuracoes?aba=integracoes"
    if acao == "testar":
        result = meta_capi.send_test(tenant)
        msg = "✅ Evento de teste enviado: confira em Gerenciador de Eventos > Eventos de teste." if result["ok"] else \
            "Teste falhou: " + json.dumps(result["body"], ensure_ascii=False)[:300]
        return RedirectResponse(url=back + ("&salvo=1" if result["ok"] else "") + "&capi=" + quote(msg) + "#eventos-meta", status_code=302)
    new_pixel = re.sub(r"\D", "", pixel)
    if new_pixel != tenant.meta_pixel_id:
        tenant.meta_capi_checked_at = None
    tenant.meta_pixel_id = new_pixel
    if token.strip():
        tenant.meta_capi_token = token.strip()
        tenant.meta_capi_checked_at = None
    tenant.meta_capi_test_code = teste.strip()[:40]
    if new_pixel and tenant.meta_capi_checked_at:  # mesmo pixel e token, já conferidos (ex: só apagou o código de teste)
        ok, msg = True, ("Salvo. Pixel e token continuam conferidos"
                         + (" — modo teste: os eventos só aparecem em Eventos de teste." if tenant.meta_capi_test_code
                            else " — valendo de verdade."))
    elif new_pixel:
        ok, msg = meta_capi.verify_pixel(tenant)
    else:
        ok, msg = False, "Sem pixel: só os números com conta do WhatsApp conferida (tabela abaixo) vão enviar."
    tenant.meta_capi_checked_at = datetime.datetime.utcnow() if ok else None
    has_waba = db.query(WhatsAppNumber.id).filter(
        WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.meta_waba_checked_at.isnot(None)).first() is not None
    tenant.meta_capi_enabled = bool(ligado) and (ok or has_waba)
    ok = ok or (has_waba and not new_pixel)
    db.commit()
    return RedirectResponse(url=back + ("&salvo=1" if ok else "") + "&capi=" + quote(("✅ " if ok else "⚠️ ") + msg) + "#eventos-meta", status_code=302)


@router.post("/dashboard/whatsapp-waba")
async def save_whatsapp_waba(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Conta do WhatsApp (WABA) de cada número: conferida no Meta (o WABA tem que ter esse telefone)."""
    from app.services.conversions import meta_capi

    if user.role != "admin":
        raise HTTPException(status_code=403)
    form = await request.form()

    def apply() -> list:
        msgs = []
        new_token = str(form.get("wa_token", "")).strip()
        if new_token:  # token novo: confere de novo todos os números
            tenant.meta_wa_token = new_token
            for number in db.query(WhatsAppNumber).filter(WhatsAppNumber.tenant_id == tenant.id):
                number.meta_waba_checked_at = None
        numbers = db.query(WhatsAppNumber).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True),
                                                  WhatsAppNumber.provider != "instagram").all()
        found_for: dict = {}
        if form.get("acao") == "descobrir":  # 🔎 o próprio token diz quais WABAs enxerga e os números de cada um
            ok, msg, found = meta_capi.discover_wabas(tenant)
            msgs.append(("🔎 " if ok else "⚠️ ") + msg)
            for number in numbers:
                mine = re.sub(r"\D", "", number.phone_number or "")
                waba = next((w for w, phones in found.items() if mine and any(p and p[-8:] == mine[-8:] for p in phones)), None)
                if waba:
                    found_for[number.id] = waba
            loose = {w: p for w, p in found.items() if w not in found_for.values()}
            if loose:  # conta que o token enxerga mas cujo número não está no CRM (ou está com outro número)
                msgs.append("Contas sem número igual no CRM: " + ", ".join(
                    f"{w} ({', '.join(p) or 'sem número'})" for w, p in loose.items()))
        for number in numbers:
            raw = found_for.get(number.id) or re.sub(r"\D", "", str(form.get(f"waba_{number.id}", "")))
            if raw == (number.meta_waba_id or "") and number.meta_waba_checked_at:
                continue  # não mudou e já está conferido
            number.meta_waba_id = raw
            number.meta_dataset_id, number.meta_waba_checked_at, number.meta_waba_error = "", None, ""
            if not raw:
                continue
            ok, msg, dataset = meta_capi.verify_waba(tenant, number)
            number.meta_waba_error = "" if ok else msg[:500]
            if ok:
                number.meta_dataset_id, number.meta_waba_checked_at = dataset, datetime.datetime.utcnow()
            msgs.append(("✅ " if ok else "⚠️ ") + f"{number.label}: {msg}")
        db.commit()
        return msgs

    msgs = await run_in_threadpool(apply)
    text_msg = " · ".join(msgs) or "Nada mudou."
    return RedirectResponse(url="/configuracoes?aba=integracoes&capi=" + quote(text_msg[:1500]) + "#waba", status_code=302)


@router.post("/dashboard/metas")
async def save_kpi_goals(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🎯 Metas dos KPIs do tráfego (campo meta_<chave>; vazio = sem meta). Guarda quem e quando."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    form = await request.form()

    def apply():
        current = {g.metric: g for g in db.query(KpiGoal).filter(KpiGoal.tenant_id == tenant.id)}
        for key, *_ in traffic.GOAL_METRICS:
            raw = str(form.get(f"meta_{key}", "")).replace("%", "").replace("x", "").replace("X", "").strip()
            try:
                value = _parse_brl(raw) if raw else 0.0
            except ValueError:
                continue
            goal = current.get(key)
            if not value:
                if goal is not None:
                    db.delete(goal)
                continue
            if goal is None:
                goal = KpiGoal(tenant_id=tenant.id, metric=key)
                db.add(goal)
            elif abs(goal.target - value) < 1e-9:
                continue  # não mudou: mantém quem/quando definiu
            goal.target, goal.updated_by_user_id, goal.updated_at = value, user.id, datetime.datetime.utcnow()
        db.commit()

    await run_in_threadpool(apply)
    return RedirectResponse(url="/dashboard?aba=trafego&salvo=1#metas", status_code=302)


def _frente_campanhas(tenant: Tenant, tree: dict) -> list:
    """🎯 Cada campanha do período com a frente: confirmada (admin), detectada (pelo nome) ou pendente (pergunta)."""
    confirmed = ficha_clinica.campaign_map(tenant)
    rows = []
    for camp in tree.get("campaigns", []):
        name = camp["name"]
        if name.startswith("("):
            continue
        norm = ficha_clinica._norm(name)
        guessed = ficha_clinica.guess(name, tenant)
        state = "confirmada" if norm in confirmed else ("detectada" if guessed else "pendente")
        rows.append({"name": name, "front": confirmed.get(norm) or guessed, "state": state, "leads": camp["leads"]})
    return sorted(rows, key=lambda r: (r["state"] != "pendente", -r["leads"]))


@router.post("/dashboard/relatorio-manual")
async def save_manual_report(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📋 Admin: lança (ou apaga) um período do relatório do funil à mão (dias de antes do CRM)."""
    from app.services import access

    if user.role != "admin" or user.read_only or access.profile_of(user) not in ("", "agencia") or not relatorio_funil.enabled(tenant):
        raise HTTPException(status_code=403)
    form = await request.form()
    t = db.get(Tenant, tenant.id)
    if form.get("apagar"):
        relatorio_funil.delete_manual(t, str(form.get("apagar")))
    else:
        error = relatorio_funil.save_manual(t, form)
        if error:
            return RedirectResponse(url="/dashboard?relatorio_erro=" + error.replace(" ", "+"), status_code=302)
    db.commit()
    return RedirectResponse(url="/dashboard#relatorio-funil", status_code=302)


@router.post("/dashboard/frente-campanha")
async def save_campaign_fronts(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🎯 Confirma a frente de cada campanha. Vale pros próximos leads e preenche os que ainda estão sem frente."""
    from app.services import access

    if user.role != "admin" or user.read_only or access.profile_of(user) not in ("", "agencia") or not features.has(tenant, "frentes"):
        raise HTTPException(status_code=403)
    form = await request.form()
    names, fronts = form.getlist("nome"), form.getlist("frente")

    def apply():
        t = db.get(Tenant, tenant.id)
        for name, front in zip(names[:300], fronts[:300]):
            name = str(name)[:160]
            if not name or str(front) not in ficha_clinica.fronts(t):
                continue
            ficha_clinica.set_campaign_front(t, name, str(front))
            norm = ficha_clinica._norm(name)
            from app.models import UtmAttribution

            for lead in db.query(Lead).join(UtmAttribution, UtmAttribution.lead_id == Lead.id).filter(
                    Lead.tenant_id == t.id, Lead.front == "", func.lower(UtmAttribution.utm_campaign) == norm):
                lead.front = str(front)
        db.commit()

    await run_in_threadpool(apply)
    return RedirectResponse(url="/dashboard?aba=trafego&salvo=1#frente-campanha", status_code=302)


@router.post("/dashboard/quebra-meta")
async def save_quebra_limit(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🚨 Limite (%) do alerta de diferença Meta x WhatsApp. Só o admin da agência."""
    from app.services import access, quebra_meta

    if user.role != "admin" or access.profile_of(user) not in ("", "agencia") or not quebra_meta.enabled(tenant):
        raise HTTPException(status_code=403)
    raw = str((await request.form()).get("limite", "")).replace("%", "").strip()
    try:
        value = _parse_brl(raw)
    except ValueError:
        value = 0.0
    value = min(max(value, 5.0), 90.0) if value else 0.0

    def apply():
        goal = db.query(KpiGoal).filter(KpiGoal.tenant_id == tenant.id, KpiGoal.metric == quebra_meta.METRIC).first()
        if goal is None:
            goal = KpiGoal(tenant_id=tenant.id, metric=quebra_meta.METRIC)
            db.add(goal)
        goal.target, goal.updated_by_user_id, goal.updated_at = value, user.id, datetime.datetime.utcnow()
        db.commit()

    await run_in_threadpool(apply)
    return RedirectResponse(url="/dashboard?aba=trafego&salvo=1#alerta-quebra", status_code=302)


SEARCH_LIMIT = 100


def _text_search(db: Session, tenant: Tenant, user: User, q: str, vendedor: str = "", per_lead: bool = False) -> list:
    """Mensagens com esse texto (as mais recentes primeiro), [(Message, Lead)]. Vendedor só nas
    conversas dele. per_lead=True: uma por conversa (a mais recente que tem o texto)."""
    query = (
        db.query(Message, Lead)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(Lead, Lead.id == Conversation.lead_id)
        .filter(
            Conversation.tenant_id == tenant.id, Lead.deleted_at.is_(None),
            Message.direction != "note", or_(Message.body.ilike(f"%{q}%"), Message.transcript.ilike(f"%{q}%")),
            inbox_state.mirrored_sql(tenant),  # 🔒 conversa "não espelhar" não aparece na busca
        )
    )
    if user.role != "admin":
        peers = teams.peer_ids(db, user)  # 👥 e as dos colegas da equipe
        query = query.filter(or_(Lead.assigned_user_id == user.id, *([teams.shared_condition(peers)] if peers else [])))
    seller_condition = _seller_condition(vendedor, removed_user_ids(db, tenant.id))
    if seller_condition is not None:
        query = query.filter(seller_condition)
    rows = query.order_by(Message.created_at.desc()).limit(SEARCH_LIMIT * (4 if per_lead else 1)).all()
    if not per_lead:
        return rows
    seen, out = set(), []
    for msg, lead in rows:
        if lead.id not in seen:
            seen.add(lead.id)
            out.append((msg, lead))
    return out[:SEARCH_LIMIT]


@router.get("/busca", response_class=HTMLResponse)
def message_search(
    request: Request,
    q: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Procura um texto dentro das mensagens (as mais recentes primeiro). Vendedor só acha
    nas conversas dele. Usa o índice de trigramas do Postgres (db.setup_text_search)."""
    q = q.strip()[:100]
    hits = _text_search(db, tenant, user, q) if len(q) >= 3 else []
    return templates.TemplateResponse(request, "busca.html", {
        "tenant": tenant, "user": user, "active_nav": "inbox", "q": q, "hits": hits, "limit": SEARCH_LIMIT,
    })


@router.get("/inbox", response_class=HTMLResponse)
def inbox_view(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    return _render_inbox(request, db, tenant, user, None)


@router.get("/inbox/{lead_id}", response_class=HTMLResponse)
def inbox_thread(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    return _render_inbox(request, db, tenant, user, lead_id)


INBOX_LIST_LIMIT = 60  # com milhares de leads/mês a lista inteira pesaria; "Ver mais" traz mais 60 por clique
INBOX_LIST_MAX = 1000


def _list_limit(raw, step: int = INBOX_LIST_LIMIT) -> int:
    """Quantas conversas mostrar (cresce com o "Ver mais"; sempre múltiplo do passo, com teto)."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return step
    return max(step, min(INBOX_LIST_MAX, value - value % step))


INBOX_CONTACT_TYPES = [
    ("semgrupos", "Tudo (menos grupos)"),
    ("leads", "Só leads"),
    ("leadsclientes", "Leads e clientes"),
    ("cliente", "Só clientes"),
    ("outro", "Outros (não é venda)"),
    ("time", "Time (equipe)"),
    ("grupos", "👥 Grupos"),
    ("", "Tudo (com grupos)"),
]
# data da última mensagem da conversa
INBOX_DATES = [("", "📅 Qualquer data"), ("hoje", "📅 Hoje"), ("ontem", "📅 Ontem"), ("7d", "📅 Últimos 7 dias"), ("30d", "📅 Últimos 30 dias")]


def _inbox_date_bounds(quando: str):
    """(início, fim) em UTC da última mensagem; "Hoje"/"Ontem" pelo relógio de Brasília."""
    now = datetime.datetime.utcnow()
    midnight = local_to_utc(to_local(now).replace(hour=0, minute=0, second=0, microsecond=0))
    if quando == "hoje":
        return midnight, None
    if quando == "ontem":
        return midnight - datetime.timedelta(days=1), midnight
    if quando in ("7d", "30d"):
        return now - datetime.timedelta(days=int(quando[:-1])), None
    return None, None


INBOX_STATUSES = [  # "precisa de atenção": um de cada vez
    ("naolidas", "Não lidas"),
    ("naorespondidas", "Não respondidas"),
    ("followup", "Sem resposta do cliente"),
    ("vistas", "👀 Viu e não respondeu"),  # o vendedor abriu (CRM) ou leu no celular e não respondeu
]
LEGACY_STATUS_TIPOS = ("naolidas", "followup", "parados")  # antes ficavam junto com os tipos


# 💡 avisos que o CRM mostra no topo da conversa (sugestão de etapa / comprovante pra confirmar)
INBOX_AVISOS = [
    ("", "💡 Avisos: todos"),
    ("qualquer", "💡 Com algum aviso"),
    ("qualificado", "💡 Parece qualificado"),
    ("ganho", "💡 Parece que a venda fechou"),
    ("perdido", "💡 Parece perdido"),
    ("outro", "💡 Parece que não é venda"),
    ("comprovante", "💸 Comprovante pra confirmar"),
    ("sem_motivo", "⚠️ Perdido sem motivo"),
    ("comentario", "💬 Com recado em aberto"),
    ("venda", "💰 Venda a confirmar"),
    ("interesse", "🔥 Quis comprar depois do preço"),
]


def _proposals_condition(db: Session, tenant: Tenant, stages: list, is_open):
    """📄 Propostas (venda consultiva): leads na etapa Proposta enviada e os em aberto, antes dela, pra quem o
    time já mandou a proposta pela conversa (mensagem nossa com "proposta" e um link ou um arquivo)."""
    target = funnel.negotiation_stage(stages)
    in_stage = Lead.stage_id == getattr(target, "id", None)
    before = [st.id for st in stages if target is not None and st.order < target.order and not st.is_won and not st.is_lost]
    sent = (db.query(Conversation.lead_id).join(Message, Message.conversation_id == Conversation.id)
            .filter(Conversation.tenant_id == tenant.id, Message.direction == "out",
                    func.lower(Message.body).like("%proposta%"),
                    or_(func.lower(Message.body).like("%http%"), Message.media_type == "document")))
    return or_(in_stage, and_(is_open, Lead.stage_id.in_(before), Lead.id.in_(sent)))


def _aviso_condition(db: Session, tenant: Tenant, aviso: str):
    """Condição SQL pros avisos pendentes (mesmas regras de quando o aviso aparece na conversa)."""
    stages = funnel._stages(db, tenant.id)
    open_ids = [st.id for st in stages if not st.is_won and not st.is_lost]
    before_qualified = [st.id for st in stages if st.id in open_ids and st.order < funnel.levels(stages)["qualified"]]
    is_open = Lead.stage_id.in_(open_ids)
    by_kind = {
        "qualificado": and_(Lead.suggest_kind == "qualificado", Lead.stage_id.in_(before_qualified)),
        "ganho": and_(Lead.suggest_kind == "ganho", is_open),
        "perdido": and_(Lead.suggest_kind == "perdido", is_open),
        "outro": and_(Lead.suggest_kind == "outro", Lead.tag.notin_(NOT_SALES_TAGS)),
        "comprovante": and_(Lead.receipt_status.in_(("pending", "auto")), Lead.stage_id.notin_([st.id for st in stages if st.is_lost])),
        "sem_motivo": and_(Lead.stage_id.in_([st.id for st in stages if st.is_lost]), or_(Lead.loss_reason.is_(None), Lead.loss_reason == "")),
        "interesse": (_proposals_condition(db, tenant, stages, is_open)  # venda consultiva: aba 📄 Propostas
                      if segments.segment_for(tenant).get("consultive")
                      else Lead.stage_id == getattr(funnel.negotiation_stage(stages), "id", None)
                      if features.has(tenant, "interessados_negociando") or features.has(tenant, "agendamentos")  # aba vira 📅 Agendamentos
                      else and_(Lead.interest_at.isnot(None), is_open)),
        # 💰 venda a confirmar: comprovante que o CRM não confirmou sozinho, ou "vou buscar / pago na entrega / pode separar"
        "venda": or_(and_(Lead.receipt_status.in_(("pending", "auto")), Lead.stage_id.notin_([st.id for st in stages if st.is_lost])),
                     and_(Lead.suggest_kind == "ganho", is_open)),
        "comentario": Lead.id.in_(db.query(LeadComment.lead_id).filter(
            LeadComment.tenant_id == tenant.id, LeadComment.parent_id.is_(None), LeadComment.resolved_at.is_(None))),
    }
    # contato Time/Outro não é venda: fica fora de Interessados, venda a confirmar e dos outros avisos de venda
    sales = Lead.tag.notin_(NOT_SALES_TAGS)
    by_kind = {k: (v if k in ("outro", "comentario") else and_(v, sales)) for k, v in by_kind.items()}
    if aviso == "qualquer":
        return or_(*by_kind.values())
    return by_kind.get(aviso)


def _inbox_query(
    db: Session, tenant: Tenant, user: User, busca: str, numero: str, vendedor: str, tipo: str = "", lidas: str = "",
    etapa: str = "", aviso: str = "", fav: str = "", quando: str = "", marca: str = "",
):
    """Conversas visíveis no Inbox com os filtros aplicados. Devolve (query, removed_ids).
    marca = ⚠️ problema / 📌 importante (INBOX_FLAGS).
    tipo = quais contatos (INBOX_CONTACT_TYPES); lidas = situação (INBOX_STATUSES);
    etapa = etapa do funil."""
    query = (
        db.query(Conversation)
        .join(Lead, Lead.id == Conversation.lead_id)
        .filter(Conversation.tenant_id == tenant.id, Lead.deleted_at.is_(None), inbox_state.mirrored_sql(tenant))  # 🔒
    )
    if user.role != "admin":
        # no rodízio cada vendedor só enxerga os leads que caíram pra ele; admin vê tudo. E a conversa
        # que está no WhatsApp DELE (cliente que fala com 2 vendedores: cada um vê a sua)
        # 🔒 contato Time/Outro: só a conversa do WhatsApp DELE (a que outro vendedor tem com a mesma pessoa não aparece)
        own_ids = _own_number_ids(db, user)
        unowned_ids = db.query(WhatsAppNumber.id).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.owner_user_id.is_(None))
        # 👥 equipe: também os leads dos colegas da mesma equipe (sem grupos e sem contato Time/Outro)
        peers = teams.peer_ids(db, user)
        query = query.filter(or_(
            Conversation.whatsapp_number_id.in_(own_ids),
            and_(Lead.assigned_user_id == user.id, Lead.tag.notin_(NOT_SALES_TAGS)),
            and_(Lead.assigned_user_id == user.id, Conversation.whatsapp_number_id.in_(unowned_ids)),
            *([teams.shared_condition(peers)] if peers else []),
        ))
    if numero:
        query = query.filter(Conversation.whatsapp_number_id == numero)
    removed_ids = removed_user_ids(db, tenant.id)
    seller_condition = _seller_condition(vendedor, removed_ids)
    if seller_condition is not None:  # ☑ um ou vários vendedores marcados (e/ou sem vendedor / removidos)
        query = query.filter(seller_condition)
    elif removed_ids:  # "Toda a equipe" = só quem está na equipe hoje (e leads sem vendedor)
        query = query.filter(or_(Lead.assigned_user_id.is_(None), Lead.assigned_user_id.notin_(removed_ids)))
    status = lidas or (tipo if tipo in LEGACY_STATUS_TIPOS else "")
    if status in ("nao", "naorespondidas"):
        query = inbox_state.unanswered_filter(query)
    elif status == "naolidas":
        query = inbox_state.unread_filter(query, user)
    elif status == "vistas":
        query = inbox_state.seen_unanswered_filter(query)
    elif status == "followup":
        query = query.filter(followup.followup_condition(tenant, funnel._stages(db, tenant.id)))
    elif status == "parados":
        query = query.filter(followup.stale_condition(funnel._stages(db, tenant.id), tenant))
    if etapa:
        query = query.filter(Lead.stage_id == etapa)
    group = _INBOX_GROUP.get()
    if group is not None:  # 📊 faixa de faturamento clicada no Dashboard (recurso funil_custos)
        query = query.filter(Lead.id.in_(group["ids"] or [""]))
    if user.role != "admin":
        # ↪ lead que o vendedor passou pra outro: fora do Inbox dele, só na aba "Repassados"
        passed = and_(Lead.passed_by.like(f"%{user.id}%"), Lead.assigned_user_id.isnot(None), Lead.assigned_user_id != user.id)
        query = query.filter(passed if marca == "repassados" else ~passed)
    if marca in INBOX_FLAGS:  # 🏷 ⚠️ Problema / 📌 Importante
        query = query.filter(INBOX_FLAGS[marca][1].isnot(None))
    if fav:  # ⭐ favoritas desta pessoa (junta com os outros filtros)
        query = inbox_state.favorite_filter(query, user)
    start, end = _inbox_date_bounds(quando)
    if start:
        query = query.filter(Conversation.last_message_at >= start)
    if end:
        query = query.filter(Conversation.last_message_at < end)
    if aviso and _aviso_condition(db, tenant, aviso) is not None:
        query = query.filter(_aviso_condition(db, tenant, aviso), Lead.is_group.is_(False))
    if tipo == "favoritas":
        query = inbox_state.favorite_filter(query, user)
    elif tipo == "grupos":
        query = query.filter(Lead.is_group.is_(True))
    elif tipo == "semgrupos":
        query = query.filter(Lead.is_group.is_(False))
    elif tipo == "leads":
        query = query.filter(Lead.tag == "", Lead.is_group.is_(False))
    elif tipo == "leadsclientes":
        query = query.filter(Lead.tag.in_(("", "cliente")), Lead.is_group.is_(False))
    elif tipo in ("cliente", "outro", "time"):
        query = query.filter(Lead.tag == tipo)
    if tipo == inbox_state.INSTA_TAG:  # 📸 aba Instagram: só o Direct que não virou lead, sem conversa vazia
        query = query.filter(Lead.tag == inbox_state.INSTA_TAG, db.query(Message.id).filter(
            Message.conversation_id == Conversation.id, Message.direction == "in").exists())
    else:
        query = query.filter(Lead.tag != inbox_state.INSTA_TAG)
    busca = busca.strip()
    if busca:
        digits = "".join(ch for ch in busca if ch.isdigit())
        conditions = [Lead.name.ilike(f"%{busca}%"), Lead.company.ilike(f"%{busca}%")]  # 🏢 nome, telefone ou empresa
        if digits:
            conditions.append(Lead.phone.like(f"%{digits}%"))
        if len(busca) >= 3:  # uma busca só: nome, telefone ou o que foi escrito/falado na conversa
            conditions.append(Conversation.id.in_(
                db.query(Message.conversation_id).join(Conversation, Conversation.id == Message.conversation_id)
                .filter(Conversation.tenant_id == tenant.id, Message.direction != "note",
                        or_(Message.body.ilike(f"%{busca}%"), Message.transcript.ilike(f"%{busca}%")))))
        query = query.filter(or_(*conditions))
    return query, removed_ids


# 🏷 marcações da conversa: chave → (rótulo, coluna do lead)
INBOX_FLAGS = {
    "problema": ("⚠️ Problema", Lead.flag_problem_at),
    "importante": ("📌 Importante", Lead.flag_important_at),
}
INBOX_MARCAS = (*INBOX_FLAGS, "repassados")  # + ↪ Repassados (vendedor: leads que ele passou pra outro)


def _seller_tokens(vendedor: str) -> list:
    """Filtro de vendedor do Inbox: "" = todos; senão ids separados por vírgula (☑ vários ao mesmo
    tempo), mais "sem" (sem vendedor) e "removidos" (de usuários removidos)."""
    return [t for t in dict.fromkeys((vendedor or "").split(",")) if t]


def _seller_condition(vendedor: str, removed_ids: list):
    tokens = _seller_tokens(vendedor)
    if not tokens:
        return None
    conditions = []
    ids = [t for t in tokens if t not in ("sem", "removidos")]
    if ids:
        conditions.append(Lead.assigned_user_id.in_(ids))
    if "sem" in tokens:
        conditions.append(Lead.assigned_user_id.is_(None))
    if "removidos" in tokens and removed_ids:
        conditions.append(Lead.assigned_user_id.in_(removed_ids))
    return or_(*conditions) if conditions else Lead.id.is_(None)


def _seller_choices(db: Session, tenant: Tenant, user: User) -> list:
    """Quem aparece nas caixinhas de vendedor do Inbox: admin, todos os vendedores; vendedor numa
    equipe, ele e os colegas; fora de equipe, ninguém (vê só as dele)."""
    if user.role == "admin" or teams.sees_all(user):  # 👥 vendedor que vê todos: o mesmo filtro do admin
        return [p for p in team_members(db, tenant.id) if p.role == "agent"]
    team = teams.team_of(db, user)
    return teams.members(db, tenant.id, team.id) if team else []


def _clean_vendedor(db: Session, tenant: Tenant, user: User, vendedor: str) -> str:
    """Só o que esta pessoa pode filtrar (vendedor excluído, de outra equipe ou admin some do filtro)."""
    allowed = {p.id for p in _seller_choices(db, tenant, user)}
    if user.role == "admin":
        allowed |= {"sem", "removidos"}
    return ",".join(t for t in _seller_tokens(vendedor) if t in allowed)


def _team_shortcuts(db: Session, tenant: Tenant, user: User) -> list:
    """Atalhos de equipe nas caixinhas do Inbox: [{"team", "ids"}]. Admin vê todas; vendedor, a dele."""
    if user.role == "admin" or teams.sees_all(user):
        chosen = teams.tenant_teams(db, tenant.id)
    else:
        chosen = [t for t in [teams.team_of(db, user)] if t is not None]
    out = []
    for team in chosen:
        ids = [m.id for m in teams.members(db, tenant.id, team.id)]
        if ids:
            out.append({"team": team, "ids": ids})
    return out


def _inbox_order(ordem: str) -> list:
    if ordem == "espera":
        return _waiting_order() + [Conversation.last_message_at.desc()]
    return [Conversation.last_message_at.desc()]


def _first_per_lead(rows, limit: int = INBOX_LIST_LIMIT) -> list:
    """Um item por lead (um lead pode ter conversa em mais de um número), o mais recente primeiro."""
    picked, seen = [], set()
    for row in rows:
        if row.lead_id not in seen and len(picked) < limit:
            seen.add(row.lead_id)
            picked.append(row)
    return picked


def _list_sig(rows) -> str:
    return "|".join(f"{r.id}:{r.last_message_at.isoformat()}" for r in rows)


def _msg_sig(db: Session, lead_id: Optional[str]) -> str:
    """Muda quando chega/sai mensagem ou quando uma é editada/apagada (o texto muda de tamanho)."""
    if not lead_id:
        return "0"
    count, last, size, acks, edits = (
        db.query(func.count(Message.id), func.max(Message.created_at), func.sum(func.length(Message.body)),
                 func.sum(Message.ack), func.max(Message.edited_at))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .filter(Conversation.lead_id == lead_id)
        .one()
    )
    return f"{count}:{last.isoformat() if last else ''}:{size or 0}:{acks or 0}:{edits.isoformat() if edits else ''}"


# 🔢 Contadores das abas do Inbox (Não lidas, Não respondidas, Interessados…): são ~10 contas sobre
# todas as conversas do cliente. A atualização automática (a cada 3 s, pra cada pessoa) reaproveita a
# última conta por até COUNTS_TTL segundos — antes refazia tudo a cada mensagem nova e o banco não dava
# conta (Nova Viseu, 12/2026: banco a 190% de CPU). Abrir/recarregar a tela sempre conta de novo.
COUNTS_TTL = 20
_counts_cache: dict = {}
_counts_lock = threading.Lock()


def _inbox_counts(key: tuple, compute, use_cache: bool) -> dict:
    now = time.monotonic()
    if use_cache:
        with _counts_lock:
            hit = _counts_cache.get(key)
        if hit and now - hit[0] < COUNTS_TTL:
            return dict(hit[1])
    counts = compute()
    with _counts_lock:
        if len(_counts_cache) > 2000:  # tira as velhas (cada pessoa/filtro tem a sua)
            for old in [k for k, v in _counts_cache.items() if now - v[0] >= COUNTS_TTL]:
                _counts_cache.pop(old, None)
        _counts_cache[key] = (now, dict(counts))
    return counts


def _inbox_context(
    db: Session,
    tenant: Tenant,
    user: User,
    selected_lead_id: Optional[str],
    busca: str = "",
    numero: str = "",
    vendedor: str = "",
    tipo: str = "",
    lidas: str = "",
    limit: int = INBOX_LIST_LIMIT,
    ordem: str = "recentes",
    etapa: str = "",
    aviso: str = "",
    fav: str = "",
    quando: str = "",
    marca: str = "",
    cached_counts: bool = False,
) -> dict:
    if user.role != "admin":
        numero = ""
    vendedor = _clean_vendedor(db, tenant, user, vendedor)
    marca = marca if marca in INBOX_MARCAS else ""
    query, removed_ids = _inbox_query(db, tenant, user, busca, numero, vendedor, tipo, lidas, etapa, aviso, fav, quando, marca)

    def compute_counts() -> dict:
        def count(status: str) -> int:  # quantas em cada situação, com os outros filtros atuais
            q, _ = _inbox_query(db, tenant, user, "", numero, vendedor, tipo, status, etapa, aviso, fav, quando, marca)
            return q.with_entities(func.count(func.distinct(Conversation.lead_id))).scalar() or 0

        status_counts = {key: count(key) for key, _ in INBOX_STATUSES}

        def aviso_count(key: str) -> int:  # abas 🔥 Interessados / 💰 Venda a confirmar
            q, _ = _inbox_query(db, tenant, user, "", numero, vendedor, tipo, "", etapa, key, fav, quando)
            return q.with_entities(func.count(func.distinct(Conversation.lead_id))).scalar() or 0

        status_counts["interesse"], status_counts["venda"] = aviso_count("interesse"), aviso_count("venda")
        for key in (INBOX_MARCAS if user.role != "admin" else INBOX_FLAGS):  # abas ⚠️ Problema / 📌 Importante / ↪ Repassados
            q, _ = _inbox_query(db, tenant, user, "", numero, vendedor, tipo, "", etapa, "", fav, quando, key)
            status_counts[key] = q.with_entities(func.count(func.distinct(Conversation.lead_id))).scalar() or 0
        return status_counts

    group = _INBOX_GROUP.get()
    counts_key = (tenant.id, user.id, user.role, numero, vendedor, tipo, etapa, aviso, fav, quando, marca,
                  group["spec"] if group else "")
    status_counts = _inbox_counts(counts_key, compute_counts, cached_counts)
    unread_total, naolidas_total = status_counts["naorespondidas"], status_counts["naolidas"]
    conversations = _first_per_lead(
        query.options(joinedload(Conversation.lead).joinedload(Lead.assigned_user))  # sem 1 consulta por item
        .order_by(*_inbox_order(ordem))
        .limit(limit * 2),
        limit,
    )

    selected_lead = None
    messages = []
    active_conversation = None
    other_numbers = []
    if selected_lead_id:
        selected_lead = db.query(Lead).filter(Lead.id == selected_lead_id, Lead.tenant_id == tenant.id).first()
        if (selected_lead and user.role != "admin" and selected_lead.assigned_user_id != user.id
                and not teams.shares(selected_lead, teams.peer_ids(db, user))  # 👥 lead de colega da equipe
                and not _passed_away(selected_lead, user)  # ↪ repassado: abre só pra consulta
                and not (handover.private(selected_lead) and handover.visible_conversations(selected_lead, user))):
            selected_lead = None  # vendedor só abre conversa de lead dele (ex: link antigo de um lead transferido)
        if selected_lead and handover.visible_conversations(selected_lead, user):
            # 🔒 contato Time/Outro: só o histórico do WhatsApp de quem está olhando
            messages = handover.visible_messages(selected_lead, user)
            active_conversation = handover.visible_conversations(selected_lead, user)[-1]
            other_numbers = [] if user.role != "admin" else [
                n
                for n in db.query(WhatsAppNumber)
                .filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True))
                .order_by(WhatsAppNumber.label)
                .all()
                if n.id != active_conversation.whatsapp_number_id and n.provider != "instagram"
                and not selected_lead.phone.startswith("ig:")
                and (not n.qr_based or n.connection_state == "open")
            ]

    return {
            "list_sig": _list_sig(conversations),
            "unread": inbox_state.unread_map(db, user, [c.lead_id for c in conversations]),
            "tipo": tipo,
            "lidas": lidas,
            "unread_total": unread_total,
            "naolidas_total": naolidas_total,
            "favorites": inbox_state.favorite_ids(db, user, [c.lead_id for c in conversations]),
            "tags": inbox_state.TAGS,
            "tag_label": inbox_state.TAG_LABEL,
            "list_truncated": len(conversations) >= limit and limit < INBOX_LIST_MAX,
            "list_total": query.with_entities(func.count(func.distinct(Conversation.lead_id))).scalar() or 0,
            "list_limit": limit,
            "list_step": INBOX_LIST_LIMIT,
            "ordem": ordem,
            "order_labels": ORDER_LABELS,
            "etapa": etapa,
            "aviso": aviso,
            "avisos": INBOX_AVISOS,
            "fav": fav,
            "quando": quando,
            "marca": marca,
            "inbox_flags": [(k, label) for k, (label, _) in INBOX_FLAGS.items()],
            "inbox_dates": INBOX_DATES,
            "status_counts": status_counts,
            "contact_types": INBOX_CONTACT_TYPES + ([(inbox_state.INSTA_TAG, "📸 Instagram")] if features.has(tenant, "instagram_separado") else []),
            "statuses": INBOX_STATUSES,
            "filter_stages": funnel._stages(db, tenant.id),
            "busca": busca,
            "numero": numero,
            "vendedor": vendedor,
            "filter_numbers": db.query(WhatsAppNumber)
            .filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True))
            .order_by(WhatsAppNumber.label)
            .all()
            if user.role == "admin"
            else [],
            "filter_sellers": _seller_choices(db, tenant, user),
            "seller_tokens": _seller_tokens(vendedor),
            "seller_teams": _team_shortcuts(db, tenant, user),
            "my_team": teams.team_of(db, user),
            "sees_all": teams.sees_all(user),
            "has_removed": bool(removed_ids) if user.role == "admin" else False,
            "msg_sig": _msg_sig(db, selected_lead.id) if selected_lead else "0",
            "tenant": tenant,
            "user": user,
            "active_nav": "inbox",
            "conversations": conversations,
            "selected_lead": selected_lead,
            "messages": messages,
            "active_conversation": active_conversation,
            "other_numbers": other_numbers,
            "platform": resolve_platform(selected_lead.attribution) if selected_lead else None,
            "bulk_people": [p for p in team_members(db, tenant.id, only_active=True)]
            if _can_transfer(user, tenant) and not features.has(tenant, "passar_so_na_ficha") else [],
            "transfer_people": _transfer_options(db, tenant, selected_lead)
            if selected_lead and not selected_lead.is_group and _can_transfer(user, tenant)
            and not features.has(tenant, "passar_so_na_ficha") else [],
            "stages": db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id).order_by(PipelineStage.order).all()
            if selected_lead and not selected_lead.is_group else [],
            "deal_info": deals.summary(db, selected_lead) if selected_lead and not selected_lead.is_group else None,
            "can_settle": bool(selected_lead and not selected_lead.is_group and response_times.waiting_since(selected_lead)),
            "platform_label": PLATFORM_LABEL[resolve_platform(selected_lead.attribution)] if selected_lead else None,
            "comments": comments.thread(db, selected_lead) if selected_lead and not selected_lead.is_group else [],
            "next_number": handover.next_number(db, selected_lead) if selected_lead and selected_lead.conversations else None,
            "lead_recado_open": bool(selected_lead and comments.open_count(db, selected_lead)),
            "other_sellers": handover.other_sellers(db, selected_lead, user) if selected_lead and not selected_lead.is_group else [],
            "shared_leads": handover.shared_lead_ids(db, [c.lead_id for c in conversations]),
            "private_view": bool(selected_lead and user.role != "admin" and handover.private(selected_lead)),
            "not_mirrored": bool(selected_lead and any(not inbox_state.conversation_mirrored(c, selected_lead)
                                                       for c in selected_lead.conversations)),
            "passed_view": bool(selected_lead and _passed_away(selected_lead, user)),
    }


def _transfer_options(db: Session, tenant: Tenant, lead: Lead) -> list:
    """Pra quem dá pra transferir: equipe ativa (menos quem já atende), com o WhatsApp
    conectado de cada um (pra oferecer "continuar pelo número dele")."""
    numbers = {
        n.owner_user_id: n
        for n in db.query(WhatsAppNumber).filter(
            WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True), WhatsAppNumber.owner_user_id.isnot(None)
        )
        if not n.qr_based or n.connection_state == "open"
    }
    current = lead.active_conversation.whatsapp_number_id if lead.active_conversation else None
    return [
        {"user": p, "number": numbers[p.id] if p.id in numbers and numbers[p.id].id != current else None}
        for p in team_members(db, tenant.id, only_active=True)
        if p.id != lead.assigned_user_id
    ]


INBOX_FILTER_COOKIE = "inbox_filtro_v3"  # v3: padrão "Tudo (menos grupos)" + "Todas as etapas" pra todo mundo
INBOX_TEXT_COOKIE = "inbox_texto"
INBOX_OWN_COOKIE = "inbox_vendedor_padrao"  # 👥 já aplicou o "filtro em mim mesmo" nesta sessão


# 📊 Dashboard → "Que leads entraram no período" (recurso funil_custos): clicar numa faixa de faturamento abre o
# Inbox só com esses leads. Lembrado num cookie (como a busca no texto) até limpar ou sair do Inbox.
INBOX_GROUP_COOKIE = "inbox_grupo"
_INBOX_GROUP: contextvars.ContextVar = contextvars.ContextVar("inbox_group", default=None)


def _inbox_group(db: Session, tenant: Tenant, user: User, spec: str) -> Optional[dict]:
    """spec = "faixa|AAAA-MM-DD|AAAA-MM-DD|vendedor|canal" → {"spec", "faixa", "label", "ids", "total"} (None se inválido)."""
    if not spec or user.role != "admin" or not features.has(tenant, "funil_custos"):
        return None
    parts = (spec.split("|") + ["", "", "", "", ""])[:5]
    faixa, date_from, date_to, seller, canal = parts
    cfg = lead_profile.config(tenant)
    if not cfg or not faixa:
        return None
    from app.services import mql_report

    query = db.query(Lead).filter(
        Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS), Lead.is_group.is_(False),
        companies.not_joined(tenant))
    start, end = _parse_date(date_from), _parse_date(date_to)
    if start:
        query = query.filter(Lead.created_at >= local_to_utc(datetime.datetime.combine(start, datetime.time.min)))
    if end:
        query = query.filter(Lead.created_at <= local_to_utc(datetime.datetime.combine(end, datetime.time.max)))
    if seller:
        query = query.filter(Lead.assigned_user_id == seller)
    leads = query.options(selectinload(Lead.attribution)).all()
    if canal in channels.CHANNEL_KEYS:
        by_ad = channels.campaign_by_ad(db, tenant.id)
        leads = [lead for lead in leads if channels.lead_matches(lead, canal, by_ad)]
    ids = [lead.id for lead in leads
           if mql_report._bucket(lead_profile._answers(lead).get("faturamento", ""), cfg["faturamento"]) == faixa]
    period = " a ".join(d.strftime("%d/%m") for d in (start, end) if d)
    return {"spec": spec, "faixa": faixa, "period": period, "ids": ids, "total": len(ids)}


def _render_inbox(request: Request, db: Session, tenant: Tenant, user: User, selected_lead_id: Optional[str]):
    # filtros de número/vendedor ficam lembrados (cookie) ao abrir conversa, responder, etc.
    qp = request.query_params
    cookie = request.cookies.get(INBOX_FILTER_COOKIE)
    saved = ((cookie if cookie is not None else "||semgrupos|||") + "||||||||").split("|")  # padrão: tudo menos grupos, todas as etapas
    numero = ""  # filtro por número saiu do Inbox: o vendedor já é o dono do número
    vendedor = qp.get("vendedor", saved[1]) if "numero" in qp or "vendedor" in qp else saved[1]
    tipo = qp.get("tipo", saved[2])
    if tipo == inbox_state.INSTA_TAG and ((not qp and not selected_lead_id) or not features.has(tenant, "instagram_separado")):
        tipo = "semgrupos"  # 📸 o menu "Inbox" (/inbox sem nada) é o do WhatsApp; dentro da aba Instagram, ela continua
    lidas = qp.get("lidas", saved[3])
    etapa = qp.get("etapa", saved[5])
    aviso = qp.get("aviso", saved[6])
    if aviso not in dict(INBOX_AVISOS):
        aviso = ""
    fav = "1" if qp.get("fav", saved[7]) == "1" else ""
    quando = qp.get("quando", saved[8])
    if quando not in dict(INBOX_DATES):
        quando = ""
    marca = qp.get("marca", saved[9])
    if marca not in INBOX_MARCAS:
        marca = ""
    if tipo == "favoritas":  # antes "Favoritas" era um tipo; agora é um botão que junta com os outros
        tipo, fav = "semgrupos", "1"
    # filtros de antes (situação misturada nos tipos; "nao" = não respondidas)
    if tipo in LEGACY_STATUS_TIPOS:
        lidas, tipo = tipo, "semgrupos"
    if lidas == "nao":
        lidas = "naorespondidas"
    if lidas == "parados":  # "⏰ Parados" saiu do Inbox (o follow-up automático cuida de quem sumiu)
        lidas = ""
    if etapa and not db.query(PipelineStage.id).filter(PipelineStage.id == etapa, PipelineStage.tenant_id == tenant.id).first():
        etapa = ""
    ordem = qp.get("ordem", saved[4]) if qp.get("ordem", saved[4]) in dict(ORDER_LABELS) else "recentes"
    # ☑ vários vendedores: vêm como ?vendedor=a&vendedor=b (caixinhas) ou "a,b" (link/cookie)
    if "vendedor" in qp:
        vendedor = ",".join(v for v in qp.getlist("vendedor") if v)
    # filtro lembrado de um vendedor/número que foi excluído depois (ou de outra equipe): sai do filtro
    vendedor = _clean_vendedor(db, tenant, user, vendedor)
    # 👥 vendedor que vê todos: a cada vez que entra (sessão do navegador), o filtro começa nele mesmo
    own_default = teams.sees_all(user) and not request.cookies.get(INBOX_OWN_COOKIE)
    if own_default and "vendedor" not in qp:
        vendedor = user.id
    if numero and not db.query(WhatsAppNumber.id).filter(WhatsAppNumber.id == numero, WhatsAppNumber.tenant_id == tenant.id).first():
        numero = ""
    inbox_state.ensure_baseline(db, user)
    if selected_lead_id:
        inbox_state.mark_read(db, user.id, selected_lead_id)
        _NAV_UNREAD_CACHE.pop((tenant.id, user.id), None)  # 🔴 o número do menu já desconta a conversa aberta
    group_spec = qp["grupo"] if "grupo" in qp else unquote(request.cookies.get(INBOX_GROUP_COOKIE, ""))
    group = _inbox_group(db, tenant, user, group_spec[:300])
    token = _INBOX_GROUP.set(group)
    try:
        ctx = _inbox_context(
            db, tenant, user, selected_lead_id, qp.get("busca", ""), numero, vendedor, tipo, lidas, _list_limit(qp.get("qtd")), ordem, etapa, aviso, fav, quando, marca
        )
        if group:
            group["with_chat"] = len({lid for (lid,) in db.query(Conversation.lead_id).filter(
                Conversation.tenant_id == tenant.id, Conversation.lead_id.in_(group["ids"] or [""])).distinct()})
    finally:
        _INBOX_GROUP.reset(token)
    ctx["inbox_group"] = group
    ctx["quick_replies"] = replies_for_js(db, tenant, user)
    # 🔎 busca no texto das conversas: a lista da esquerda vira os resultados e continua ali
    # enquanto a pessoa abre cada conversa (o texto vai no link); some ao apagar o texto
    # lembrada num cookie de sessão: responder/trocar filtro não perde a busca; sair do Inbox
    # (outra aba do menu) apaga o cookie (base.html), e apagar o texto também
    texto = (qp["texto"] if "texto" in qp else unquote(request.cookies.get(INBOX_TEXT_COOKIE, ""))).strip()[:100]
    ctx["texto"] = texto
    ctx["text_hits"] = _text_search(db, tenant, user, texto, vendedor, per_lead=True) if len(texto) >= 3 else None
    response = templates.TemplateResponse(request, "inbox.html", ctx)
    if len(texto) >= 3:
        response.set_cookie(INBOX_TEXT_COOKIE, quote(texto), samesite="lax")  # sem httponly: o menu apaga
    else:
        response.delete_cookie(INBOX_TEXT_COOKIE)
    if group:
        response.set_cookie(INBOX_GROUP_COOKIE, quote(group["spec"]), samesite="lax")  # sem httponly: o menu apaga
    else:
        response.delete_cookie(INBOX_GROUP_COOKIE)
    if own_default:
        response.set_cookie(INBOX_OWN_COOKIE, "1", httponly=True, samesite="lax")  # sem validade: vale até fechar o navegador
    response.set_cookie(INBOX_FILTER_COOKIE, f"{numero}|{vendedor}|{tipo}|{lidas}|{ordem}|{etapa}|{aviso}|{fav}|{quando}|{marca}", httponly=True, samesite="lax")
    return response


@router.post("/inbox/{lead_id}/lida")
def inbox_mark_read(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if _visible_lead(db, tenant, user, lead_id):
        inbox_state.mark_read(db, user.id, lead_id)
    return JSONResponse({"ok": True})


@router.post("/inbox/{lead_id}/favorita")
def inbox_favorite(
    lead_id: str,
    valor: str = Form("1"),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if _visible_lead(db, tenant, user, lead_id):
        inbox_state.set_favorite(db, user.id, lead_id, valor == "1")
    return JSONResponse({"ok": True})


def _lead_for_action(db: Session, tenant: Tenant, user: User, lead_id: str) -> Lead:
    """Lead que esta pessoa pode mexer: admin mexe em todos, vendedor nos dele e nos dos colegas da equipe."""
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None)).first()
    if not lead or (user.role != "admin" and lead.assigned_user_id != user.id
                    and not teams.shares(lead, teams.peer_ids(db, user))):
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    return lead


def _add_note(db: Session, lead: Lead, text: str) -> None:
    """Aviso no meio da conversa (só no CRM, o cliente não recebe): transferência, encerramento."""
    conversation = lead.active_conversation
    if conversation is not None:
        db.add(Message(conversation_id=conversation.id, direction="note", body=text))


def _parse_brl(text: str) -> float:
    """'10.000,50' / '10000,5' / '10.000' / '1250.90' -> número. Vírgula = centavos;
    ponto seguido de 3 dígitos = milhar."""
    text = (text or "").strip().replace("R$", "").replace(" ", "")
    if not text:
        return 0.0
    if "," in text:
        return float(text.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        return float(text.replace(".", ""))
    return float(text)


@router.post("/leads/{lead_id}/etapa")
def set_lead_stage(
    lead_id: str,
    stage_id: str = Form(...),
    deal_value: str = Form(""),
    loss_reason: str = Form(""),
    loss_detail: str = Form(""),
    pay_mode: Optional[str] = Form(None),  # venda parcelada (features "pagamento_parcelado")
    down_payment: str = Form(""),
    installments: str = Form(""),
    installment_value: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Etapa do funil + valor da venda direto do topo da conversa (sem abrir a ficha)."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    stage = db.query(PipelineStage).filter(PipelineStage.id == stage_id, PipelineStage.tenant_id == tenant.id).first()
    if stage is None:
        return JSONResponse({"ok": False, "error": "etapa não encontrada"}, status_code=404)
    try:
        value = _parse_brl(deal_value)
        if value <= 0 and pay_mode == "parcelado" and features.has(tenant, "pagamento_parcelado"):
            value = car_deal.form_total(down_payment, installments, installment_value, _parse_brl)  # entrada + parcelas
    except ValueError:
        return JSONResponse({"ok": False, "error": "valor inválido (use só números, ex: 1250,90)"}, status_code=400)
    if stage.is_won and value <= 0:
        return JSONResponse({"ok": False, "error": f"pra marcar como {stage.name}, preencha " + ("a mensalidade" if lead_profile.sells_monthly(tenant) else "o valor da venda")}, status_code=400)
    changed = lead.stage_id != stage.id
    if changed and funnel.is_automatic(stage):
        return JSONResponse({"ok": False, "error": funnel.AUTOMATIC_MSG}, status_code=400)
    loss_error = funnel.check_loss(db, lead, stage, loss_reason) if changed or loss_reason != lead.loss_reason else None
    if loss_error:
        return JSONResponse({"ok": False, "error": loss_error}, status_code=400)
    funnel.set_stage(lead, stage)
    if value > 0:
        lead.deal_value = value
        if lead_profile.sells_monthly(tenant):
            lead_profile.save_sale(lead, value)  # 💰 valor da venda = mensalidade (fica igual na ficha)
    if pay_mode is not None and features.has(tenant, "pagamento_parcelado"):
        car_deal.save_form(lead, pay_mode, down_payment, installments, installment_value, _parse_brl)
    if stage.is_lost:
        lead.loss_reason, lead.loss_detail = loss_reason, loss_detail.strip()
    db.commit()
    if changed and stage.conversion_event_name:
        dispatch_stage_conversion(db, lead, stage.conversion_event_name)
    return JSONResponse({"ok": True})


@router.post("/leads/{lead_id}/novo-negocio")
def new_deal(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """"+ Novo negócio": o cliente que já fechou (ganho/perdido) quer comprar de novo antes dos
    7 dias em que o CRM abriria sozinho. A conversa passa pro negócio novo."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    if not deals.is_closed(lead):
        return RedirectResponse(url=f"/leads/{lead_id}?erro=" + quote("Esse negócio ainda está em aberto: feche como Ganho ou Perdido antes de abrir outro."), status_code=302)
    if deals.history(db, lead)[-1].id != lead.id:
        return RedirectResponse(url=f"/leads/{lead_id}?erro=" + quote("Já existe um negócio mais novo pra esse cliente."), status_code=302)
    new = deals.open_new(db, lead, by_customer=False, user_id=user.id)
    return RedirectResponse(url=f"/inbox/{new.id}" if new.conversations else f"/leads/{new.id}?salvo=1", status_code=302)


@router.post("/leads/{lead_id}/comprovante")
def confirm_receipt(
    lead_id: str,
    acao: str = Form(...),
    valor: str = Form(""),
    voltar: str = Form(""),
    ajax: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """💸 Comprovante lido pela IA: confirmar = marca Ganho com o valor; descartar = não era venda."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    if lead.receipt_status == "auto":
        # 💸 venda já marcada pelo comprovante: o vendedor confere o valor (ou diz que não foi venda)
        if acao == "confirmar":
            try:
                amount = _parse_brl(valor) or (lead.receipt_amount or 0)
            except ValueError:
                amount = lead.receipt_amount or 0
            if amount <= 0:
                raise HTTPException(status_code=400, detail="Valor inválido")
            if abs((lead.deal_value or 0) - amount) > 0.01:
                _add_note(db, lead, f"💸 Valor da venda corrigido por {user.name}: R$ {receipts._brl(lead.deal_value or 0)} → R$ {receipts._brl(amount)}")
            lead.deal_value = amount
            lead.receipt_status = "confirmed"
        else:
            stages = funnel._stages(db, tenant.id)
            back = funnel.in_service_stage(stages) or next((st for st in stages if not st.is_won and not st.is_lost), None)
            if back is not None:
                funnel.set_stage(lead, back)
            lead.deal_value = None
            lead.receipt_log = "\n".join((lead.receipt_log or "").splitlines()[:-1])
            lead.receipt_status = "dismissed"
            _add_note(db, lead, f"💸 {user.name} disse que o comprovante não era venda: o lead voltou pra {back.name if back else 'o atendimento'}")
        db.commit()
        return JSONResponse({"ok": True}) if ajax else RedirectResponse(
            url=voltar if voltar.startswith("/") else f"/inbox/{lead_id}", status_code=302)
    if lead.receipt_status != "pending":
        return JSONResponse({"ok": True}) if ajax else RedirectResponse(url=voltar or f"/inbox/{lead_id}", status_code=302)
    if lead.stage and lead.stage.is_won and acao in ("somar", "incluido"):
        # venda já fechada: outro item da mesma compra (soma) ou o comprovante que já estava no valor
        try:
            amount = _parse_brl(valor) or (lead.receipt_amount or 0)
        except ValueError:
            amount = lead.receipt_amount or 0
        if amount <= 0:
            raise HTTPException(status_code=400, detail="Valor inválido")
        receipts.log_receipt(lead, amount, lead.receipt_info)
        lead.receipt_status = "confirmed"
        if acao == "somar":
            lead.deal_value = round((lead.deal_value or 0) + amount, 2)
            _add_note(db, lead, f"💸 Comprovante de R$ {receipts._brl(amount)} somado à venda por {user.name}: "
                                f"agora R$ {receipts._brl(lead.deal_value)}")
        db.commit()
        return JSONResponse({"ok": True}) if ajax else RedirectResponse(
            url=voltar if voltar.startswith("/") else f"/inbox/{lead_id}", status_code=302)
    if acao == "confirmar":
        won = next((st for st in funnel._stages(db, tenant.id) if st.is_won), None)
        try:
            amount = _parse_brl(valor) or (lead.receipt_amount or 0)
        except ValueError:
            amount = lead.receipt_amount or 0
        if won is None or amount <= 0:
            raise HTTPException(status_code=400, detail="Valor inválido")
        changed = lead.stage_id != won.id
        funnel.set_stage(lead, won)
        lead.deal_value = amount
        lead.receipt_status = "confirmed"
        receipts.log_receipt(lead, amount, lead.receipt_info)
        shown = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        _add_note(db, lead, f"💸 Venda confirmada pelo comprovante (R$ {shown}) por {user.name}")
        db.commit()
        if changed and won.conversion_event_name:
            dispatch_stage_conversion(db, lead, won.conversion_event_name)
    else:
        lead.receipt_status = "dismissed"
        db.commit()
    if ajax:
        return JSONResponse({"ok": True})
    return RedirectResponse(url=voltar if voltar.startswith("/") else f"/inbox/{lead_id}", status_code=302)


@router.post("/leads/{lead_id}/sugestao")
def answer_suggestion(
    lead_id: str,
    acao: str = Form(...),
    tipo: str = Form(""),
    valor: str = Form(""),
    loss_reason: str = Form(""),
    loss_detail: str = Form(""),
    voltar: str = Form(""),
    ajax: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """💡 Sugestão de etapa (services/suggestions.py): aceitar aplica; "Não" não volta a sugerir."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    back = voltar if voltar.startswith("/") else f"/inbox/{lead_id}"

    def done(error: str = ""):
        if ajax:
            return JSONResponse({"ok": not error, "error": error}, status_code=400 if error else 200)
        return RedirectResponse(url=back + (("&" if "?" in back else "?") + "erro=" + quote(error) if error else ""), status_code=302)

    kind = tipo or lead.suggest_kind
    if acao != "aceitar":
        lead.suggest_kind = kind
        suggestions.dismiss(lead)
        db.commit()
        return done()
    stages = funnel._stages(db, tenant.id)
    target = None
    if kind == "qualificado":
        target = funnel.stage_named(stages, "Qualificado", "Qualificados")
    elif kind == "ganho":
        target = next((st for st in stages if st.is_won), None)
        try:
            amount = _parse_brl(valor) or (lead.quoted_value or 0)
        except ValueError:
            amount = 0
        if amount <= 0:
            return done("Preencha o valor da venda.")
        lead.deal_value = amount
    elif kind == "perdido":
        target = funnel.lost_stage(stages, lead)
        error = funnel.check_loss(db, lead, target, loss_reason) if target else "Etapa Perdido não encontrada."
        if error:
            return done(error)
        lead.loss_reason, lead.loss_detail = loss_reason, loss_detail.strip()
    elif kind == "outro":
        lead.tag = "outro"
    if target is not None and (lead.stage is None or target.order > lead.stage.order or target.is_won or target.is_lost):
        changed = lead.stage_id != target.id
        funnel.set_stage(lead, target)
        if changed and target.conversion_event_name:
            dispatch_stage_conversion(db, lead, target.conversion_event_name)
    lead.suggest_kind = ""
    _add_note(db, lead, f"💡 {suggestions.KIND_LABEL.get(kind, kind)}: confirmado por {user.name}")
    db.commit()
    return done()


@router.post("/leads/{lead_id}/encerrar")
def settle_lead(
    lead_id: str,
    voltar: str = Form(""),
    ajax: str = Form(""),
    resultado: str = Form(""),  # "" só encerra · "perdido" · "outro" (não é venda)
    loss_reason: str = Form(""),
    loss_detail: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """"✓ Encerrar atendimento": o cliente só agradeceu/finalizou, não precisa de resposta.
    Sai do "aguardando resposta" e do "Não respondidas" até ele mandar mensagem de novo."""
    lead = _lead_for_action(db, tenant, user, lead_id)
    back = voltar if voltar.startswith("/") else f"/inbox/{lead_id}"
    note = f"✓ Atendimento encerrado por {user.name} (sem resposta necessária)"
    if resultado == "perdido" and not lead.is_group:
        lost = funnel.lost_stage(funnel._stages(db, tenant.id), lead)
        error = funnel.check_loss(db, lead, lost, loss_reason) if lost else "Este funil não tem etapa de perdido"
        if error:
            if ajax:
                return JSONResponse({"ok": False, "error": error}, status_code=400)
            return RedirectResponse(url=f"{back}?erro={quote(error)}", status_code=302)
        funnel.set_stage(lead, lost)
        lead.loss_reason, lead.loss_detail = loss_reason, loss_detail.strip()
        note = f"✓ Atendimento encerrado por {user.name}: lead perdido ({loss_reason})"
    elif resultado == "outro" and not lead.is_group:
        lead.tag = "outro"
        note = f"✓ Atendimento encerrado por {user.name}: não é venda (marcado como Outro)"
    response_times.settle(lead, user.id)
    if lead.assigned_user_id == user.id:
        inbox_state.mark_seen_by_seller(lead)
    _add_note(db, lead, note)
    db.commit()
    if ajax:
        return JSONResponse({"ok": True})
    return RedirectResponse(url=back, status_code=302)


def _can_transfer_here(user: User, tenant: Tenant) -> bool:
    """Passar pelo Inbox (⋯ Mais, clique direito, várias): não no cliente com "passar_so_na_ficha"."""
    return _can_transfer(user, tenant) and not features.has(tenant, "passar_so_na_ficha")


def _can_transfer(user: User, tenant: Tenant) -> bool:
    """Admin, ou vendedor com "Passa leads" ligado em Equipe; nunca no cliente com o recurso "sem_passar_lead"."""
    if features.has(tenant, "sem_passar_lead"):
        return False
    return not user.read_only and (user.role == "admin" or bool(user.can_transfer))


def _transfer(db: Session, tenant: Tenant, user: User, lead: Lead, target: User, trocar_numero: str = "") -> None:
    """Passa o lead (com a conversa inteira) pro `target`, com a nota na conversa (sem commit)."""
    if features.has(tenant, "passar_troca_numero"):
        trocar_numero = "1"
    previous = lead.assigned_user.name if lead.assigned_user else "ninguém"
    previous_id = lead.assigned_user_id
    lead.assigned_user_id = target.id
    passed = [i for i in (lead.passed_by or "").split(",") if i and i != target.id]  # voltou pra alguém: sai da lista dele
    if previous_id and previous_id != target.id and previous_id not in passed:
        passed.append(previous_id)  # ↪ quem tinha o lead: some do Inbox dele (aba "Repassados")
    lead.passed_by = ",".join(passed)[-400:]
    ownership.changed(db, lead, previous_id, f"transferido por {user.name}", note=False)  # a nota de transferência vem abaixo
    lead.seen_at = None  # o novo vendedor ainda não viu
    for conversation in lead.conversations:
        conversation.assigned_user_id = target.id
    note = f"↪ Transferido de {previous} para {target.name} por {user.name}"
    if trocar_numero and not (lead.phone or "").startswith("ig:"):  # 📸 Direct não troca pra WhatsApp
        number = (
            db.query(WhatsAppNumber)
            .filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.owner_user_id == target.id, WhatsAppNumber.is_active.is_(True))
            .first()
        )
        if number is not None:
            previous_conv = lead.active_conversation
            conversation = next((c for c in lead.conversations if c.whatsapp_number_id == number.id), None)
            if conversation is None:
                conversation = Conversation(
                    tenant_id=tenant.id, lead_id=lead.id, whatsapp_number_id=number.id, assigned_user_id=target.id,
                    last_preview=previous_conv.last_preview if previous_conv else "",  # a lista mostra a última mensagem de verdade
                )
                db.add(conversation)
            conversation.last_message_at = datetime.datetime.utcnow()  # vira a conversa ativa
            db.flush()
            db.refresh(lead)
            note += f" — próximas mensagens pelo WhatsApp {number.label}"
    _add_note(db, lead, note)


@router.post("/leads/transferir-lote")
def transfer_leads_batch(
    lead_ids: List[str] = Form(...),
    para: str = Form(...),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """↪ Passa várias conversas de uma vez (Inbox: ⋮ numa conversa ou "Selecionar várias"), sem abrir
    cada uma. Mesma regra do passar de dentro da conversa; grupo e lead de outro (pra vendedor) ficam de fora."""
    if not _can_transfer(user, tenant):
        raise HTTPException(status_code=403, detail="Só o admin (ou quem tem a permissão em Equipe) passa leads pra outro vendedor")
    target = next((p for p in team_members(db, tenant.id, only_active=True) if p.id == para), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Vendedor não encontrado")
    query = db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.id.in_(lead_ids[:500]), Lead.deleted_at.is_(None),
                                  Lead.is_group.is_(False), or_(Lead.assigned_user_id != target.id, Lead.assigned_user_id.is_(None)))
    if user.role != "admin":
        query = query.filter(Lead.assigned_user_id == user.id)
    moved = []
    for lead in query.all():
        _transfer(db, tenant, user, lead, target)
        moved.append(lead.id)
    db.commit()
    for lead_id in moved:
        inbox_state.mark_unread(db, target.id, lead_id)  # chega destacado no Inbox de quem recebeu
    return JSONResponse({"ok": True, "n": len(moved), "para": target.name})


@router.post("/leads/{lead_id}/transferir")
def transfer_lead(
    lead_id: str,
    para: str = Form(...),
    trocar_numero: str = Form(""),
    ajax: str = Form(""),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Passa o lead (com a conversa inteira) pra outro vendedor. O histórico todo continua no
    CRM: quem recebe abre a conversa e vê tudo, desde a 1ª mensagem. Com `trocar_numero` (ou o
    recurso "passar_troca_numero" do cliente), as próximas mensagens saem pelo WhatsApp do novo vendedor."""
    if not _can_transfer(user, tenant):
        raise HTTPException(status_code=403, detail="Só o admin (ou quem tem a permissão em Equipe) passa leads pra outro vendedor")
    lead = _lead_for_action(db, tenant, user, lead_id)
    target = next((p for p in team_members(db, tenant.id, only_active=True) if p.id == para), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Vendedor não encontrado")
    _transfer(db, tenant, user, lead, target, trocar_numero)
    db.commit()
    inbox_state.mark_unread(db, target.id, lead.id)  # chega destacado no Inbox de quem recebeu
    if ajax:
        return JSONResponse({"ok": True})
    if voltar.startswith("/"):
        return RedirectResponse(url=voltar, status_code=302)
    # vendedor que passou o lead adiante não enxerga mais a conversa
    return RedirectResponse(url=f"/inbox/{lead_id}" if user.role == "admin" else "/inbox?transferido=1", status_code=302)


@router.post("/inbox/{lead_id}/nao-lida")
def inbox_mark_unread(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if _visible_lead(db, tenant, user, lead_id):
        inbox_state.mark_unread(db, user.id, lead_id)
    return JSONResponse({"ok": True})


@router.post("/leads/{lead_id}/marca")
def lead_flag(
    lead_id: str,
    tipo: str = Form(...),
    ajax: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🏷 Liga/desliga ⚠️ Problema ou 📌 Importante na conversa (quem vê a conversa pode marcar).
    Fica um registro na conversa (só no CRM) com quem marcou/desmarcou."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or tipo not in INBOX_FLAGS:
        raise HTTPException(status_code=404, detail="Conversa não encontrada")
    label, column = INBOX_FLAGS[tipo]
    on = getattr(lead, column.key) is None
    setattr(lead, column.key, datetime.datetime.utcnow() if on else None)
    _add_note(db, lead, f"🏷 {user.name} {'marcou como' if on else 'tirou a marcação'} {label}")
    db.add(lead)
    db.commit()
    if ajax:
        return JSONResponse({"ok": True, "on": on})
    return RedirectResponse(url=f"/inbox/{lead_id}", status_code=302)


@router.post("/leads/{lead_id}/tentativa")
def lead_attempt(
    lead_id: str,
    voltar: str = Form(""),
    quando: str = Form(""),
    canal: str = Form(""),
    nota: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📞 "+ tentativa": o vendedor chamou o cliente por fora (ligação, e-mail...) sem resposta."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    when = None
    if quando:
        try:  # data/hora opcional (horário de Brasília); vazio = agora
            when = local_to_utc(datetime.datetime.fromisoformat(quando[:16]))
        except ValueError:
            when = None
    if when and when > datetime.datetime.utcnow():
        when = datetime.datetime.utcnow()
    canal = canal if canal in response_times.ATTEMPT_CHANNELS else ""
    response_times.count_attempt(lead, when, force=True, channel=canal, note=nota.strip(), who=user.name)
    extra = " · ".join(x for x in (canal, (when and fmt_local(when)) or "", nota.strip()[:120]) if x)
    _add_note(db, lead, f"📞 {user.name} registrou o {response_times.attempt_label(lead)}" + (f" ({extra})" if extra else ""))
    db.add(lead)
    db.commit()
    back = voltar if voltar.startswith(("/inbox/", "/leads/")) else f"/leads/{lead_id}"
    return RedirectResponse(url=back, status_code=302)


@router.post("/leads/{lead_id}/tag")
def set_lead_tag(
    lead_id: str,
    tag: str = Form(""),
    voltar: str = Form(""),
    ajax: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Etiqueta do contato: Lead / Cliente / Outro / Time (qualquer pessoa da equipe pode mudar)."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or tag not in inbox_state.TAG_LABEL:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    lead.tag = tag
    db.add(lead)
    db.commit()
    if ajax:
        return JSONResponse({"ok": True})
    return RedirectResponse(url=voltar if voltar.startswith("/") else f"/inbox/{lead_id}", status_code=302)


@router.post("/leads/{lead_id}/virar-lead")
def instagram_to_lead(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📸 Instagram separado: o contato do Direct vira lead (entra no Inbox, no Pipeline e no Dashboard)."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or user.read_only:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    if lead.tag == inbox_state.INSTA_TAG:
        lead.tag = ""
        conv = lead.active_conversation
        if conv is not None:
            db.add(Message(conversation_id=conv.id, direction="note", body=f"➡️ {user.name} transformou o contato do Instagram em lead"))
        db.commit()
    return RedirectResponse(url=f"/inbox/{lead_id}?tipo=semgrupos", status_code=302)


@router.post("/leads/{lead_id}/espelhar")
def set_lead_mirror(
    lead_id: str,
    valor: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🔒 Não espelhar este contato no CRM (conversa pessoal): só admin liga/desliga."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin muda isso")
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.tenant_id == tenant.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    lead.no_mirror = valor == "1"
    db.add(lead)
    db.commit()
    return RedirectResponse(url=f"/leads/{lead_id}?salvo=1", status_code=302)


@router.get("/inbox-atualizar")
def inbox_refresh(
    lead: str = "",
    busca: str = "",
    numero: str = "",
    vendedor: str = "",
    tipo: str = "",
    lidas: str = "",
    qtd: str = "",
    ordem: str = "recentes",
    etapa: str = "",
    aviso: str = "",
    fav: str = "",
    quando: str = "",
    marca: str = "",
    ls: str = "",
    ms: str = "",
    inbox_grupo: str = Cookie(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Chamado a cada poucos segundos pela tela do Inbox: devolve a lista e a
    conversa aberta já desenhadas, com uma "assinatura" pra tela só trocar o
    que mudou (mensagem nova do cliente ou enviada pelo celular)."""
    token = _INBOX_GROUP.set(_inbox_group(db, tenant, user, unquote(inbox_grupo)[:300]))  # 📊 faixa do Dashboard
    try:
        # checagem rápida (2 consultas leves): só monta a tela se algo mudou
        if user.role != "admin":
            numero = ""
        vendedor = _clean_vendedor(db, tenant, user, vendedor)
        limit = _list_limit(qtd)
        marca = marca if marca in INBOX_MARCAS else ""
        query, _ = _inbox_query(db, tenant, user, busca, numero, vendedor, tipo, lidas, etapa, aviso, fav, quando, marca)
        rows = _first_per_lead(
            query.with_entities(Conversation.id, Conversation.lead_id, Conversation.last_message_at)
            .order_by(*_inbox_order(ordem))
            .limit(limit * 2),
            limit,
        )
        current_msg_sig = _msg_sig(db, lead or None)
        if _list_sig(rows) == ls and current_msg_sig == ms:
            return JSONResponse({"changed": False})  # nada novo: resposta mínima, sem desenhar nada
        if lead and current_msg_sig != ms:
            inbox_state.mark_read(db, user.id, lead)  # chegou mensagem na conversa que está aberta: já foi vista
        ctx = _inbox_context(db, tenant, user, lead or None, busca, numero, vendedor, tipo, lidas, limit, ordem, etapa, aviso, fav, quando, marca,
                             cached_counts=True)
        return JSONResponse(
            {
                "list_sig": ctx["list_sig"],
                "list_html": templates.get_template("_inbox_list.html").render(ctx),
                "unread_total": ctx["unread_total"],
                "status_counts": ctx["status_counts"],
                "msg_sig": ctx["msg_sig"],
                "msg_html": templates.get_template("_inbox_messages.html").render(ctx) if lead else "",
            }
        )
    finally:
        _INBOX_GROUP.reset(token)


# ---------- Visão da equipe: até 4 vendedores lado a lado (só admin) ----------
TEAM_VIEW_MAX = 50  # na prática: a equipe toda (a tela rola de lado)
TEAM_VIEW_PER_COLUMN = 30
TEAM_VIEW_COOKIE = "inbox_equipe"


# filtros de cada coluna (clique nos contadores do cabeçalho), do ponto de vista do VENDEDOR:
#   pend      = ⏳ aguardando resposta (todas)
#   naovistas = 🙈 aguardando e ele nem abriu a conversa (no CRM ou no celular)
#   vistas    = 👀 aguardando, ele abriu/leu e não respondeu
#   grupos    = 👥 só os grupos (sem filtro, a coluna mostra só leads)
#   gruposnv  = 👥 grupos com mensagem nova que ele não viu
TEAM_MODES = {
    "pend": inbox_state.unanswered_filter,
    "naovistas": inbox_state.unseen_filter,
    "vistas": inbox_state.seen_unanswered_filter,
    "grupos": inbox_state.groups_filter,
    "gruposnv": inbox_state.unseen_groups_filter,
    "followup": None,  # 📞 follow-up pendente (precisa do cliente/etapas: tratado em _team_columns)
    "parados": None,  # ⏰ parado na etapa além do prazo
}


def _pending_only(query, mode: str = "pend"):
    """Mesma regra dos contadores do cabeçalho da coluna."""
    return TEAM_MODES.get(mode, inbox_state.unanswered_filter)(query).filter(Lead.archived_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS))


def _team_columns(
    db: Session, tenant: Tenant, user: User, seller_ids: list, modes: Optional[dict] = None, busca: str = "",
    limits: Optional[dict] = None, ordem: str = "recentes",
) -> list:
    """Colunas da visão da equipe. `modes` = filtro de cada coluna (ver TEAM_MODES); `busca`
    filtra todas as listas; `limits` = quantas conversas cada coluna mostra ("Ver mais")."""
    people = {p.id: p for p in team_members(db, tenant.id)}
    limits, modes = limits or {}, modes or {}
    now = datetime.datetime.utcnow()
    today = local_to_utc(to_local(now).replace(hour=0, minute=0, second=0, microsecond=0))
    stages = funnel._stages(db, tenant.id)
    fu_cond, stale_cond = followup.followup_condition(tenant, stages), followup.stale_condition(stages, tenant)
    columns = []
    for seller_id in [s for s in seller_ids if s in people][:TEAM_VIEW_MAX]:
        query, _ = _inbox_query(db, tenant, user, "", "", seller_id)
        list_query, _ = _inbox_query(db, tenant, user, busca, "", seller_id)
        mode = modes.get(seller_id, "")
        if mode == "followup":
            list_query = list_query.filter(fu_cond)
        elif mode == "parados":
            list_query = list_query.filter(stale_cond, Lead.is_group.is_(False))
        elif mode:
            list_query = _pending_only(list_query, mode)
        else:
            list_query = list_query.filter(Lead.is_group.is_(False))  # padrão: só leads; grupos no filtro 👥
        limit = limits.get(seller_id, TEAM_VIEW_PER_COLUMN)
        convs = _first_per_lead(
            list_query.options(joinedload(Conversation.lead))
            .order_by(*_inbox_order(ordem))
            .limit(limit * 2),
            limit,
        )
        open_leads = db.query(Lead).filter(
            Lead.tenant_id == tenant.id, Lead.assigned_user_id == seller_id, Lead.deleted_at.is_(None),
            Lead.archived_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS), Lead.is_group.is_(False),
        )
        waiting = open_leads.filter(response_times.awaiting_reply_sql()).count()
        unseen = inbox_state.unseen_filter(open_leads).count() if waiting else 0
        fu_count = open_leads.filter(fu_cond).count()
        stale_count = open_leads.filter(stale_cond).count()
        groups = db.query(Lead).filter(
            Lead.tenant_id == tenant.id, Lead.assigned_user_id == seller_id, Lead.deleted_at.is_(None), Lead.is_group.is_(True)
        )
        group_total = groups.count()
        group_unseen = inbox_state.unseen_groups_filter(groups).count() if group_total else 0
        today_count = query.filter(Conversation.last_message_at >= today).count()
        columns.append({
            "seller": people[seller_id], "convs": convs, "waiting": waiting, "unseen": unseen,
            "seen_waiting": waiting - unseen, "today": today_count, "mode": mode,
            "groups": group_total, "groups_unseen": group_unseen, "followups": fu_count, "stale": stale_count,
            "truncated": len(convs) >= limit and limit < INBOX_LIST_MAX, "limit": limit, "busca": busca,
        })
    # não lidas (de quem está olhando) de todas as colunas numa consulta só
    all_ids = [c.lead_id for col in columns for c in col["convs"]]
    unread, favorites = inbox_state.unread_map(db, user, all_ids), inbox_state.favorite_ids(db, user, all_ids)
    for col in columns:
        col["unread"], col["favorites"] = unread, favorites
    return columns


def _team_sig(db: Session, tenant: Tenant, user: User, seller_ids: list) -> str:
    """Uma consulta só pra todas as colunas (dá pra ter a equipe inteira aberta sem pesar)."""
    seller_ids = seller_ids[:TEAM_VIEW_MAX]
    if not seller_ids:
        return ""
    query, _ = _inbox_query(db, tenant, user, "", "", "")
    rows = dict(
        (row[0], row[1:])
        for row in query.filter(Lead.assigned_user_id.in_(seller_ids))
        .with_entities(
            Lead.assigned_user_id,
            func.count(Conversation.id),
            # mensagem nova, vendedor leu no celular, atendimento encerrado: qualquer um muda a assinatura
            func.max(Conversation.last_message_at),
            func.max(Lead.seen_at),
            func.max(Lead.settled_at),
        )
        .group_by(Lead.assigned_user_id)
    )
    def stamp(values) -> str:
        return ":".join(v.isoformat() if hasattr(v, "isoformat") else str(v or "") for v in values)
    return "|".join(f"{s}:{stamp(rows.get(s, (0,)))}" for s in seller_ids)


TEAM_PENDING_COOKIE = "inbox_equipe_pend"


def _team_pending(request: Request) -> dict:
    """Filtro de cada coluna: ?p=<vendedor>:<modo> (modo em TEAM_MODES; sem modo = "pend").
    Lembrado em cookie."""
    if "p" in request.query_params or "pset" in request.query_params:
        raw = request.query_params.getlist("p")
    else:
        raw = request.cookies.get(TEAM_PENDING_COOKIE, "").split(",")
    modes = {}
    for item in raw:
        seller, _, mode = item.partition(":")
        if seller:
            modes[seller] = mode if mode in TEAM_MODES else "pend"
    return modes


def _modes_cookie(modes: dict) -> str:
    return ",".join(f"{seller}:{mode}" for seller, mode in modes.items())


def _team_filters(request: Request) -> tuple:
    """Lupa (q) e quantas conversas cada coluna mostra (m=<vendedor>:<qtd>)."""
    qp = request.query_params
    limits = {}
    for item in qp.getlist("m"):
        seller, _, qty = item.partition(":")
        if seller:
            limits[seller] = _list_limit(qty, TEAM_VIEW_PER_COLUMN)
    return qp.get("q", "").strip()[:80], limits


def _team_selection(request: Request) -> list:
    chosen = request.query_params.getlist("v") if "v" in request.query_params else (
        [v for v in request.cookies.get(TEAM_VIEW_COOKIE, "").split(",") if v]
    )
    return list(dict.fromkeys(chosen))[:TEAM_VIEW_MAX]


@router.get("/inbox-equipe", response_class=HTMLResponse)
def team_inbox(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Admin escolhe até 4 vendedores e vê as conversas de cada um lado a lado."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin vê a visão da equipe")
    selected = _team_selection(request)
    pending = _team_pending(request)
    busca, limits = _team_filters(request)
    ordem = _order_choice(request, "equipe_ordem")
    columns = _team_columns(db, tenant, user, selected, pending, busca, limits, ordem)
    response = templates.TemplateResponse(
        request,
        "inbox_equipe.html",
        {
            "tenant": tenant,
            "user": user,
            "active_nav": "inbox",
            "people": team_members(db, tenant.id),
            "selected": selected,
            "columns": columns,
            "sig": _team_sig(db, tenant, user, selected),
            "max": TEAM_VIEW_MAX,
            "busca": busca,
            "per_column": TEAM_VIEW_PER_COLUMN,
            "ordem": ordem,
            "order_labels": ORDER_LABELS,
            "quick_replies": replies_for_js(db, tenant, user),
        },
    )
    response.set_cookie(TEAM_VIEW_COOKIE, ",".join(selected), httponly=True, samesite="lax")
    response.set_cookie(TEAM_PENDING_COOKIE, _modes_cookie(pending), httponly=True, samesite="lax")
    response.set_cookie("equipe_ordem", ordem, httponly=True, samesite="lax")
    return response


TEAM_THREAD_LAST = 80  # mensagens mostradas na coluna (a conversa inteira abre no Inbox)


@router.get("/inbox-equipe/conversa/{lead_id}")
def team_thread(
    lead_id: str,
    ms: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Conversa aberta dentro de uma coluna da visão da equipe. Com `ms` (assinatura
    que a coluna já tem) só desenha de novo se chegou/saiu mensagem. Também usada na
    tela "leads da campanha" (aí o vendedor pode abrir as conversas dos leads dele)."""
    if user.role != "admin" and not _visible_lead(db, tenant, user, lead_id):
        raise HTTPException(status_code=403)
    current = _msg_sig(db, lead_id)
    if ms and current == ms:
        return JSONResponse({"changed": False})
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead:
        raise HTTPException(status_code=404)
    inbox_state.mark_read(db, user.id, lead_id)
    all_messages = handover.visible_messages(lead, user)
    messages = all_messages[-TEAM_THREAD_LAST:]
    closed = bool(lead.stage and (lead.stage.is_won or lead.stage.is_lost))
    head = templates.get_template("_team_thread_head.html").render({
        "tenant": tenant, "lead": lead, "closed": closed, "truncated": len(all_messages) > TEAM_THREAD_LAST,
        "can_settle": not lead.is_group and bool(response_times.waiting_since(lead)),
        "transfer_people": [] if lead.is_group or not _can_transfer(user, tenant) or features.has(tenant, "passar_so_na_ficha")
        else _transfer_options(db, tenant, lead),
        "stages": [] if lead.is_group else db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id).order_by(PipelineStage.order).all(),
    })
    body = templates.get_template("_inbox_messages.html").render({"messages": messages})
    return JSONResponse({"sig": current, "head": head, "html": body})


@router.get("/inbox-equipe/atualizar")
def team_inbox_refresh(
    request: Request,
    sig: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if user.role != "admin":
        raise HTTPException(status_code=403)
    selected = _team_selection(request)
    pending = _team_pending(request)
    current = _team_sig(db, tenant, user, selected)
    if current == sig:
        return JSONResponse({"changed": False})
    busca, limits = _team_filters(request)
    ordem = _order_choice(request, "equipe_ordem")
    html = templates.get_template("_inbox_equipe_cols.html").render(
        {"columns": _team_columns(db, tenant, user, selected, pending, busca, limits, ordem), "request": request}
    )
    response = JSONResponse({"sig": current, "html": html})
    response.set_cookie(TEAM_PENDING_COOKIE, _modes_cookie(pending), httponly=True, samesite="lax")
    return response


AVATAR_TTL = 24 * 60 * 60
AVATAR_DIR = os.getenv("AVATAR_CACHE_DIR", "/tmp/crm-avatars")
_AVATAR_SLOTS = threading.BoundedSemaphore(4)  # no máximo 4 buscas no WhatsApp ao mesmo tempo
# PNG 1x1 transparente: "sem foto" (a letra inicial continua aparecendo por baixo)
_BLANK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _blank_avatar(max_age: int) -> Response:
    return Response(content=_BLANK_PNG, media_type="image/png", headers={"Cache-Control": f"private, max-age={max_age}"})


def _fresh(path: str) -> bool:
    return os.path.exists(path) and time.time() - os.path.getmtime(path) < AVATAR_TTL


@router.get("/leads/{lead_id}/avatar")
def lead_avatar(
    lead_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Foto de perfil do WhatsApp do lead, guardada em disco por 24h. Sem foto (ou
    WhatsApp ocupado) devolve uma imagem transparente: a tela mostra a inicial."""
    os.makedirs(AVATAR_DIR, exist_ok=True)
    photo, none_marker = os.path.join(AVATAR_DIR, lead_id), os.path.join(AVATAR_DIR, f"{lead_id}.none")
    if _fresh(photo):
        with open(photo, "rb") as fh:
            return Response(content=fh.read(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    if _fresh(none_marker):
        return _blank_avatar(86400)

    lead = _visible_lead(db, tenant, user, lead_id)
    conversation = lead.active_conversation if lead else None
    number = conversation.whatsapp_number if conversation else None
    if not lead or not number or not number.qr_based:
        return _blank_avatar(86400)
    instance, phone, provider, token = number.evolution_instance, lead.phone, number.provider, number.access_token
    migrating = number.migrating
    db.close()  # devolve a conexão do banco antes de ir no WhatsApp

    if not _AVATAR_SLOTS.acquire(blocking=False):
        return _blank_avatar(60)  # muita busca ao mesmo tempo: tenta de novo daqui a pouco
    try:
        content = b""
        try:
            url = (uazapi_client.profile_picture_url(token, phone) if provider == uazapi_client.PROVIDER and not migrating
                   else evolution_client.profile_picture_url(instance, phone))
            if url:
                resp = requests.get(url, timeout=6)
                content = resp.content if resp.ok else b""
        except (evolution_client.EvolutionError, requests.RequestException):
            return _blank_avatar(300)
        if not content:
            open(none_marker, "wb").close()
            return _blank_avatar(86400)
        with open(photo, "wb") as fh:
            fh.write(content)
        return Response(content=content, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    finally:
        _AVATAR_SLOTS.release()


@router.get("/media/{message_id}")
def get_media(
    message_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    message = db.get(Message, message_id)
    if not message or not message.media_id:
        raise HTTPException(status_code=404, detail="Mídia não encontrada")

    conversation = db.get(Conversation, message.conversation_id)
    if not conversation or conversation.tenant_id != tenant.id or not _visible_conversation(db, tenant, user, conversation):
        raise HTTPException(status_code=404, detail="Mídia não encontrada")

    # 1º a cópia própria (sobrevive a número bloqueado); senão busca no WhatsApp
    content, mime_type = media_store.load(message.media_stored_key)
    if content is None:
        number = db.get(WhatsAppNumber, conversation.whatsapp_number_id)
        content, mime_type = messaging.fetch_media(number, message.media_id, message.media_url)
    if content is None:
        raise HTTPException(status_code=404, detail="Mídia indisponível (expirou ou o número foi desconectado)")

    # a mídia de uma mensagem nunca muda: o navegador guarda e não baixa de novo a cada
    # atualização da conversa (antes cada mensagem nova recarregava todas as fotos)
    return Response(content=content, media_type=mime_type, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.post("/leads/{lead_id}/reply")
def reply_lead(
    lead_id: str,
    body: str = Form(...),
    ajax: str = Form(""),
    quote_id: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or not handover.visible_conversations(lead, user) or _passed_away(lead, user):  # ↪ repassado: só consulta
        return RedirectResponse(url=f"/inbox/{lead_id}", status_code=302)

    conversation = handover.ensure_sendable(db, lead, user)  # 📱 a conversa do WhatsApp de quem responde
    number = db.get(WhatsAppNumber, conversation.whatsapp_number_id)
    # ↩️ responder uma mensagem específica (só mensagem que já está no WhatsApp e é deste lead)
    quoted = db.get(Message, quote_id) if quote_id else None
    if quoted is not None:
        owner = db.get(Conversation, quoted.conversation_id)
        if owner is None or owner.lead_id != lead.id or not quoted.wa_message_id or owner not in handover.visible_conversations(lead, user):
            quoted = None
    quote = {"id": quoted.wa_message_id, "from_me": quoted.direction == "out", "text": quoted.body} if quoted else None
    ok, wa_id, secret, used = messaging.send_text_any(number, lead.phone, body, quote, human=True)  # tenta com e sem o 9º dígito
    if ok is not False and used != lead.phone:
        lead.phone = used
    if ok is None:
        # servidor lento: o WhatsApp pode ter mandado. Fica "⏳ confirmando envio" até o aviso do
        # WhatsApp chegar (aí vira enviada, sem duplicar) — nunca "não enviada" sem certeza
        message = _record_outbound(db, conversation, user, "", body, pending=True)
        if quoted is not None:
            message.quote_wa_id, message.quote_text = quoted.wa_message_id, (quoted.body or "Mensagem")[:300]
            db.commit()
        if ajax:
            return JSONResponse({"ok": True, "pending": True})
        return RedirectResponse(url=f"/inbox/{lead_id}", status_code=302)
    if ok:
        response_times.mark_outbound(lead)
    reason = "" if ok else messaging.last_error()
    message = _record_outbound(db, conversation, user, wa_id, body if ok else f"⚠️ Não enviada ({reason}): {body}", secret=secret)
    if ok is False and invalid_contact.after_failed_send(db, lead):  # 📵 número não existe: Perdido · Contato inválido
        db.commit()
    if quoted is not None and not message.quote_wa_id:
        message.quote_wa_id, message.quote_text = quoted.wa_message_id, (quoted.body or "Mensagem")[:300]
        db.commit()
    if ajax:
        return JSONResponse({"ok": ok, "error": "" if ok else reason})
    return RedirectResponse(url=f"/inbox/{lead_id}", status_code=302)


@router.post("/leads/{lead_id}/interno")
def internal_note(
    lead_id: str,
    body: str = Form(...),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🔒 Nota interna na conversa: admin orienta o vendedor (e o vendedor responde) sem nada
    ir pro WhatsApp. Quem precisa ver recebe a conversa como "não lida"."""
    lead = _visible_lead(db, tenant, user, lead_id)
    text = body.strip()
    if lead is None or not text:
        return JSONResponse({"ok": False, "error": "conversa não encontrada"}, status_code=404)
    conversation = lead.active_conversation
    if conversation is None:
        return JSONResponse({"ok": False, "error": "esse lead ainda não tem conversa"}, status_code=400)
    db.add(Message(conversation_id=conversation.id, direction="internal", sender_user_id=user.id, body=text[:4000]))
    # avisa: o vendedor do lead (se quem escreveu foi outra pessoa) e quem já participou da conversa interna
    notify = {lead.assigned_user_id} if lead.assigned_user_id else set()
    notify |= {uid for (uid,) in db.query(Message.sender_user_id).filter(
        Message.conversation_id == conversation.id, Message.direction == "internal", Message.sender_user_id.isnot(None)
    ).distinct()}
    notify.discard(user.id)
    db.commit()
    for uid in notify:
        inbox_state.mark_unread(db, uid, lead.id)
    return JSONResponse({"ok": True})


_NAV_UNREAD_CACHE: dict = {}
NAV_UNREAD_TTL = 10  # segundos: cada página e o aviso a cada 20 s não recontam o Inbox inteiro toda hora


def nav_unread(db: Session, tenant: Tenant, user: User) -> dict:
    """🔴 Número no menu: conversas com mensagem não lida que ESTA pessoa vê no Inbox (sem grupos), e as do
    📸 Instagram (recurso "instagram_separado"). Mesma regra da aba "Não lidas" do Inbox."""
    key = (tenant.id, user.id)
    hit = _NAV_UNREAD_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < NAV_UNREAD_TTL:
        return hit[1]
    out = {}
    for name, tipo in (("inbox", "semgrupos"), ("insta", inbox_state.INSTA_TAG)):
        if name == "insta" and not features.has(tenant, "instagram_separado"):
            continue
        q, _ = _inbox_query(db, tenant, user, "", "", "", tipo, "naolidas")
        out[name] = q.with_entities(func.count(func.distinct(Conversation.lead_id))).scalar() or 0
    if len(_NAV_UNREAD_CACHE) > 2000:
        _NAV_UNREAD_CACHE.clear()
    _NAV_UNREAD_CACHE[key] = (time.monotonic(), out)
    return out


@router.get("/nav-contadores")
def nav_counters(
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🔴 Números do menu (Inbox / 📸 Instagram), pro navegador atualizar sem recarregar a página."""
    return JSONResponse(nav_unread(db, tenant, user))


@router.get("/notificacoes")
def my_notifications(
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🔔 As notificações novas desta pessoa (o navegador pergunta a cada ~20 s)."""
    return JSONResponse(notify.pop(db, user.id))


@router.post("/me/rodizio")
def toggle_my_rotation(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Vendedor entra/sai do rodízio sozinho (botão "No rodízio / Fora do rodízio" na barra de cima)."""
    if user.role == "agent" and not user.read_only:
        user.accepting_leads = not user.accepting_leads
        db.commit()
    back = request.headers.get("referer") or "/inbox"
    return RedirectResponse(url=back, status_code=302)


@router.get("/recados", response_class=HTMLResponse)
def recados_page(
    request: Request,
    lead: str = "",
    arquivados: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """💬 Recados: conversa interna admin x vendedor, um recado por lead. Abertos (os que esperam
    resposta ficam marcados) e Arquivados (resolvidos, com o histórico)."""
    threads = comments.threads_for(db, user, archived=bool(arquivados))
    selected = _visible_lead(db, tenant, user, lead) if lead else None
    if selected is None and threads:
        selected = threads[0]["lead"]
    return templates.TemplateResponse(request, "recados.html", {
        "tenant": tenant, "user": user, "active_nav": "recados", "threads": threads, "arquivados": bool(arquivados),
        "selected": selected, "thread": comments.thread(db, selected) if selected else [],
        "open_count": len(comments.threads_for(db, user)) if arquivados else len(threads),
    })


@router.get("/tarefas", response_class=HTMLResponse)
def tasks_page(
    request: Request,
    minhas: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✅ Tarefas (recurso "tarefas"): atrasadas, de hoje, próximas e as últimas feitas."""
    from app.services import tasks

    if not features.has(tenant, "tarefas"):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(request, "tarefas.html", {
        "tenant": tenant, "user": user, "active_nav": "tarefas",
        "b": tasks.buckets(db, tenant, user, only_mine=bool(minhas)), "minhas": bool(minhas),
        "when_label": tasks.when_label,
    })


@router.post("/leads/{lead_id}/empresa")
def lead_company(
    lead_id: str,
    acao: str = Form(""),
    principal: str = Form(""),
    principal_busca: str = Form(""),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🏢 Juntar este contato ao card de outra pessoa da mesma empresa, ou separar (recurso "empresas")."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or user.read_only or not companies.enabled(tenant):
        raise HTTPException(status_code=404)
    back = voltar if voltar.startswith(("/inbox/", "/leads/")) else f"/leads/{lead_id}"
    if acao == "separar":
        companies.split(lead)
        db.commit()
        return RedirectResponse(url=back, status_code=302)
    main = None
    if principal:
        main = db.query(Lead).filter(Lead.id == principal, Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None)).first()
    if main is None and principal_busca.strip():  # digitou sem escolher da lista: pela empresa, se só uma bater
        name = principal_busca.split(" — ")[0].strip()
        found = [c for c in companies.choices(db, tenant.id, lead.id) if c.company.lower() == name.lower()]
        main = found[0] if len(found) == 1 else None
    if main is None or not companies.join(db, lead, main):
        sep = "&" if "?" in back else "?"
        return RedirectResponse(url=f"{back}{sep}erro=" + quote("Escolha o card da empresa na lista."), status_code=303)
    db.commit()
    return RedirectResponse(url=back, status_code=302)


@router.post("/leads/{lead_id}/tarefas")
def create_task(
    lead_id: str,
    titulo: str = Form(""),
    dia: str = Form(""),
    hora: str = Form(""),
    para: str = Form(""),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✅ Nova tarefa do lead: o que fazer, dia (padrão amanhã), hora opcional e de quem é."""
    from app.models import LeadTask
    from app.services import tasks

    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or user.read_only or not features.has(tenant, "tarefas"):
        raise HTTPException(status_code=404)
    try:
        day = datetime.date.fromisoformat(dia) if dia else tasks.today() + datetime.timedelta(days=1)
    except ValueError:
        day = tasks.today() + datetime.timedelta(days=1)
    hora = hora if re.fullmatch(r"\d{2}:\d{2}", hora or "") else ""
    owner = lead.assigned_user_id or user.id
    if para and user.role == "admin" and any(p.id == para for p in team_members(db, tenant.id, only_active=True)):
        owner = para
    title = titulo.strip()[:255] or "Fazer follow-up"
    db.add(LeadTask(tenant_id=tenant.id, lead_id=lead.id, user_id=owner, created_by_id=user.id, title=title,
                    due_date=day, due_time=hora))
    _add_note(db, lead, f"✅ {user.name} criou a tarefa “{title}” pra {day.strftime('%d/%m')}" + (f" às {hora}" if hora else ""))
    db.commit()
    back = voltar if voltar.startswith(("/inbox/", "/leads/", "/tarefas")) else f"/leads/{lead_id}"
    return RedirectResponse(url=back, status_code=302)


@router.post("/tarefas/{task_id}/{acao}")
def task_action(
    task_id: str,
    acao: str,
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✅ Marcar como feita / desfazer / excluir (quem é dono da tarefa ou admin)."""
    from app.models import LeadTask

    task = db.query(LeadTask).filter(LeadTask.id == task_id, LeadTask.tenant_id == tenant.id).first()
    if task is None or user.read_only or (user.role != "admin" and task.user_id != user.id):
        raise HTTPException(status_code=404)
    if acao == "feita":
        task.done_at = datetime.datetime.utcnow()
        _add_note(db, task.lead, f"✅ {user.name} concluiu a tarefa “{task.title}”")
    elif acao == "reabrir":
        task.done_at = None
    elif acao == "excluir":
        db.delete(task)
    db.commit()
    return RedirectResponse(url=voltar if voltar.startswith("/") else "/tarefas", status_code=302)


@router.get("/agendamentos", response_class=HTMLResponse)
def agenda_page(
    request: Request,
    aba: str = "proximos",
    vendedor: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📅 Agendamentos (recurso "agendamentos"): próximos por dia, a confirmar (passou da hora, até 6h),
    atrasados (6h+ sem ninguém marcar se o cliente veio) e concluídos."""
    from app.models import Appointment
    from app.services import agenda

    if not features.has(tenant, agenda.FEATURE):
        raise HTTPException(status_code=404, detail="Agendamentos não está ligado neste CRM")
    now = datetime.datetime.utcnow()
    query = agenda.visible(db, tenant, user)
    if user.role == "admin" and vendedor:
        query = query.filter(Appointment.user_id == vendedor)
    open_rows = query.filter(Appointment.status == "agendado").order_by(Appointment.at).all()
    groups = {"proximos": [], "a_confirmar": [], "atrasado": []}
    for appt in open_rows:
        groups["proximos" if agenda.state(appt, now) == "agendado" else agenda.state(appt, now)].append(appt)
    done = (query.filter(Appointment.status.in_(("veio", "nao_veio", "cancelado")), Appointment.at >= now - datetime.timedelta(days=60))
            .order_by(Appointment.at.desc()).limit(200).all()) if aba == "concluidos" else []
    today = to_local(now).date()
    days = []
    for appt in groups["proximos"]:
        day = to_local(appt.at).date()
        if not days or days[-1][0] != day:
            days.append((day, []))
        days[-1][1].append(appt)
    return templates.TemplateResponse(request, "agendamentos.html", {
        "tenant": tenant, "user": user, "active_nav": "agenda", "aba": aba, "vendedor": vendedor,
        "groups": groups, "days": [(agenda.day_title(d, today), items) for d, items in days], "done": done,
        "sellers": team_members(db, tenant.id, only_active=True) if user.role == "admin" else [],
        "agenda": agenda, "now": now, "texts": agenda.texts(tenant),
    })


@router.post("/leads/{lead_id}/agendar")
def schedule_visit(
    lead_id: str,
    data: str = Form(...),
    hora: str = Form(...),
    carro: str = Form(""),
    pagamento: str = Form(""),
    confirmar: str = Form(""),
    texto_confirmacao: str = Form(""),
    lembrete: str = Form(""),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """📅 Agenda (ou remarca) a visita do lead: vai pra Agendamento e, se marcado, a confirmação sai pro cliente."""
    from app.models import Appointment
    from app.services import agenda

    if not features.has(tenant, agenda.FEATURE):
        raise HTTPException(status_code=404, detail="Agendamentos não está ligado neste CRM")
    lead = _lead_for_action(db, tenant, user, lead_id)
    back = voltar if voltar.startswith("/") else f"/inbox/{lead.id}"
    when = agenda.parse_when(data, hora)
    if when is None:
        return RedirectResponse(url=back.split("?")[0] + "?erro=" + quote("Preencha a data e o horário da visita."), status_code=302)
    appt = agenda.active_for(db, lead.id)
    moved = appt is not None and appt.at != when
    before = agenda.when_label(appt) if appt is not None else ""
    if appt is None:
        appt = Appointment(tenant_id=tenant.id, lead_id=lead.id, created_by_user_id=user.id)
        db.add(appt)
    appt.at, appt.car, appt.payment = when, carro.strip()[:200], pagamento.strip()[:120]
    appt.user_id = lead.assigned_user_id or user.id
    # lembrete só faz sentido se a visita está mais longe que a antecedência (senão sairia junto da confirmação)
    appt.reminder = bool(lembrete) and when - datetime.datetime.utcnow() > datetime.timedelta(hours=tenant.agenda_reminder_hours or 0)
    if moved:
        appt.alerted_at = appt.reminder_sent_at = None  # horário novo: avisa e lembra de novo
    target = funnel.negotiation_stage(funnel._stages(db, tenant.id))
    if target is not None and lead.stage and not (lead.stage.is_won or lead.stage.is_lost) and lead.stage_id != target.id:
        funnel.set_stage(lead, target)
    db.flush()
    db.refresh(appt)
    _add_note(db, lead, (f"📆 Visita remarcada de {before} para {agenda.when_label(appt)}" if moved else f"📅 Visita agendada para {agenda.when_label(appt)}")
              + (f" ({appt.car})" if appt.car else "") + f" · por {user.name}")
    db.commit()
    if confirmar:
        text = agenda.compose(texto_confirmacao.replace("\r\n", "\n").strip() or agenda.texts(tenant)["confirm"], tenant, appt, lead)
        if agenda.send(db, tenant, lead, appt, text, "Confirmação da visita"):
            appt.confirm_sent_at = datetime.datetime.utcnow()
        db.commit()
    return RedirectResponse(url=back, status_code=302)


@router.post("/agendamentos/{appt_id}/status")
def agenda_status(
    appt_id: str,
    acao: str = Form(...),
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✅ Veio / ❌ Não veio / cancelar."""
    from app.models import Appointment
    from app.services import agenda

    appt = agenda.visible(db, tenant, user).filter(Appointment.id == appt_id).first()
    if appt is None or acao not in ("veio", "nao_veio", "cancelado"):
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    appt.status, appt.done_at = acao, datetime.datetime.utcnow()
    _add_note(db, appt.lead, f"📅 Visita de {agenda.when_label(appt)}: {agenda.DONE_LABEL[acao]} · marcado por {user.name}")
    if acao in ("veio", "nao_veio") and features.has(tenant, "tarefa_pos_visita") and features.has(tenant, "tarefas"):
        # 📅➜✅ não deixar o cliente esfriar depois da visita (ou da visita que furou)
        from app.models import LeadTask
        from app.services import tasks

        title = "Follow-up da visita (veio na loja)" if acao == "veio" else "Chamar o cliente pra remarcar a visita"
        day = tasks.today() + datetime.timedelta(days=1 if acao == "veio" else 0)
        owner = appt.user_id or appt.lead.assigned_user_id or user.id
        db.add(LeadTask(tenant_id=tenant.id, lead_id=appt.lead_id, user_id=owner, created_by_id=user.id, title=title, due_date=day))
        _add_note(db, appt.lead, f"✅ Tarefa criada sozinha: “{title}” pra {day.strftime('%d/%m')}")
    db.commit()
    return RedirectResponse(url=voltar if voltar.startswith("/") else "/agendamentos", status_code=302)


@router.post("/leads/{lead_id}/comentarios")
def add_comment(
    lead_id: str,
    body: str = Form(...),
    parent_id: str = Form(""),
    voltar: str = Form(""),
    ajax: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """💬 Comentário da equipe no lead (ou resposta a um): só no CRM, não vai pro WhatsApp."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if lead is None:
        return JSONResponse({"ok": False, "error": "lead não encontrado"}, status_code=404)
    comment = comments.add(db, lead, user, body, parent_id)
    if ajax:
        return JSONResponse({"ok": comment is not None, "error": "" if comment else "escreva o comentário"})
    return RedirectResponse(url=(voltar if voltar.startswith("/") else f"/inbox/{lead_id}") + "#comentarios", status_code=302)


@router.post("/leads/{lead_id}/comentarios/{comment_id}/feito")
def comment_done(
    lead_id: str,
    comment_id: str,
    feito: str = Form("1"),
    voltar: str = Form(""),
    ajax: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✓ Marca o comentário como feito (ou reabre, com feito=0)."""
    lead = _visible_lead(db, tenant, user, lead_id)
    ok = lead is not None and comments.set_done(db, lead, comment_id, user, feito == "1")
    if ajax:
        return JSONResponse({"ok": ok})
    return RedirectResponse(url=(voltar if voltar.startswith("/") else f"/inbox/{lead_id}") + "#comentarios", status_code=302)


EDIT_WINDOW = datetime.timedelta(minutes=15)  # o WhatsApp só deixa editar até 15 min depois


@router.post("/mensagens/{message_id}/editar")
def edit_message(
    message_id: str,
    body: str = Form(...),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """✏️ Edita uma mensagem de texto nossa: muda no WhatsApp do cliente e no CRM."""
    message = db.get(Message, message_id)
    conversation = db.get(Conversation, message.conversation_id) if message else None
    lead = _visible_conversation(db, tenant, user, conversation)
    text = body.strip()
    if lead is None or message.direction != "out" or message.media_type or not message.wa_message_id:
        return JSONResponse({"ok": False, "error": "Só dá pra editar mensagem de texto enviada"}, status_code=400)
    if not text:
        return JSONResponse({"ok": False, "error": "A mensagem não pode ficar vazia"}, status_code=400)
    if datetime.datetime.utcnow() - message.created_at > EDIT_WINDOW:
        return JSONResponse({"ok": False, "error": "O WhatsApp só deixa editar até 15 minutos depois do envio"}, status_code=400)
    number = db.get(WhatsAppNumber, conversation.whatsapp_number_id)
    if number is None or not number.qr_based:
        return JSONResponse({"ok": False, "error": "Este número não permite editar"}, status_code=400)
    try:
        if number.provider == uazapi_client.PROVIDER and not number.migrating:
            uazapi_client.edit_text(number.access_token, message.wa_message_id, text)
        else:
            evolution_client.edit_text(number.evolution_instance, message.wa_message_id, text)
    except (evolution_client.EvolutionError, uazapi_client.UazapiError) as exc:
        logger.warning("editar mensagem: %s", exc)
        return JSONResponse({"ok": False, "error": "O WhatsApp não aceitou a edição"}, status_code=502)
    message.body = text
    message.edited_at = datetime.datetime.utcnow()
    if conversation.last_preview and message.created_at >= (conversation.last_message_at or message.created_at):
        conversation.last_preview = text[:200]
    db.commit()
    return JSONResponse({"ok": True})


@router.post("/mensagens/{message_id}/reenviar")
def resend_message(
    message_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🔄 Reenviar uma mensagem de texto que ficou "⚠️ Não enviada": manda de novo e, dando certo,
    a mesma mensagem vira enviada (sem duplicar na conversa)."""
    message = db.get(Message, message_id)
    conversation = db.get(Conversation, message.conversation_id) if message else None
    lead = _visible_conversation(db, tenant, user, conversation)
    if lead is None or message.direction != "out" or message.wa_message_id or message.media_type or not message.body.startswith("⚠️"):
        return JSONResponse({"ok": False, "error": "Essa mensagem não pode ser reenviada"}, status_code=400)
    # 1º confere no WhatsApp se ela não saiu mesmo (às vezes o aviso de erro veio mas a mensagem foi)
    if messaging.verify_sent(db, message):
        db.commit()
        return JSONResponse({"ok": True, "already": True})
    ok = resend_failed(db, lead, message)
    if ok == "sem_whatsapp":
        return JSONResponse({"ok": False, "error": "conversa sem WhatsApp"}, status_code=400)
    db.commit()
    return JSONResponse({"ok": ok is not False, "pending": ok is None, "error": "" if ok is not False else messaging.last_error()})


def resend_failed(db: Session, lead: Lead, message: Message):
    """Manda de novo uma "⚠️ Não enviada" de texto (botão 🔄 e reenvio automático). Sem commit.
    Devolve True (saiu), None (⏳ confirmando), False (falhou de novo) ou "sem_whatsapp"."""
    text = messaging.strip_failed(message.body)
    number = db.get(WhatsAppNumber, lead.active_conversation.whatsapp_number_id) if lead.active_conversation else None
    if number is None or not text.strip():
        return "sem_whatsapp"
    ok, wa_id, secret, used = messaging.send_text_any(number, lead.phone, text)  # tenta com e sem o 9º dígito
    if ok is not False and used != lead.phone:
        lead.phone = used
    if ok is None:  # servidor lento de novo: fica "⏳ confirmando envio"
        message.body, message.ack = text, messaging.UNCONFIRMED
    elif ok:
        message.body, message.wa_message_id, message.secret, message.ack = text, wa_id, secret, 1
        message.created_at = datetime.datetime.utcnow()  # vai pro fim da conversa, na hora em que saiu
        response_times.mark_outbound(lead)
        funnel.on_message(db, lead, outbound=True)
        followup.on_outbound_text(db, lead, text)
        suggestions.on_message(lead, text, outbound=True)
        triggers.on_outbound(db, lead, text)  # 💬 mensagem-gatilho
    else:
        message.body = f"⚠️ Não enviada ({messaging.last_error()}): {text}"
        invalid_contact.after_failed_send(db, lead)  # 📵 número não existe: Perdido · Contato inválido
    return ok


DELETE_WINDOW = datetime.timedelta(hours=48)  # o WhatsApp deixa "apagar pra todos" por ~2 dias


@router.post("/mensagens/{message_id}/apagar")
def delete_message(
    message_id: str,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🗑️ Apaga uma mensagem nossa pra todos (some do WhatsApp do cliente). A que nem chegou a
    sair ("⚠️ Não enviada") só some do CRM."""
    message = db.get(Message, message_id)
    conversation = db.get(Conversation, message.conversation_id) if message else None
    lead = _visible_conversation(db, tenant, user, conversation)
    if lead is None or message.direction != "out" or message.body.startswith("🚫"):
        return JSONResponse({"ok": False, "error": "Só dá pra apagar mensagem enviada pelo time"}, status_code=400)
    if not message.wa_message_id:
        db.delete(message)
        db.commit()
        return JSONResponse({"ok": True})
    if datetime.datetime.utcnow() - message.created_at > DELETE_WINDOW:
        return JSONResponse({"ok": False, "error": "O WhatsApp só deixa apagar pra todos até 2 dias depois do envio"}, status_code=400)
    number = db.get(WhatsAppNumber, conversation.whatsapp_number_id)
    if number is None or not number.qr_based:
        return JSONResponse({"ok": False, "error": "Este número não permite apagar"}, status_code=400)
    try:
        if number.provider == uazapi_client.PROVIDER and not number.migrating:
            uazapi_client.delete_for_everyone(number.access_token, message.wa_message_id)
        else:
            evolution_client.delete_for_everyone(number.evolution_instance, message.wa_message_id)
    except (evolution_client.EvolutionError, uazapi_client.UazapiError) as exc:
        logger.warning("apagar mensagem: %s", exc)
        return JSONResponse({"ok": False, "error": "O WhatsApp não aceitou apagar"}, status_code=502)
    message.body = f"🚫 Mensagem apagada no WhatsApp: {message.body}"  # mesmo formato do apagado pelo celular
    db.commit()
    return JSONResponse({"ok": True})


@router.post("/leads/{lead_id}/switch-number")
def switch_number(
    lead_id: str,
    whatsapp_number_id: str = Form(...),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Continuar a conversa por outro número (ex: o número do vendedor caiu ou
    foi bloqueado). O histórico continua o mesmo; só as próximas mensagens
    saem pelo número escolhido. Só admin."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin troca o WhatsApp de envio")
    lead = _visible_lead(db, tenant, user, lead_id)
    number = db.get(WhatsAppNumber, whatsapp_number_id)
    if not lead or not number or number.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Lead ou número não encontrado")

    conversation = (
        db.query(Conversation)
        .filter(Conversation.lead_id == lead.id, Conversation.whatsapp_number_id == number.id)
        .first()
    )
    if not conversation:
        conversation = Conversation(
            tenant_id=tenant.id,
            lead_id=lead.id,
            whatsapp_number_id=number.id,
            assigned_user_id=lead.assigned_user_id,
        )
    conversation.last_message_at = datetime.datetime.utcnow()  # vira a conversa ativa
    db.add(conversation)
    db.commit()
    return RedirectResponse(url=f"/inbox/{lead_id}", status_code=302)


@router.post("/leads/{lead_id}/reply-media")
def reply_lead_media(
    lead_id: str,
    file: UploadFile,
    background: BackgroundTasks,
    caption: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Envia foto/vídeo/documento pro lead. Chamado via fetch() do Inbox (não
    é um form comum) pra dar pra mostrar 'enviando...' sem recarregar a
    página até a resposta da Meta confirmar."""
    lead = _visible_lead(db, tenant, user, lead_id)
    if not lead or not handover.visible_conversations(lead, user) or _passed_away(lead, user):  # ↪ repassado: só consulta
        return JSONResponse({"ok": False, "error": "conversa não encontrada"}, status_code=404)

    content = file.file.read()
    max_bytes = 16 * 1024 * 1024  # limite da própria Cloud API pra imagem/doc (vídeo é maior, mas fica um teto seguro)
    if len(content) > max_bytes:
        return JSONResponse({"ok": False, "error": "arquivo maior que 16MB"}, status_code=400)

    conversation = handover.ensure_sendable(db, lead, user)  # 📱 a conversa do WhatsApp de quem responde
    number = db.get(WhatsAppNumber, conversation.whatsapp_number_id)
    mime_type = file.content_type or "application/octet-stream"
    media_kind = media_kind_for_mime(mime_type)

    ok, wa_id, media_id, error, secret = messaging.send_media(
        number, lead.phone, content, file.filename or "arquivo", mime_type, media_kind, caption
    )
    if ok is None:  # servidor lento: fica "⏳ confirmando envio" até o WhatsApp avisar (sem duplicar)
        placeholder = {"image": "📷 Imagem", "video": "🎥 Vídeo", "audio": "🎤 Áudio", "document": "📄 Documento"}[media_kind]
        message = _record_outbound(db, conversation, user, "", f"{placeholder}{' — ' + caption if caption else ''}",
                                   "", media_kind, pending=True)
        background.add_task(media_store.store_sent_copy, message.id, content, mime_type)
        return JSONResponse({"ok": True, "pending": True})
    if not ok:
        return JSONResponse({"ok": False, "error": error}, status_code=502)
    response_times.mark_outbound(lead)

    placeholder = {"image": "📷 Imagem", "video": "🎥 Vídeo", "audio": "🎤 Áudio", "document": "📄 Documento"}[media_kind]
    message = _record_outbound(
        db,
        conversation,
        user,
        wa_id,
        f"{placeholder}{' — ' + caption if caption else ''}",
        media_id,
        media_kind,
        secret=secret,
    )
    background.add_task(media_store.store_sent_copy, message.id, content, mime_type)
    return JSONResponse({"ok": True})


def _record_outbound(
    db: Session,
    conversation: Conversation,
    user: User,
    wa_id: str,
    body: str,
    media_id: str = "",
    media_type: str = "",
    secret: str = "",
    pending: bool = False,
) -> Message:
    # no Evolution o webhook "fromMe" dessa mesma mensagem pode chegar antes
    # deste commit; aí ela já está salva e só marcamos quem enviou
    lead = db.get(Lead, conversation.lead_id)
    if lead is not None:
        ownership.flush_pending(db, lead, conversation)  # troca de vendedor de antes da conversa vira nota
    if lead is not None and wa_id:  # enviada de verdade (não conta "⚠️ Não enviada")
        funnel.on_message(db, lead, outbound=True)  # time falou: vai pra "Em atendimento"
        followup.on_outbound_text(db, lead, body)  # mandou preço: vai pra "Negociando"
        suggestions.on_message(lead, body, outbound=True)  # 💡 "temos sim", "não temos", "pedido confirmado"...
        triggers.on_outbound(db, lead, body)  # 💬 mensagem-gatilho
        autostage.refund_if_asked(db, lead, body, outbound=True)  # "estorno feito": a venda vira Perdido
    existing = db.query(Message).filter(Message.wa_message_id == wa_id).first() if wa_id else None
    message = existing or Message(conversation_id=conversation.id, direction="out", wa_message_id=wa_id)
    message.sender_user_id = user.id
    message.body = body
    message.media_id = media_id or message.media_id
    message.media_type = media_type or message.media_type
    message.secret = secret or message.secret
    if wa_id and not message.ack:
        message.ack = 1  # enviada ✓ (entregue/lida chegam depois pelo webhook)
    if pending and not wa_id:
        message.ack = messaging.UNCONFIRMED  # ⏳ confirmando envio (ver inbound.record_outbound_from_phone)
    conversation.last_message_at = datetime.datetime.utcnow()
    conversation.last_preview = body[:200]
    db.add(message)
    db.add(conversation)
    db.commit()
    return message


DATE_RANGE_LABELS = [
    ("all", "Todos"),
    ("today", "Hoje"),
    ("7d", "7 dias"),
    ("30d", "30 dias"),
    ("month", "Este mês"),
    ("custom", "Personalizado"),
]


def _range_from(now: datetime.datetime, date_range: str) -> Optional[datetime.datetime]:
    """`now` em UTC; "Hoje"/"Este mês" começam à meia-noite de Brasília."""
    local_now = to_local(now)
    if date_range == "today":
        return local_to_utc(local_now.replace(hour=0, minute=0, second=0, microsecond=0))
    if date_range == "7d":
        return now - datetime.timedelta(days=7)
    if date_range == "30d":
        return now - datetime.timedelta(days=30)
    if date_range == "month":
        return local_to_utc(local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0))
    return None


def _parse_date(value: str) -> Optional[datetime.date]:
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None


@router.post("/dashboard/criativos/atualizar")
def creatives_refresh(
    voltar: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """🔄 Busca agora as imagens e links dos anúncios no Meta (em segundo plano, leva ~1 minuto)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    started = meta_spend.refresh_creatives_now(tenant.id)
    back = voltar if voltar.startswith("/dashboard") else "/dashboard?aba=criativos"
    return RedirectResponse(url=back + ("&" if "?" in back else "?") + ("cr=buscando" if started else "cr=ja"), status_code=302)


def _creative_cards(db, tenant_id: str, traffic_data: Optional[dict]) -> list:
    """🎨 Um card por criativo (anúncios com o mesmo nome somados, como no 📣 Tráfego) com a imagem e o
    link do anúncio do Meta (AdCreative) e os números do período: gasto, cliques, leads, vendas..."""
    from app.models import AdCreative

    if not traffic_data:
        return []
    by_ad = {c.ad_id: c for c in db.query(AdCreative).filter(AdCreative.tenant_id == tenant_id)}
    cards = []
    for group in traffic_data.get("ads") or []:
        if not group["spend"] and not group["leads"]:
            continue
        ad_ids = [p["a_key"][3:] for p in group["children"] if (p.get("a_key") or "").startswith("id:")]
        creative = next((by_ad[a] for a in ad_ids if a in by_ad and by_ad[a].image_url), None) or \
            next((by_ad[a] for a in ad_ids if a in by_ad), None)
        cards.append({**group, "creative": creative, "places_count": len(group["children"])})
    return cards


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_view(
    request: Request,
    card: str = "all",
    stage_filter: str = "",
    platform_filter: str = "",
    q: str = "",
    date_range: str = "30d",
    date_from: str = "",
    date_to: str = "",
    seller: str = "",
    n: int = 20,
    aba: str = "comercial",
    canal: str = "",
    frente: str = "",
    visao: str = "",
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    if aba == "integracoes":  # as integrações agora ficam em ⚙ Configurações
        extra = "&capi=" + quote(request.query_params.get("capi", "")) if request.query_params.get("capi") else ""
        return RedirectResponse(url="/configuracoes?aba=integracoes" + extra, status_code=302)
    sellers = team_members(db, tenant.id)
    stages = db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id).order_by(PipelineStage.order).all()
    is_admin = user.role == "admin"
    if not is_admin:
        seller = ""  # vendedor vê os números gerais da equipe + os dele (nunca os de outro vendedor)
    # abas: Comercial (padrão) · Tráfego · Clientes. Vendedor só vê a Comercial.
    if aba not in ("comercial", "trafego", "criativos", "clientes", "integracoes", "mql") or not is_admin:
        aba = "comercial"
    if aba == "mql" and not (features.has(tenant, "dash_mql") and lead_profile.config(tenant)):
        aba = "comercial"

    now = datetime.datetime.utcnow()
    range_to: Optional[datetime.datetime] = None
    if date_range == "custom":
        parsed_from = _parse_date(date_from)
        parsed_to = _parse_date(date_to)
        range_from = local_to_utc(datetime.datetime.combine(parsed_from, datetime.time.min)) if parsed_from else None
        range_to = local_to_utc(datetime.datetime.combine(parsed_to, datetime.time.max)) if parsed_to else None
    else:
        range_from = _range_from(now, date_range)

    leads_query = db.query(Lead).filter(
        Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS), Lead.is_group.is_(False),
        companies.not_joined(tenant),  # 🏢 contato juntado ao card da empresa não conta de novo
    )
    if range_from:
        leads_query = leads_query.filter(Lead.created_at >= range_from)
    if range_to:
        leads_query = leads_query.filter(Lead.created_at <= range_to)
    # só Comercial e Tráfego mostram números dos leads: Clientes e Integrações não carregam os
    # milhares de leads do período. E as conversas não vêm junto (era metade do tempo da tela):
    # pra saber "tem conversa?" basta a lista de ids, numa consulta só
    needs_leads = aba in ("comercial", "trafego", "criativos", "mql")
    all_period_leads = leads_query.options(
        selectinload(Lead.attribution), joinedload(Lead.assigned_user), joinedload(Lead.stage)).all() if needs_leads else []
    canal = canal if canal in {k for k, _ in channels.options(tenant)} else ""
    if canal:  # 📝 conv-form / 💬 conv-wpp / Meta / Google / sem anúncio (etiqueta no nome da campanha)
        by_ad = channels.campaign_by_ad(db, tenant.id)
        all_period_leads = [lead for lead in all_period_leads if channels.lead_matches(lead, canal, by_ad)]
    frentes_on = features.has(tenant, "frentes")
    from app.services import access as _acc

    # 👀 duas visões do tráfego (clínica): simples (doutora) e completa (agência). A doutora só abre a simples.
    visao_sel = ""
    if frentes_on and aba == "trafego":
        visao_sel = "cliente" if _acc.profile_of(user) == "dona" else (visao if visao in ("cliente", "trafego") else "trafego")
    frente = frente if frentes_on and frente in ficha_clinica.fronts(tenant) else ""
    if frente:  # 🎯 filtro por frente (clínica): vale pro Comercial e pro Tráfego
        all_period_leads = [lead for lead in all_period_leads if lead.front == frente]
    leads = [lead for lead in all_period_leads if lead.assigned_user_id == seller] if seller else all_period_leads
    with_chat = {lead_id for (lead_id,) in db.query(Conversation.lead_id).filter(Conversation.tenant_id == tenant.id).distinct()} \
        if aba == "comercial" else set()

    last_24h = now - datetime.timedelta(hours=24)

    won_stage_ids = {s.id for s in stages if s.is_won}
    lost_stage_ids = {s.id for s in stages if s.is_lost}
    won_leads = [lead for lead in leads if lead.stage_id in won_stage_ids]

    def is_no_contact_24h(lead: Lead) -> bool:
        return (
            lead.stage_id not in won_stage_ids
            and lead.stage_id not in lost_stage_ids
            and lead.id not in with_chat
            and lead.created_at < last_24h
        )

    # 💰 Vendas fechadas no período: a receita REAL do período (pela data em que a venda fechou, inclusive
    # de lead que entrou antes), separada por origem. Os outros números da aba contam os leads que
    # ENTRARAM no período; o 🔁 Clientes também conta pela data da venda (bate com este total)
    sales_box = None
    if aba == "comercial":
        closed_when = func.coalesce(Lead.closed_at, Lead.updated_at, Lead.created_at)
        sales_q = db.query(Lead).filter(
            Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None), Lead.tag.notin_(NOT_SALES_TAGS),
            Lead.is_group.is_(False), companies.not_joined(tenant), Lead.stage_id.in_([s.id for s in stages if s.is_won] or [""]),
        ).options(selectinload(Lead.attribution))
        if range_from:
            sales_q = sales_q.filter(closed_when >= range_from)
        if range_to:
            sales_q = sales_q.filter(closed_when <= range_to)
        if seller:
            sales_q = sales_q.filter(Lead.assigned_user_id == seller)
        sales = sales_q.all()
        if canal:
            by_ad_sales = channels.campaign_by_ad(db, tenant.id)
            sales = [lead for lead in sales if channels.lead_matches(lead, canal, by_ad_sales)]
        sales_total = sum(lead.deal_value or 0 for lead in sales)
        sales_groups: dict = {}
        for lead in sales:
            key = resolve_platform(lead.attribution)
            row = sales_groups.setdefault(key, {"key": key, "label": PLATFORM_LABEL[key], "count": 0, "revenue": 0.0})
            row["count"] += 1
            row["revenue"] += lead.deal_value or 0
        for row in sales_groups.values():
            row["pct"] = round(100 * row["revenue"] / sales_total, 1) if sales_total else 0
            row["paid"] = row["key"] in ("meta", "google", "bing", "tiktok")
        sales_box = {
            "count": len(sales), "revenue": sales_total,
            "rows": sorted(sales_groups.values(), key=lambda r: (r["revenue"], r["count"]), reverse=True),
            "paid_count": sum(r["count"] for r in sales_groups.values() if r["paid"]),
            "paid_revenue": sum(r["revenue"] for r in sales_groups.values() if r["paid"]),
            "older": sum(1 for lead in sales if range_from and lead.created_at < range_from),
        }

    # 💬 novas conversas por dia (qualquer canal): cliente que mandou mensagem sem ter mandado nos 3 dias antes
    new_convs = new_conversations.daily(db, tenant.id, range_from, range_to, seller) if aba == "comercial" else None

    # ---- KPIs fixos (sempre sobre a base inteira do tenant) ----
    total_leads = len(leads)
    new_24h = sum(1 for lead in leads if lead.created_at >= last_24h)
    open_no_contact_24h = sum(1 for lead in leads if is_no_contact_24h(lead))
    revenue = sum(lead.deal_value or 0 for lead in won_leads)

    creative_counts: dict[str, int] = {}
    for lead in leads:
        creative = (lead.attribution.utm_content if lead.attribution else "") or (
            lead.attribution.ad_headline if lead.attribution else ""
        )
        if creative:
            creative_counts[creative] = creative_counts.get(creative, 0) + 1
    best_creative = max(creative_counts.items(), key=lambda kv: kv[1])[0] if creative_counts else None

    stage_counts = []
    max_stage_count = max([sum(1 for lead in leads if lead.stage_id == s.id) for s in stages] or [1]) or 1
    for stage in stages:
        count = sum(1 for lead in leads if lead.stage_id == stage.id)
        stage_counts.append(
            {
                "name": stage.name,
                "count": count,
                "pct": round(count / max_stage_count * 100) if max_stage_count else 0,
                "color": _stage_colors(stages)[stage.id],
            }
        )

    # tempo de atendimento (período + vendedor escolhidos); "aguardando" e "sem interação" só em aberto
    # o pesado (tempos de resposta, funil e follow-ups por vendedor) só na aba Comercial, que é onde
    # aparece: abrir Tráfego/Clientes/Integrações não recalcula isso pra milhares de leads
    heavy = aba == "comercial"
    open_leads = [lead for lead in leads if lead.stage_id not in won_stage_ids and lead.stage_id not in lost_stage_ids] if heavy else []
    hours = response_times.parse_hours(tenant.business_hours)  # 1º atendimento só em horário comercial
    rt_all, rt_open = response_times.summary(leads if heavy else [], hours), response_times.summary(open_leads)
    rt_box = {
        "median_first": rt_all["median_first"],
        "within_15": rt_all["within_15"],
        "median_first_biz": rt_all["median_first_biz"],
        "within_15_biz": rt_all["within_15_biz"],
        "hours_label": tenant.business_hours or response_times.DEFAULT_HOURS,
        "answered": rt_all["answered"],
        "waiting": rt_open["never_answered"],
        "idle": rt_open["idle"],
    }

    def seller_row(person, mine: list) -> dict:
        won = [lead for lead in mine if lead.stage_id in won_stage_ids]
        mine_open = [l for l in mine if l.stage_id not in won_stage_ids and l.stage_id not in lost_stage_ids]
        mine_rt = response_times.summary(mine, hours)
        mine_fu = [followup.state(l) for l in mine_open]  # uma vez por lead (antes eram duas)
        mine_open_rt = response_times.summary(mine_open)
        fsum = funnel.summary(mine, stages, tenant)  # Lead > Qualificado > Negociando > Venda (etapa mais longe alcançada)
        return {
            "user": person,
            "steps": fsum["steps"][1:],
            "overall": fsum["overall"],
            "total": len(mine),
            "by_stage": {st.id: sum(1 for lead in mine if lead.stage_id == st.id) for st in stages},
            "won": len(won),
            "conversion": round(len(won) / len(mine) * 100) if mine else 0,
            "revenue": sum(lead.deal_value or 0 for lead in won),
            "median_first": mine_rt["median_first"],
            "within_15": mine_rt["within_15"],
            "median_first_biz": mine_rt["median_first_biz"],
            "waiting": mine_open_rt["never_answered"],
            "idle": mine_open_rt["idle"],
            "followups": sum(1 for f in mine_fu if f["followup"]),
            "stale": sum(1 for f in mine_fu if (f["stale"] or {}).get("late")),
        }

    # funil lado a lado por vendedor: só vendedores de fato (admin não entra); o vendedor
    # logado vê só a linha dele + a linha da equipe toda
    seller_rows = []
    for s in (sellers if heavy else []):
        if s.role != "agent" or (not is_admin and s.id != user.id):
            continue
        mine = [lead for lead in all_period_leads if lead.assigned_user_id == s.id]
        if not mine and not s.is_active:
            continue
        seller_rows.append(seller_row(s, mine))
    seller_rows.sort(key=lambda r: (r["won"], r["total"]), reverse=True)
    team_row = seller_row(None, all_period_leads if heavy else [])
    funnel_costs = aba == "comercial" and features.has(tenant, "funil_custos")
    commercial_funnel = funnel.summary(leads, stages, tenant, mql_only=funnel_costs)
    funnel_extra = None
    if funnel_costs:  # 💰 custos no funil + funil de MQL + tipos de lead
        spend_q = db.query(CampaignSpend.campaign, CampaignSpend.platform, func.sum(CampaignSpend.spend)).filter(
            CampaignSpend.tenant_id == tenant.id)
        if range_from:
            spend_q = spend_q.filter(CampaignSpend.date >= to_local(range_from).date())
        if range_to:
            spend_q = spend_q.filter(CampaignSpend.date <= to_local(range_to).date())
        spend = sum(total or 0 for cname, platform, total in spend_q.group_by(CampaignSpend.campaign, CampaignSpend.platform)
                    if not canal or channels.spend_matches(cname, platform, canal))
        funnel.with_costs(commercial_funnel, spend)
        cfg = lead_profile.config(tenant)
        funnel_extra = {
            "spend": spend,
            "de": to_local(range_from).date().isoformat() if range_from else "",
            "ate": to_local(range_to).date().isoformat() if range_to else "",
            "mql": funnel.with_costs(funnel.mql_summary(leads, stages, tenant), spend,
                                     ("por MQL", "por proposta", "por venda (CAC)")) if cfg else None,
            "types": mql_report.build(leads, cfg, {}, lead_profile.money_qualified)["summary"] if cfg else None,
        }
    lost_leads = [lead for lead in leads if lead.stage_id in lost_stage_ids]
    loss_counts: dict = {}
    for lead in lost_leads:
        key = lead.loss_reason or "Sem motivo informado"
        loss_counts[key] = loss_counts.get(key, 0) + 1
    loss_rows = [
        {"reason": r, "count": n, "pct": round(100 * n / len(lost_leads), 1)}
        for r, n in sorted(loss_counts.items(), key=lambda kv: kv[1], reverse=True)
    ]
    my_numbers = None
    if not is_admin and heavy:
        mine = [lead for lead in all_period_leads if lead.assigned_user_id == user.id]
        my_numbers = {"row": seller_row(user, mine), "funnel": funnel.summary(mine, stages, tenant)}
    unassigned = sum(1 for lead in all_period_leads if not lead.assigned_user_id)

    platform_counts: dict[str, dict] = {}
    campaign_counts: dict[str, dict] = {}
    for lead in leads:
        platform = resolve_platform(lead.attribution)
        platform_counts.setdefault(platform, {"label": PLATFORM_LABEL[platform], "count": 0})
        platform_counts[platform]["count"] += 1

        campaign = lead.attribution.utm_campaign if lead.attribution and lead.attribution.utm_campaign else None
        if campaign:
            campaign_counts.setdefault(campaign, {"platform": PLATFORM_LABEL[platform], "count": 0, "won": 0})
            campaign_counts[campaign]["count"] += 1
            if lead.stage_id in won_stage_ids:
                campaign_counts[campaign]["won"] += 1

    top_campaigns = sorted(campaign_counts.items(), key=lambda kv: kv[1]["count"], reverse=True)[:8]

    # ---- lista filtrável de leads (cards clicaveis + pills + busca) ----
    table_leads = leads if is_admin else [lead for lead in leads if lead.assigned_user_id == user.id]
    if card == "new_24h":
        table_leads = [lead for lead in table_leads if lead.created_at >= last_24h]
    elif card == "no_contact":
        table_leads = [lead for lead in table_leads if is_no_contact_24h(lead)]
    elif card == "won":
        table_leads = [lead for lead in table_leads if lead.stage_id in won_stage_ids]
    elif card == "receita":
        table_leads = [lead for lead in table_leads if lead.stage_id in won_stage_ids and lead.deal_value]

    if stage_filter:
        table_leads = [lead for lead in table_leads if lead.stage_id == stage_filter]
    if platform_filter:
        table_leads = [lead for lead in table_leads if resolve_platform(lead.attribution) == platform_filter]
    if q:
        needle = q.lower()
        table_leads = [
            lead
            for lead in table_leads
            if needle in (lead.name or "").lower()
            or needle in (lead.phone or "").lower()
            or needle in (lead.email or "").lower()
        ]

    if card == "receita":  # de onde veio a receita: maiores vendas primeiro
        table_leads = sorted(table_leads, key=lambda lead: lead.deal_value or 0, reverse=True)
    else:
        table_leads = sorted(table_leads, key=lambda lead: lead.created_at, reverse=True)
    # todos os leads do filtro contam no título; a lista mostra 20 e o "Ver mais" traz +50
    table_total, table_value = len(table_leads), sum(lead.deal_value or 0 for lead in table_leads)
    shown = max(20, min(n, 5000))
    table_leads = table_leads[:shown]
    more_url = "/dashboard?" + urlencode({**dict(request.query_params), "n": shown + 50}) + "#leads"
    stage_by_id = {s.id: s for s in stages}

    # ---- tráfego: gasto dos anúncios x leads e vendas, por campanha > conjunto > anúncio ----
    traffic_data = traffic.build(
        db, tenant.id, leads,
        to_local(range_from).date() if range_from else None, to_local(range_to).date() if range_to else None,
        funnel.is_qualified(stages, tenant), set(won_stage_ids), funnel.is_opportunity(stages), channel=canal,
    ) if aba in ("trafego", "criativos", "mql") else None  # cada aba calcula só o que mostra
    funil_relatorio = None
    if aba in ("comercial", "trafego") and relatorio_funil.enabled(tenant) and (user.role == "admin" or _acc.profile_of(user) == "dona"):
        live = relatorio_funil.build(db, tenant, leads, stages, range_from, range_to)
        funil_relatorio = {"live": live, "live_text": relatorio_funil.text(live, tenant.name),
                           "manual": [{**m, "text": relatorio_funil.text(m, tenant.name)} for m in relatorio_funil.manual_list(tenant)],
                           "can_edit": user.role == "admin" and not user.read_only and _acc.profile_of(user) in ("", "agencia"),
                           "error": request.query_params.get("relatorio_erro", "")}
    creatives = _creative_cards(db, tenant.id, traffic_data) if aba == "criativos" else []
    if creatives and not any(c["creative"] for c in creatives):
        meta_spend.refresh_creatives_now(tenant.id, force=False)  # 1ª vez: busca as imagens sozinho
    traffic_daily = traffic.daily(
        db, tenant.id, traffic_data, leads,
        to_local(range_from).date() if range_from else None, to_local(range_to).date() if range_to else None,
        funnel.is_qualified(stages, tenant), funnel.is_opportunity(stages), channel=canal,
    ) if traffic_data and aba == "trafego" else {}

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "funil_relatorio": funil_relatorio,
            "creatives": creatives,
            "mql": mql_report.build(leads, lead_profile.config(tenant), mql_report.campaign_by_lead(traffic_data),
                                    funnel.is_qualified(stages, tenant)) if aba == "mql" else None,
            "cr_msg": request.query_params.get("cr", ""),
            "cr_status": meta_spend.creatives_status.get(tenant.id) if aba == "criativos" else None,
            "tenant": tenant,
            "user": user,
            "active_nav": "trafego" if aba == "trafego" and segments.segment_for(tenant).get("menu_trafego") else "dashboard",
            "total_leads": total_leads,
            "new_24h": new_24h,
            "open_no_contact_24h": open_no_contact_24h,
            "won_count": len(won_leads),
            "sales_box": sales_box,
            "new_convs": new_convs,
            "revenue": revenue,
            "best_creative": best_creative,
            "stage_counts": stage_counts,
            "platform_counts": sorted(platform_counts.items(), key=lambda kv: kv[1]["count"], reverse=True),
            "top_campaigns": top_campaigns,
            "traffic_daily": traffic_daily,
            "stages": stages,
            "stage_by_id": stage_by_id,
            "table_leads": table_leads,
            "table_total": table_total,
            "table_value": table_value,
            "more_url": more_url if table_total > shown else "",
            "lead_platforms": {lead.id: resolve_platform(lead.attribution) for lead in table_leads},
            "platform_labels": PLATFORM_LABEL,
            "card": card,
            "stage_filter": stage_filter,
            "platform_filter": platform_filter,
            "q": q,
            "date_range": date_range,
            "date_from": date_from,
            "date_to": date_to,
            "date_range_labels": DATE_RANGE_LABELS,
            "seller": seller,
            "sellers": sellers,
            "seller_rows": seller_rows,
            "rt_box": rt_box,
            "unassigned": unassigned,
            "traffic": traffic_data,
            "is_admin": is_admin,
            "team_row": team_row,
            "commercial_funnel": commercial_funnel,
            "funnel_extra": funnel_extra,
            "loss_rows": loss_rows,
            "lost_total": len(lost_leads),
            "my_stats": my_numbers,
            "customer_stats": deals.customer_stats(
                db, tenant.id, won_stage_ids, range_from, range_to, seller=seller, top_owner="" if is_admin else user.id
            ) if aba == "clientes" else None,
            "aba": aba,
            "meta_accounts": tenant.meta_ad_accounts,
            "quebra": ({"limit": quebra_meta.limit(db, tenant.id),
                        "rows": quebra_meta.alerts(traffic_data, quebra_meta.limit(db, tenant.id))}
                       if aba == "trafego" and visao_sel != "cliente" and traffic_data and quebra_meta.enabled(tenant) else None),
            "hook_on": features.has(tenant, "criativos_hook_retencao") and visao_sel != "cliente",
            "visao": visao_sel,
            "simples": visao_cliente.build(tenant, traffic_data) if visao_sel == "cliente" and traffic_data else None,
            "frentes_on": frentes_on, "frente": frente, "frentes": ficha_clinica.fronts(tenant),
            "frente_camp": _frente_campanhas(tenant, traffic_data) if frentes_on and aba == "trafego" and visao_sel != "cliente" and traffic_data else None,
            "goals": {g.metric: g for g in db.query(KpiGoal).filter(KpiGoal.tenant_id == tenant.id)} if aba == "trafego" else {},
            "capi_events": db.query(ConversionEvent).filter(ConversionEvent.tenant_id == tenant.id, ConversionEvent.platform == "meta")
            .order_by(ConversionEvent.created_at.desc()).limit(12).all() if aba == "integracoes" and is_admin else [],
            "capi_msg": request.query_params.get("capi", ""),
            "with_chat": with_chat,
            "top_sold": products.top_sold(db, won_leads) if heavy and segments.shows_top_sold(tenant) else None,
            "canal": canal,
            "channel_options": channels.options(tenant),
            "wa_numbers": db.query(WhatsAppNumber).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True),
                                                         WhatsAppNumber.provider != "instagram")
            .order_by(WhatsAppNumber.label).all() if aba == "integracoes" and is_admin else [],
        },
    )
