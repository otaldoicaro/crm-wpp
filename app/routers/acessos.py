"""🔐 Painel de acessos (recurso "acesso_por_perfil"): o admin da agência adiciona/remove pessoas, escolhe o perfil, a data
de início (comercial nova) e define o e-mail e a senha de cada uma. A senha é digitada aqui, nunca no chat."""

import datetime
import re

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import features, segments
from app.auth import hash_password
from app.db import get_db
from app.deps import current_tenant, current_user_required
from app.models import Tenant, User
from app.services import access, ficha_clinica
from app.templating import templates
from app.timeutil import local_to_utc, to_local

router = APIRouter()
MIN_PASSWORD = 10
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _agency_admin(tenant: Tenant, user: User) -> User:
    """Só o admin da agência (sem perfil restrito, não só-leitura) mexe em acessos."""
    if (user.role != "admin" or user.read_only or access.profile_of(user) not in ("", "agencia")
            or not features.has(tenant, "acesso_por_perfil")):
        raise HTTPException(status_code=403)
    return user


def _date(value: str):
    """"2026-12-01" (dia, horário de Brasília) -> início desse dia em UTC."""
    try:
        day = datetime.datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError:
        return None
    return local_to_utc(day)


def _apply_profile(person: User, profile: str, since: str, tenant=None) -> str:
    """Grava perfil, data e o que o perfil exige (só-leitura da doutora). Devolve o erro, ou ""."""
    if profile not in (access.profiles_for(tenant) if tenant is not None else access.PROFILES):
        return "Escolha um perfil."
    person.access_profile = profile
    person.role = "admin"  # ver nota em services/access.py: a trava é a lista de rotas + o filtro de dados
    person.read_only = profile == "dona"
    person.access_from = None
    if profile == "comercial_nova":
        start = _date(since)
        if start is None:
            return "O comercial novo precisa de uma data de início."
        person.access_from = start
    return ""


def _back(msg: str = "") -> RedirectResponse:
    return RedirectResponse(url="/acessos" + (("?msg=" + msg.replace(" ", "+")) if msg else ""), status_code=303)


@router.get("/acessos", response_class=HTMLResponse)
def acessos_page(request: Request, db: Session = Depends(get_db), tenant: Tenant = Depends(current_tenant),
                 user: User = Depends(current_user_required)):
    _agency_admin(tenant, user)
    people = (db.query(User).filter(User.tenant_id == tenant.id, User.removed_at.is_(None), User.pending_approval.is_(False))
              .order_by(User.name).all())
    return templates.TemplateResponse(request, "acessos.html", {
        "tenant": tenant, "user": user, "active_nav": "acessos", "people": people, "profiles": access.profiles_for(tenant),
        "owner_label": segments.segment_for(tenant).get("owner_label", "Doutora"), "has_mentoria": bool(ficha_clinica.mentoria(tenant)),
        "since_of": lambda p: to_local(p.access_from).strftime("%Y-%m-%d") if p.access_from else "",
        "msg": request.query_params.get("msg", ""), "min_password": MIN_PASSWORD})


@router.post("/acessos/novo")
def novo(name: str = Form(...), email: str = Form(...), password: str = Form(...), perfil: str = Form(...), desde: str = Form(""),
         db: Session = Depends(get_db), tenant: Tenant = Depends(current_tenant), user: User = Depends(current_user_required)):
    _agency_admin(tenant, user)
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        return _back("⚠️ E-mail inválido.")
    if len(password) < MIN_PASSWORD:
        return _back(f"⚠️ A senha precisa de pelo menos {MIN_PASSWORD} caracteres.")
    if db.query(User.id).filter(User.tenant_id == tenant.id, User.email == email).first():
        return _back("⚠️ Já existe uma pessoa com esse e-mail.")
    person = User(tenant_id=tenant.id, name=name.strip()[:120] or email, email=email, password_hash=hash_password(password),
                  is_active=True, accepting_leads=False)
    error = _apply_profile(person, perfil, desde, tenant)
    if error:
        return _back("⚠️ " + error)
    db.add(person)
    db.commit()
    return _back("✅ Acesso criado.")


@router.post("/acessos/{person_id}/salvar")
def salvar(person_id: str, perfil: str = Form(...), desde: str = Form(""), ativo: str = Form(""), email: str = Form(""),
           db: Session = Depends(get_db), tenant: Tenant = Depends(current_tenant), user: User = Depends(current_user_required)):
    _agency_admin(tenant, user)
    person = db.get(User, person_id)
    if person is None or person.tenant_id != tenant.id or person.removed_at is not None:
        raise HTTPException(status_code=404)
    if person.id == user.id:
        return _back("⚠️ Você não pode mudar o seu próprio acesso por aqui.")
    email = email.strip().lower()
    if email and email != person.email:
        if not EMAIL_RE.match(email) or db.query(User.id).filter(User.tenant_id == tenant.id, User.email == email, User.id != person.id).first():
            return _back("⚠️ E-mail inválido ou já usado.")
        person.email = email
    error = _apply_profile(person, perfil, desde, tenant)
    if error:
        db.rollback()
        return _back("⚠️ " + error)
    person.is_active = bool(ativo)
    db.commit()
    return _back("✅ Salvo.")


@router.post("/acessos/{person_id}/senha")
def senha(person_id: str, password: str = Form(...), db: Session = Depends(get_db), tenant: Tenant = Depends(current_tenant),
          user: User = Depends(current_user_required)):
    _agency_admin(tenant, user)
    person = db.get(User, person_id)
    if person is None or person.tenant_id != tenant.id or person.removed_at is not None:
        raise HTTPException(status_code=404)
    if len(password) < MIN_PASSWORD:
        return _back(f"⚠️ A senha precisa de pelo menos {MIN_PASSWORD} caracteres.")
    person.password_hash = hash_password(password)
    db.commit()
    return _back("✅ Senha trocada.")


@router.post("/acessos/{person_id}/remover")
def remover(person_id: str, db: Session = Depends(get_db), tenant: Tenant = Depends(current_tenant),
            user: User = Depends(current_user_required)):
    _agency_admin(tenant, user)
    person = db.get(User, person_id)
    if person is None or person.tenant_id != tenant.id:
        raise HTTPException(status_code=404)
    if person.id == user.id:
        return _back("⚠️ Você não pode remover o seu próprio acesso.")
    person.is_active, person.removed_at = False, datetime.datetime.utcnow()
    db.commit()
    return _back("✅ Acesso removido.")
