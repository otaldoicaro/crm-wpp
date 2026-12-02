"""Equipe do cliente.

- /equipe (admin): aprova pedidos de acesso (feitos em /solicitar-acesso),
  muda o nível (vendedor/admin), pausa/volta alguém no rodízio, desativa quem
  saiu da empresa e tem o link de convite (atalho que dispensa aprovação).
- /convite/{token} (público): o vendedor abre o link, cria o próprio login e
  cai direto na tela "Meu WhatsApp" pra conectar o celular. O token identifica
  o cliente, então funciona mesmo sem subdomínio próprio.
"""

import datetime
import secrets
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import create_session_token, hash_password
from app.config import SESSION_COOKIE_NAME
from app.db import get_db
from app.deps import current_tenant, current_user_required
from app.models import Conversation, Lead, Message, PipelineStage, SellerTeam, Tenant, User, WhatsAppNumber
from app.services import handover, ownership, teams
from app.services import evolution_client
from app.services.distribution import assign_lead
from app.tenancy import DEBUG, public_url
from app.templating import templates

router = APIRouter()


def _require_admin(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Só o admin pode gerenciar a equipe")


def _ensure_invite_token(db: Session, tenant: Tenant) -> str:
    if not tenant.invite_token:
        tenant.invite_token = secrets.token_urlsafe(18)
        db.add(tenant)
        db.commit()
    return tenant.invite_token


@router.get("/equipe", response_class=HTMLResponse)
def team_page(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    return _team_page(request, db, tenant, user)


def _team_page(request: Request, db: Session, tenant: Tenant, user: User, extra: Optional[dict] = None):
    _require_admin(user)
    everyone = db.query(User).filter(User.tenant_id == tenant.id).order_by(User.is_active.desc(), User.name).all()
    pending = [u for u in everyone if u.pending_approval and not u.removed_at]
    removed = [u for u in everyone if u.removed_at]
    users = sorted(
        (u for u in everyone if not u.pending_approval and not u.removed_at),
        key=lambda u: (u.role != "admin", not u.is_active, u.name.lower()),
    )
    # mesmo nome em mais de um cadastro (ex: pediu acesso duas vezes com e-mails diferentes)
    by_name: dict = {}
    for u in everyone:
        if not u.removed_at:
            by_name.setdefault(" ".join(u.name.lower().split()), []).append(u)
    duplicates = {u.id: [o for o in group if o.id != u.id] for group in by_name.values() if len(group) > 1 for u in group}
    terminal = [s.id for s in db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id) if s.is_won or s.is_lost]
    open_leads = dict(
        db.query(Lead.assigned_user_id, func.count(Lead.id))
        .filter(Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None), Lead.stage_id.notin_(terminal))
        .group_by(Lead.assigned_user_id)
        .all()
    )
    all_leads = dict(
        db.query(Lead.assigned_user_id, func.count(Lead.id))
        .filter(Lead.tenant_id == tenant.id, Lead.deleted_at.is_(None), Lead.is_group.is_(False))
        .group_by(Lead.assigned_user_id)
        .all()
    )
    # WhatsApps de cada pessoa (conectado primeiro) e os sem dono (número compartilhado)
    numbers = db.query(WhatsAppNumber).filter(WhatsAppNumber.tenant_id == tenant.id, WhatsAppNumber.is_active.is_(True),
                                              WhatsAppNumber.provider != "instagram").all()
    numbers.sort(key=lambda n: (n.qr_based and n.connection_state != "open", n.label.lower()))
    numbers_by_owner: dict = {}
    for n in numbers:
        if n.owner_user_id:
            numbers_by_owner.setdefault(n.owner_user_id, []).append(n)
    shared_numbers = [n for n in numbers if not n.owner_user_id]
    connected_total = sum(1 for n in numbers if not n.qr_based or n.connection_state == "open")
    seller_teams = teams.tenant_teams(db, tenant.id)
    # % do rodízio: quanto cada um recebe de fato entre quem está no rodízio agora (trabalhando, ativo)
    from app.services.distribution import weights

    in_turn = [u for u in users if u.is_active and u.accepting_leads and not u.on_leave and not u.read_only]
    turn_weights = weights(in_turn)
    turn_total = sum(turn_weights.values()) or 1
    rodizio_share = {uid: round(100 * w / turn_total) for uid, w in turn_weights.items()}
    return templates.TemplateResponse(
        request,
        "equipe.html",
        {
            "tenant": tenant,
            "user": user,
            "active_nav": "equipe",
            "users": users,
            "pending": pending,
            "removed": removed,
            "duplicates": duplicates,
            "open_leads": open_leads,
            "all_leads": all_leads,
            "pass_targets": [u for u in users if u.is_active and not u.read_only],
            "rodizio_share": rodizio_share,
            "rodizio_with_pct": any((u.rodizio_peso or 0) > 0 for u in in_turn),
            "numbers_by_owner": numbers_by_owner,
            "shared_numbers": shared_numbers,
            "numbers_total": len(numbers),
            "connected_total": connected_total,
            "seller_teams": seller_teams,
            "teams_by_id": {t.id: t for t in seller_teams},
            "invite_link": f"{public_url(tenant)}/convite/{_ensure_invite_token(db, tenant)}",
            **(extra or {}),
        },
    )


@router.post("/equipe/convite/novo")
def new_invite_link(
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Gera outro link e invalida o anterior (ex: link vazou pra fora da equipe)."""
    _require_admin(user)
    tenant.invite_token = ""
    _ensure_invite_token(db, tenant)
    return RedirectResponse(url="/equipe", status_code=302)


@router.post("/equipe/niveis")
async def save_roles(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """Salva os níveis escolhidos na tabela (campo role_<id> = agent | admin).
    O próprio nível não muda por aqui (evita o último admin se rebaixar)."""
    _require_admin(user)
    form = dict(await request.form())
    await run_in_threadpool(_apply_roles, db, tenant, user, form)
    return RedirectResponse(url="/equipe?salvo=1", status_code=302)


def _apply_roles(db: Session, tenant: Tenant, user: User, form: dict) -> None:
    for member in db.query(User).filter(User.tenant_id == tenant.id, User.id != user.id):
        role = form.get(f"role_{member.id}")
        current = "viewer" if member.read_only else member.role
        if role not in ("agent", "admin", "viewer") or role == current:
            continue
        member.read_only = role == "viewer"  # só visualização = vê como admin, não altera nada
        member.role = "admin" if role == "viewer" else role
        if member.role == "admin":  # virou admin/visitante: sai do rodízio (admin liga de novo, confirmando)
            member.accepting_leads, member.rodizio_confirmed_at = False, None
        db.add(member)
    db.commit()


@router.post("/equipe/visualizacao")
def create_viewer(
    name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """👀 Cria um acesso só de visualização (demonstração): vê tudo como admin, não altera nada,
    não entra no rodízio e não aparece nas listas da equipe."""
    _require_admin(user)
    email = email.strip().lower()
    if len(password) < 8:
        return RedirectResponse(url="/equipe?erro=" + quote("A senha precisa ter pelo menos 8 caracteres."), status_code=302)
    if db.query(User.id).filter(User.tenant_id == tenant.id, User.email == email).first():
        return RedirectResponse(url="/equipe?erro=" + quote("Já existe alguém com esse e-mail."), status_code=302)
    db.add(User(
        tenant_id=tenant.id, name=name.strip()[:120] or "Visitante", email=email, password_hash=hash_password(password),
        role="admin", read_only=True, accepting_leads=False, is_active=True, pending_approval=False,
    ))
    db.commit()
    return RedirectResponse(url="/equipe?salvo=1", status_code=302)


@router.post("/equipes/salvar")
async def team_groups_save(
    request: Request,
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """👥 Salva TODAS as equipes de uma vez (nomes e vendedores), pra nenhuma mudança se perder.
    Campos: nome_<equipe>, membro=<equipe>:<vendedor> (cada vendedor fica em uma equipe só).
    acao=nova (+ nova_nome) cria uma equipe e excluir=<equipe> apaga uma, depois de salvar o resto.
    Pelo botão Salvar a tela manda ajax=1 e recebe JSON (não recarrega nem volta pro topo)."""
    _require_admin(user)
    form = await request.form()
    names = {k[5:]: " ".join(str(v).split())[:80] for k, v in form.items() if k.startswith("nome_")}
    pairs = [str(v).partition(":") for v in form.getlist("membro")]
    chosen = {member_id: team_id for team_id, _, member_id in pairs if team_id and member_id}
    new_name = " ".join(str(form.get("nova_nome", "")).split())[:80] if form.get("acao") == "nova" else ""
    delete_id = str(form.get("excluir", ""))
    if form.get("acao") == "nova" and not new_name:
        return RedirectResponse(url="/equipe?erro=" + quote("Dê um nome pra equipe nova.") + "#equipes", status_code=302)
    result = await run_in_threadpool(_save_team_groups, db, tenant, names, chosen, new_name, delete_id)
    if form.get("ajax"):
        return JSONResponse({"ok": True, **result})
    return RedirectResponse(url="/equipe?salvo=1#equipes", status_code=302)


def _save_team_groups(db: Session, tenant: Tenant, names: dict, chosen: dict, new_name: str, delete_id: str) -> dict:
    groups = {t.id: t for t in teams.tenant_teams(db, tenant.id)}
    for team_id, name in names.items():
        if team_id in groups and name:
            groups[team_id].name = name
    for member in db.query(User).filter(User.tenant_id == tenant.id):
        target = chosen.get(member.id)
        if target in groups and member.role == "agent":
            member.team_id = target
        elif member.team_id in groups:  # desmarcado em todas as equipes: fica fora de equipe
            member.team_id = None
    if delete_id in groups:
        db.query(User).filter(User.tenant_id == tenant.id, User.team_id == delete_id).update(
            {User.team_id: None}, synchronize_session=False)
        db.delete(groups.pop(delete_id))
    if new_name:
        db.add(SellerTeam(tenant_id=tenant.id, name=new_name))
    db.commit()
    # o que a tela precisa pra se atualizar sem recarregar: nome da equipe de cada vendedor
    return {"equipe_de": {u.id: groups[u.team_id].name for u in db.query(User).filter(
        User.tenant_id == tenant.id, User.team_id.in_(list(groups) or [""]))},
            "nomes": {t.id: t.name for t in groups.values()}}


@router.post("/equipe/{user_id}/passar-leads")
def pass_all_leads(
    user_id: str,
    para: str = Form(""),
    quais: str = Form("abertos"),
    trocar_numero: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    """↪ Passa os leads de uma pessoa da equipe pra outra de uma vez (ex: vendedor que saiu). "abertos" deixa
    os ganhos/perdidos com quem vendeu (relatório de vendas não muda); "todos" passa tudo. Mesma regra do
    passar de dentro da conversa: histórico junto, nota na conversa, chega como não lida pra quem recebe."""
    from app.routers.dashboard import _transfer
    from app.services import inbox_state
    from app.services.people import team_members

    _require_admin(user)
    member = db.get(User, user_id)
    if not member or member.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Pessoa não encontrada")
    target = next((p for p in team_members(db, tenant.id, only_active=True) if p.id == para and p.id != member.id), None)
    if target is None:
        return RedirectResponse(url="/equipe?erro=" + quote("Escolha pra quem passar os leads."), status_code=302)
    query = db.query(Lead).filter(Lead.tenant_id == tenant.id, Lead.assigned_user_id == member.id,
                                  Lead.deleted_at.is_(None), Lead.is_group.is_(False))
    if quais != "todos":
        terminal = [s.id for s in db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id) if s.is_won or s.is_lost]
        if terminal:
            query = query.filter((Lead.stage_id.is_(None)) | (Lead.stage_id.notin_(terminal)))
    moved = []
    for lead in query.all():
        _transfer(db, tenant, user, lead, target, "1" if trocar_numero else "")
        moved.append(lead.id)
        if len(moved) % 200 == 0:
            db.commit()
    db.commit()
    for lead_id in moved:
        inbox_state.mark_unread(db, target.id, lead_id)  # chega destacado no Inbox de quem recebeu
    db.commit()
    return RedirectResponse(url=f"/equipe?repassados={len(moved)}&para={quote(target.name)}", status_code=302)


@router.post("/equipe/{user_id}/{action}")
def team_action(
    user_id: str,
    action: str,
    repassar_leads: str = Form(""),
    remover_whatsapp: str = Form(""),
    confirmar: str = Form(""),
    peso: str = Form(""),
    db: Session = Depends(get_db),
    tenant: Tenant = Depends(current_tenant),
    user: User = Depends(current_user_required),
):
    _require_admin(user)
    member = db.get(User, user_id)
    if not member or member.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Pessoa não encontrada")
    if action == "aprovar" and member.pending_approval:
        member.pending_approval = False
        member.is_active = True
    elif action == "recusar" and member.pending_approval:
        db.delete(member)
        db.commit()
        return RedirectResponse(url="/equipe", status_code=302)
    elif action == "rodizio":
        if member.read_only:
            return RedirectResponse(url="/equipe?erro=" + quote("Acesso só de visualização não entra no rodízio."), status_code=302)
        if not member.accepting_leads and member.role == "admin":
            # admin fora do rodízio é o padrão: pra ligar precisa confirmar na tela
            if confirmar != "1":
                return RedirectResponse(url="/equipe?erro=" + quote("Confirme pra colocar um admin no rodízio."), status_code=302)
            member.rodizio_confirmed_at = datetime.datetime.utcnow()
        member.accepting_leads = not member.accepting_leads
    elif action == "metade" and not member.read_only:
        member.rodizio_half, member.rodizio_skip = not member.rodizio_half, False  # ½ rodízio: 1 lead a cada 2 vezes
    elif action == "peso" and not member.read_only:
        # % do rodízio: vazio ou 0 = parte igual; 1 a 100 = essa porcentagem (o ½ antigo deixa de valer)
        digits = "".join(ch for ch in peso if ch.isdigit())
        member.rodizio_peso = max(0, min(100, int(digits))) if digits else 0
        member.rodizio_half, member.rodizio_skip = False, False
    elif action == "folga" and not member.read_only:
        member.on_leave = not member.on_leave  # 🏖 de folga: sai do rodízio e as mensagens do WhatsApp dele vão pra quem está trabalhando
    elif action == "passar" and member.role != "admin" and not member.read_only:
        member.can_transfer = not member.can_transfer  # ↪ pode passar lead pra outro vendedor
    elif action == "ativo" and member.id != user.id:
        member.is_active = not member.is_active
    elif action == "remover" and member.id != user.id:
        _remove_member(db, tenant, member, bool(repassar_leads), bool(remover_whatsapp))
        return RedirectResponse(url="/equipe?salvo=1", status_code=302)
    elif action == "excluir" and member.removed_at:
        _purge_member(db, member)
        return RedirectResponse(url="/equipe?salvo=1", status_code=302)
    elif action == "restaurar" and member.removed_at:
        member.removed_at = None
        member.is_active = True
        member.accepting_leads = member.role != "admin"
    db.add(member)
    db.commit()
    return RedirectResponse(url="/equipe", status_code=302)


def _remove_member(db: Session, tenant: Tenant, member: User, reassign: bool, drop_whatsapp: bool) -> None:
    member.removed_at = datetime.datetime.utcnow()
    member.is_active = False  # não entra mais e sai do rodízio
    member.accepting_leads = False
    member.pending_approval = False
    db.add(member)
    db.commit()

    if reassign:
        from app.services import first_contact
        from app.services.distribution import _open_leads_by_user

        load = _open_leads_by_user(db, tenant.id)
        sellers = sorted((n for n in first_contact.seller_numbers(db, tenant.id) if n.owner_user_id != member.id),
                         key=lambda n: load.get(n.owner_user_id, 0))
        terminal = {s.id for s in db.query(PipelineStage).filter(PipelineStage.tenant_id == tenant.id) if s.is_won or s.is_lost}
        for lead in db.query(Lead).filter(
            Lead.tenant_id == tenant.id, Lead.assigned_user_id == member.id, Lead.deleted_at.is_(None)
        ):
            if lead.stage_id not in terminal:
                # rodízio entre os vendedores com WhatsApp conectado (o de menos leads da vez), e a conversa
                # passa pro WhatsApp de quem recebeu: o número de quem saiu não manda mais
                number = next(iter(sellers), None)
                if number is None:
                    assign_lead(db, lead)
                else:
                    lead.assigned_user_id = number.owner_user_id
                    load[number.owner_user_id] = load.get(number.owner_user_id, 0) + 1
                    sellers.sort(key=lambda n: load.get(n.owner_user_id, 0))
                    if lead.conversations:
                        handover.move_to(db, lead, number, f"{member.name} saiu da equipe")
                ownership.changed(db, lead, member.id, f"{member.name} saiu da equipe (rodízio)")
                db.commit()

    if drop_whatsapp:
        for number in db.query(WhatsAppNumber).filter(
            WhatsAppNumber.owner_user_id == member.id, WhatsAppNumber.is_active.is_(True)
        ):
            if number.provider == "uazapi":
                from app.services import uazapi_client

                for call in (uazapi_client.disconnect, uazapi_client.delete_instance):
                    try:
                        call(number.access_token)
                    except uazapi_client.UazapiError:
                        pass
            if number.provider == "evolution":
                for call in (evolution_client.logout, evolution_client.delete_instance):
                    try:
                        call(number.evolution_instance)
                    except evolution_client.EvolutionError:
                        pass
            number.is_active = False
            number.connection_state = "close"
            db.add(number)
        db.commit()


def _purge_member(db: Session, member: User) -> None:
    """Exclui de vez um usuário já removido. O que estava no nome dele continua no
    CRM, só que sem dono (leads ficam "sem vendedor", mensagens sem autor)."""
    uid = member.id
    db.query(Lead).filter(Lead.assigned_user_id == uid).update({Lead.assigned_user_id: None}, synchronize_session=False)
    db.query(Lead).filter(Lead.deleted_by_user_id == uid).update({Lead.deleted_by_user_id: None}, synchronize_session=False)
    db.query(Conversation).filter(Conversation.assigned_user_id == uid).update(
        {Conversation.assigned_user_id: None}, synchronize_session=False
    )
    db.query(Message).filter(Message.sender_user_id == uid).update({Message.sender_user_id: None}, synchronize_session=False)
    db.query(WhatsAppNumber).filter(WhatsAppNumber.owner_user_id == uid).update(
        {WhatsAppNumber.owner_user_id: None}, synchronize_session=False
    )
    db.delete(member)
    db.commit()


def _tenant_by_invite(db: Session, token: str) -> Tenant:
    tenant = db.query(Tenant).filter(Tenant.invite_token == token).first() if token else None
    if not tenant:
        raise HTTPException(status_code=404, detail="Link de convite inválido ou expirado. Peça um novo ao seu gestor.")
    return tenant


@router.get("/convite/{token}", response_class=HTMLResponse)
def invite_page(token: str, request: Request, db: Session = Depends(get_db)):
    tenant = _tenant_by_invite(db, token)
    return templates.TemplateResponse(request, "convite.html", {"tenant": tenant, "token": token, "error": None})


@router.post("/convite/{token}")
def invite_submit(
    token: str,
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    password2: str = Form(""),
    db: Session = Depends(get_db),
):
    tenant = _tenant_by_invite(db, token)
    email = "".join(email.lower().split())

    def error(msg: str):
        return templates.TemplateResponse(
            request, "convite.html", {"tenant": tenant, "token": token, "error": msg}, status_code=400
        )

    if len(password) < 6:
        return error("A senha precisa ter pelo menos 6 caracteres.")
    if password != password2:
        return error("As duas senhas não são iguais. Digite de novo.")
    member = db.query(User).filter(User.tenant_id == tenant.id, User.email == email).first()
    if member and not member.removed_at:
        return error("Já existe um login com esse e-mail. Use a tela de entrar.")
    if member is None:
        member = User(tenant_id=tenant.id, email=email)
    member.name, member.password_hash, member.role = name.strip(), hash_password(password), "agent"
    member.removed_at, member.is_active, member.pending_approval, member.accepting_leads = None, True, False, True
    db.add(member)
    db.commit()
    db.refresh(member)

    response = RedirectResponse(url="/whatsapp", status_code=302)
    response.set_cookie(
        SESSION_COOKIE_NAME, create_session_token(member.id, tenant.id), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 14
    )
    if DEBUG:  # sem subdomínio próprio ainda (onrender.com): lembra de qual cliente é
        response.set_cookie("debug_tenant", tenant.subdomain, httponly=True, samesite="lax")
    return response
