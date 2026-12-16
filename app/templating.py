"""Instância única do Jinja2Templates, compartilhada entre routers.

Também expõe `asset_version` (baseado na data de modificação do CSS) pra
fazer cache-busting dos arquivos estáticos — sem isso, navegadores (e às
vezes o Render/CDN) seguram uma versão antiga do style.css depois de um
deploy, e a interface fica com o visual desatualizado até o usuário limpar
o cache manualmente.
"""

import datetime
import re

from jinja2 import pass_context
from markupsafe import Markup, escape
import os

from fastapi.templating import Jinja2Templates

from app import features, segments
from app.themes import theme_css, theme_for
from app.services import buying, car_deal, followup, funnel, response_times, suggestions
from app.timeutil import fmt_local

templates = Jinja2Templates(directory="app/templates")


def _asset_version() -> str:
    try:
        return str(int(os.path.getmtime("app/static/style.css")))
    except OSError:
        return "1"


templates.env.globals["asset_version"] = _asset_version()
templates.env.globals["theme_for"] = theme_for
templates.env.globals["theme_css"] = theme_css
templates.env.filters["hora"] = fmt_local
from app.services import antiban as _antiban  # noqa: E402

templates.env.globals["auto_paused"] = _antiban.paused
templates.env.filters["duracao"] = response_times.human
templates.env.filters["ha"] = response_times.ago
templates.env.globals["rt"] = response_times
from app.services import traffic as _traffic  # noqa: E402

templates.env.globals["METRICS"] = _traffic.METRICS
templates.env.globals["METRIC_GROUPS"] = _traffic.METRIC_GROUPS
templates.env.globals["GOAL_METRICS"] = _traffic.GOAL_METRICS
templates.env.globals["goal_status"] = _traffic.goal_status
templates.env.globals["fmt_metric"] = _traffic.fmt
templates.env.globals["auto_stage"] = funnel.is_automatic  # etapas que só o CRM preenche
templates.env.globals["loss_reasons"] = segments.loss_reasons  # motivos de perda do ramo do cliente
templates.env.globals["segment_for"] = segments.segment_for
templates.env.filters["ramo"] = segments.reword  # {{ "texto com loja"|ramo(tenant) }}
templates.env.globals["has_feature"] = features.has
from app.services import access as _access  # noqa: E402

templates.env.globals["can_open"] = lambda user, path, aba="": _access.allowed(_access.profile_of(user), "GET", path, aba)  # menu só com o que o perfil abre
templates.env.globals["agency_admin"] = lambda user: bool(user and user.role == "admin" and not user.read_only
                                                           and _access.profile_of(user) in ("", "agencia")
                                                           and features.has(user.tenant, "acesso_por_perfil"))  # recursos ligados só pra este cliente
from app.services import campaign_tags as _campaign_tags  # noqa: E402

templates.env.globals["campaign_tags"] = _campaign_tags.tags_for  # 🤝 selos de campanha (ex: PARCEIROS)
from app.services import calls as _calls  # noqa: E402

templates.env.globals["call_duration"] = _calls.duration  # 📞 "2:10", "1h05"


def _agenda_active(lead):
    """📅 Visita em aberto deste lead (ou None)."""
    from sqlalchemy.orm import object_session

    from app.services import agenda

    session = object_session(lead) if lead is not None else None
    return agenda.active_for(session, lead.id) if session is not None else None


def _agenda_count(tenant, user) -> int:
    from app.db import SessionLocal
    from app.services import agenda

    db = SessionLocal()
    try:
        return agenda.pending_count(db, tenant, user)
    except Exception:
        return 0
    finally:
        db.close()


def _nav_unread(tenant, user) -> dict:
    """🔴 Conversas não lidas no menu (Inbox e 📸 Instagram)."""
    from app.db import SessionLocal
    from app.routers.dashboard import nav_unread

    db = SessionLocal()
    try:
        return nav_unread(db, tenant, user)
    except Exception:
        return {}
    finally:
        db.close()


def _badge(n) -> str:
    """10 ou mais vira "9+"."""
    return "9+" if (n or 0) >= 10 else str(n or 0)


templates.env.globals["nav_unread"] = _nav_unread
templates.env.filters["badge"] = _badge

from app.services import agenda as _agenda  # noqa: E402

templates.env.globals["agenda_active"] = _agenda_active
templates.env.globals["agenda_count"] = _agenda_count  # número da aba 📅 Agendamentos
templates.env.globals["agenda_prefill_for"] = _agenda.prefill
templates.env.globals["agenda_texts_for"] = _agenda.texts
templates.env.globals["agenda_payments"] = _agenda.PAYMENTS
templates.env.globals["agenda_state"] = _agenda.state
templates.env.globals["agenda_when"] = _agenda.when_label
templates.env.globals["pay_terms"] = car_deal.describe  # "Entrada R$ ... + 60x R$ ..."
templates.env.filters["brl"] = lambda v: f"{float(v or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
templates.env.globals["sug_current"] = suggestions.current  # 💡 sugestão de etapa pendente
templates.env.globals["SUG_LABEL"] = suggestions.KIND_LABEL
templates.env.globals["buy_pending"] = buying.pending  # 🔥 quis comprar depois do preço
templates.env.globals["fu_state"] = followup.state  # selos ⏰ parado / 📞 follow-up / 📅 próximo contato
templates.env.globals["agora"] = datetime.datetime.utcnow
_URL = re.compile(r"(?<![\w@/])((?:https?://|www\.)[^\s<]+[^\s<.,;:!?)\]'\"])", re.IGNORECASE)


def _quebras(text) -> Markup:
    """Texto da mensagem: quebra de linha vira <br> e link vira clicável (abre em outra aba,
    ou no app certo no celular: Instagram, Maps, YouTube...)."""
    text, out, last = text or "", [], 0
    for m in _URL.finditer(text):
        url = m.group(1)
        href = url if url.lower().startswith("http") else "https://" + url
        out.append(str(escape(text[last:m.start(1)])))
        out.append(f'<a href="{escape(href)}" target="_blank" rel="noopener noreferrer" class="msg-link">{escape(url)}</a>')
        last = m.end(1)
    out.append(str(escape(text[last:])))
    return Markup("".join(out).replace("\n", "<br>"))


MEDIA_PLACEHOLDERS = ("📷 Imagem", "🎥 Vídeo", "🎤 Mensagem de áudio", "🎤 Áudio", "📄 Documento", "🖼️ Figurinha", "🎞️ GIF")


def _legenda(text) -> str:
    """Legenda de foto/vídeo/áudio: o CRM guarda "📷 Imagem — legenda"; mostra só a legenda."""
    text = text or ""
    for p in MEDIA_PLACEHOLDERS:
        if text.startswith(p):
            rest = text[len(p):]
            return rest[3:] if rest.startswith(" — ") else ""
    return text if not text.startswith(("📷", "🎥", "🎤")) else ""


templates.env.filters["quebras"] = _quebras
templates.env.filters["legenda"] = _legenda
# "Carlos  Vendedor" e "carlos vendedor" contam como o mesmo nome
templates.env.filters["chave_nome"] = lambda s: " ".join((s or "").lower().split())


def _fone(phone: str) -> str:
    """+5521999043392 -> +55 21 99904-3392 (o jeito que o WhatsApp mostra)."""
    d = re.sub(r"\D", "", phone or "")
    if d.startswith("55") and len(d) in (12, 13):
        local = d[4:]
        return f"+55 {d[2:4]} {local[:-4]}-{local[-4:]}"
    return phone or ""


templates.env.filters["fone"] = _fone


def _ig_info(tenant) -> dict:
    """📸 Card do Instagram em ⚙ Configurações → Integrações."""
    from app.services import instagram
    from app.tenancy import public_url

    account = next((n for n in tenant.whatsapp_numbers if n.provider == instagram.PROVIDER and n.is_active), None)
    return {"account": account, "callback": f"{public_url(tenant)}/webhooks/instagram", "verify": instagram.verify_token(),
            "lp": f"{public_url(tenant)}/webhooks/lp/{tenant.id}"}


templates.env.globals["ig_info"] = _ig_info


def _google_ads_info(tenant) -> dict:
    """📊 Card do Google Ads em ⚙ Configurações → Integrações: script pronto e última sincronização."""
    from app.db import SessionLocal
    from app.services import google_ads_spend

    with SessionLocal() as db:
        last_day, rows = google_ads_spend.last_sync(db, tenant.id)
    if last_day is not None and not isinstance(last_day, str):
        last_day = last_day.strftime("%d/%m/%Y")
    elif last_day:
        last_day = "/".join(reversed(str(last_day)[:10].split("-")))
    return {"script": google_ads_spend.script_for(tenant), "last_day": last_day or "—", "rows": rows}


templates.env.globals["google_ads_info"] = _google_ads_info


def _bing_ads_info(tenant) -> dict:
    """📊 Card do Bing (Microsoft Advertising) em ⚙ Configurações → Integrações (recurso "bing_ads")."""
    from app.db import SessionLocal
    from app.services import bing_ads_spend

    with SessionLocal() as db:
        last_day, rows = bing_ads_spend.last_sync(db, tenant.id)
    if last_day is not None and not isinstance(last_day, str):
        last_day = last_day.strftime("%d/%m/%Y")
    elif last_day:
        last_day = "/".join(reversed(str(last_day)[:10].split("-")))
    return {"script": bing_ads_spend.script_for(tenant), "last_day": last_day or "—", "rows": rows}


templates.env.globals["bing_ads_info"] = _bing_ads_info
from app.services import lead_profile as _lead_profile  # noqa: E402

templates.env.globals["empresa_de"] = _lead_profile.company  # 🏢 empresa da ficha do lead (card, conversa)
# 📸 contato do Direct do Instagram ("ig:<id>"): aparece como "📸 Instagram" no lugar do telefone
def _contato_txt(tenant, phone: str) -> str:
    if (phone or "").startswith("ig:"):
        return "📸 Instagram"
    return _fone(phone)  # 📞 +55 21 96857-6116, igual o WhatsApp mostra (todos os CRMs)


@pass_context
def _contato(ctx, phone: str) -> str:
    return _contato_txt(ctx.get("tenant"), phone)


@pass_context
def _nome(ctx, lead) -> str:
    """Nome do lead na tela; sem nome (ou o "nome" é só o número), mostra o telefone."""
    name = (getattr(lead, "name", "") or "").strip()
    phone = getattr(lead, "phone", "") or ""
    if not name or re.fullmatch(r"[\d\s+().-]+", name):
        return _contato_txt(ctx.get("tenant"), phone or name) if (phone or name) else ""
    return name


templates.env.filters["contato"] = _contato
templates.env.filters["nome"] = _nome


def _recados_pending(user) -> int:
    """💬 Recados esperando resposta desta pessoa (número vermelho na barra de cima)."""
    from app.db import SessionLocal
    from app.services import comments

    db = SessionLocal()
    try:
        return comments.pending_count(db, user)
    except Exception:
        return 0
    finally:
        db.close()


templates.env.globals["recados_pending"] = _recados_pending


def _tasks_due(tenant, user) -> int:
    """✅ Tarefas de hoje e atrasadas desta pessoa (número no menu)."""
    from app import features
    from app.db import SessionLocal
    from app.services import tasks

    if not features.has(tenant, "tarefas"):
        return 0
    with SessionLocal() as db:
        try:
            return tasks.due_count(db, tenant, user)
        except Exception:
            return 0


def _lead_tasks(lead) -> list:
    from app.db import SessionLocal
    from app.services import tasks

    with SessionLocal() as db:
        rows = tasks.open_for_lead(db, lead)
        return [{"id": t.id, "title": t.title, "when": tasks.when_label(t), "late": t.due_date < tasks.today(),
                 "today": t.due_date == tasks.today(), "who": t.user.name if t.user else ""} for t in rows]


templates.env.globals["tasks_due"] = _tasks_due
templates.env.globals["lead_tasks"] = _lead_tasks
templates.env.globals["timedelta_days"] = lambda n: datetime.timedelta(days=n)


def _task_people(tenant, user) -> list:
    """Admin escolhe de quem é a tarefa; vendedor cria pra ele mesmo (lista vazia)."""
    if getattr(user, "role", "") != "admin":
        return []
    from app.db import SessionLocal
    from app.services.people import team_members

    with SessionLocal() as db:
        return [type("P", (), {"id": p.id, "name": p.name}) for p in team_members(db, tenant.id, only_active=True)]
templates.env.globals["task_people_for"] = _task_people


def _company_info(lead) -> dict:
    """🏢 recurso "empresas": card principal (se este contato foi juntado), contatos juntados a ele e
    as empresas pra escolher ao juntar."""
    from app.db import SessionLocal
    from app.services import companies

    def row(x):
        return {"id": x.id, "name": x.name or x.phone or x.email or "(sem nome)", "phone": x.phone or "", "company": x.company,
                "chat": bool(x.conversations)}

    with SessionLocal() as db:
        main = companies.main_of(db, lead)
        if main is not None:
            return {"main": row(main), "contacts": [], "choices": []}
        contacts = [row(c) for c in companies.contacts_of(db, lead)]
        choices = [] if contacts else [row(c) for c in companies.choices(db, lead.tenant_id, lead.id)]
        return {"main": None, "contacts": contacts, "choices": choices}


templates.env.globals["company_info"] = _company_info


def _globals_clinica():
    from app.services import ficha_clinica, publico

    templates.env.globals["ficha_info"] = ficha_clinica.load  # dados da ficha do lead (procura, objeção...)
    templates.env.globals["publico_de"] = publico.of  # "frio" / "quente" pelo nome da campanha


_globals_clinica()
