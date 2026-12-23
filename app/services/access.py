"""🔐 Perfis de acesso (recurso "acesso_por_perfil"). Tudo é conferido NO SERVIDOR, em três camadas:

1. Rotas (access_guard em main.py): cada perfil tem uma lista do que pode abrir; o resto é recusado (403), mesmo
   digitando o endereço na mão. A doutora tem lista de proibidas (QR do WhatsApp, equipe, configurações...).
2. Dados (filtro automático em TODA consulta ao banco da pessoa logada): a frente (Mentoria) e a data de início
   ("só a partir de…") entram em qualquer SELECT de lead, conversa, mensagem, anotação, agenda, tarefa e aviso.
   Por isso conversa, busca, notificações, áudios/fotos (/media) e a atualização automática da tela já nascem filtrados.
3. Tela: o que a pessoa não pode ver nem aparece (menu).

Perfis (User.access_profile; vazio = o jeito antigo do CRM, sem restrição extra):
  agencia            admin com tudo, inclusive tráfego e este painel
  dona               vê tudo do comercial (só leitura), menos tráfego e o que dá poder de mudar acesso (QR, equipe, configurações)
  comercial          conversas, funil, agenda
  comercial_nova     idem, mas só o que aconteceu a partir de User.access_from
  comercial_mentoria idem, mas só leads da frente Mentoria
  social             só criativos/Instagram (nada de lead nem conversa)
Quem é de perfil restrito guarda role "admin" no banco (pra enxergar o número compartilhado da clínica), então
a trava de verdade é a lista de rotas + o filtro de dados acima, testados em tests/test_acessos.py."""

from __future__ import annotations

import contextvars
import dataclasses
import datetime
from typing import Optional

from sqlalchemy import event, false, or_, select
from sqlalchemy.orm import Session, with_loader_criteria

PROFILES = {
    "agencia": "Agência (admin, vê tudo e gerencia acessos)",
    "dona": "Doutora (vê tudo, só leitura)",
    "comercial": "Comercial (conversas, funil e agenda)",
    "comercial_nova": "Comercial nova (só a partir da data de início)",
    "comercial_mentoria": "Comercial das mentoradas (só a frente Mentoria)",
    "social": "Social media (criativos e Instagram)",
}


def profiles_for(tenant) -> dict:
    """Perfis que este cliente usa, com o nome do dono(a) do ramo (ex: "Doutora" na harmonização, "Dono(a)" na odontologia).
    "Comercial das mentoradas" só existe onde há frente de mentoria."""
    from app import segments
    from app.services import ficha_clinica

    seg = segments.segment_for(tenant)
    out = dict(PROFILES)
    out["dona"] = f"{seg.get('owner_label', 'Doutora')} (vê tudo, só leitura)"
    if not ficha_clinica.mentoria(tenant):
        out.pop("comercial_mentoria", None)
    return out


RESTRICTED = ("comercial", "comercial_nova", "comercial_mentoria", "social")
MENTORIA = "Mentoria"

# o que cada perfil pode abrir. ("/x" = o caminho e tudo que começa com "/x/"; "=/" = só a página inicial)
_COMMERCIAL = ("=/", "/inbox", "/inbox-atualizar", "/leads", "/busca", "/agendamentos", "/arquivados", "/tarefas", "/notificacoes",
               "/nav-contadores", "/media", "/mensagens", "/respostas", "/meu-perfil", "/recados", "/lixeira", "/logout")
_COMMERCIAL_DENY = ("/leads/excluir-em-massa", "/leads/transferir-lote")  # (/leads/novo e as ações de cada lead valem)
_DASH_COMMERCIAL = ("", "comercial")  # abas do /dashboard que o comercial pode abrir
_SOCIAL = ("/meu-perfil", "/logout", "/criativos", "/instagram-perfil", "/nav-contadores")
_SOCIAL_DASH = ("criativos",)
_DONA_DENY = ("/whatsapp", "/equipe", "/equipes", "/configuracoes", "/prazos", "/acessos", "/admin", "/dashboard/meta",
              "/dashboard/whatsapp", "/me/rodizio", "/dashboard/quebra-meta", "/dashboard/frente-campanha", "/dashboard/relatorio-manual")
# tráfego (gasto, campanhas, criativos pagos, metas) é só da agência: a doutora nem vê que existe
_DONA_DASH_DENY = ("trafego", "criativos", "mql", "clientes")
PUBLIC = ("/login", "/static", "/health", "/webhooks", "/go", "/convite", "/privacidade", "/internal")  # têm a própria proteção


@dataclasses.dataclass(frozen=True)
class Scope:
    front: str = ""  # só leads desta frente
    since: Optional[datetime.datetime] = None  # só o que aconteceu a partir daqui (UTC)
    nothing: bool = False  # nenhum lead/conversa (social media)


_scope: contextvars.ContextVar = contextvars.ContextVar("access_scope", default=None)


def set_scope(scope: Optional[Scope]):
    return _scope.set(scope)


def reset_scope(token) -> None:
    _scope.reset(token)


def profile_of(user) -> str:
    """Perfil que vale pra esta pessoa. Vazio se o cliente não usa o recurso (ou a pessoa não tem perfil)."""
    from app import features

    profile = getattr(user, "access_profile", "") or ""
    if profile not in PROFILES or user is None or not features.has(getattr(user, "tenant", None), "acesso_por_perfil"):
        return ""
    return profile


def scope_for(user) -> Optional[Scope]:
    profile = profile_of(user)
    if profile == "social":
        return Scope(nothing=True)
    if profile == "comercial_mentoria":
        from app.services import ficha_clinica

        front = ficha_clinica.mentoria(getattr(user, "tenant", None))
        return Scope(front=front) if front else Scope(nothing=True)  # sem frente de mentoria: nunca "tudo"
    if profile == "comercial_nova":
        # sem data cadastrada = nada liberado (nunca "tudo" por esquecimento)
        return Scope(since=user.access_from) if user.access_from else Scope(nothing=True)
    return None


def _under(path: str, prefixes) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes if not p.startswith("="))


def allowed(profile: str, method: str, path: str, aba: str = "") -> bool:
    """A pessoa deste perfil pode abrir/enviar pra esta rota? Perfil vazio/agencia: sempre (as regras antigas continuam)."""
    if _under(path, PUBLIC):
        return True
    if profile in ("", "agencia"):
        return True
    if profile == "dona":
        if path == "/dashboard" and aba in _DONA_DASH_DENY:
            return False
        return not path.startswith(_DONA_DENY) or path.startswith("/inbox-equipe")  # (só leitura: o read_only_guard já recusa envios)
    if profile == "social":
        if path == "/dashboard":
            return method == "GET" and aba in _SOCIAL_DASH
        return _under(path, _SOCIAL)
    # comerciais
    if path == "/dashboard":
        return method == "GET" and aba in _DASH_COMMERCIAL
    if path in _COMMERCIAL_DENY:
        return False
    return path == "/" or _under(path, _COMMERCIAL)


def _visible_leads(scope: Scope):
    """Condição (sobre Lead) dos leads que este escopo enxerga."""
    from app.models import Lead

    conds = []
    if scope.front:
        conds.append(Lead.front == scope.front)
    if scope.since is not None:
        conds.append(or_(Lead.created_at >= scope.since, Lead.last_inbound_at >= scope.since, Lead.last_outbound_at >= scope.since))
    return conds


def criteria(scope: Scope) -> list:
    """with_loader_criteria de cada tabela que guarda dado de lead."""
    from app.models import Appointment, Conversation, Lead, LeadComment, LeadTask, Message, Notification

    if scope.nothing:
        return [with_loader_criteria(m, false(), include_aliases=True)
                for m in (Lead, Conversation, Message, LeadComment, Appointment, LeadTask, Notification)]
    lead_ids = select(Lead.id).where(*_visible_leads(scope))
    out = []
    lead_cond = _visible_leads(scope)
    if lead_cond:
        out.append(with_loader_criteria(Lead, lead_cond[0] if len(lead_cond) == 1 else _and(lead_cond), include_aliases=True))
    for model in (Conversation, LeadComment, Appointment, LeadTask):
        out.append(with_loader_criteria(model, model.lead_id.in_(lead_ids), include_aliases=True))
    out.append(with_loader_criteria(Notification, or_(Notification.lead_id.is_(None), Notification.lead_id.in_(lead_ids)), include_aliases=True))
    conv_ids = select(Conversation.id).where(Conversation.lead_id.in_(lead_ids))
    out.append(with_loader_criteria(Message, Message.conversation_id.in_(conv_ids), include_aliases=True))
    if scope.since is not None:
        out.append(with_loader_criteria(Message, Message.created_at >= scope.since, include_aliases=True))
        out.append(with_loader_criteria(Conversation, Conversation.last_message_at >= scope.since, include_aliases=True))
        out.append(with_loader_criteria(LeadComment, LeadComment.created_at >= scope.since, include_aliases=True))
        out.append(with_loader_criteria(Notification, Notification.created_at >= scope.since, include_aliases=True))
    return out


def _and(conds):
    from sqlalchemy import and_

    return and_(*conds)


@event.listens_for(Session, "do_orm_execute")
def _apply_scope(state) -> None:
    scope = _scope.get()
    if scope is None or not state.is_select:
        return
    state.statement = state.statement.options(*criteria(scope))
