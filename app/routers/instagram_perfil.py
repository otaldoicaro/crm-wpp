"""📸 Tela "Instagram" (recurso "instagram_perfil"): crescimento do perfil e quanto veio de anúncio x orgânico."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app import features
from app.db import SessionLocal, get_db
from app.deps import current_tenant, current_user_required
from app.models import Tenant, User
from app.services import access, instagram_perfil
from app.templating import templates

router = APIRouter()


def _guard(tenant: Tenant) -> None:
    if not instagram_perfil.enabled(tenant):
        raise HTTPException(status_code=404)


@router.get("/instagram-perfil", response_class=HTMLResponse)
def instagram_view(
    request: Request,
    dias: int = 30,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    _guard(tenant)
    dias = dias if dias in (7, 14, 30) else 30
    can_refresh = user.role == "admin" and not user.read_only and access.profile_of(user) in ("", "agencia")
    return templates.TemplateResponse(request, "instagram_perfil.html", {
        "tenant": tenant, "user": user, "active_nav": "instagram", "dias": dias, "can_refresh": can_refresh,
        "d": instagram_perfil.build(db, tenant, dias)})


@router.post("/instagram-perfil/atualizar")
async def instagram_refresh(
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Busca agora no Meta (só o admin da agência; a social media e a doutora só olham)."""
    _guard(tenant)
    if user.role != "admin" or user.read_only or access.profile_of(user) not in ("", "agencia"):
        raise HTTPException(status_code=403)

    def run():
        s = SessionLocal()
        try:
            instagram_perfil.sync_tenant(s, s.get(Tenant, tenant.id))
        finally:
            s.close()

    await run_in_threadpool(run)
    return RedirectResponse(url="/instagram-perfil", status_code=303)
