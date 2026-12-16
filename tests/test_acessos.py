"""🔐 Segurança dos perfis de acesso: cada perfil é testado batendo direto nas rotas (como um invasor faria),
não só olhando a tela. Marcadores de texto em mensagens/anotações que NÃO podem aparecer pra cada perfil."""
import datetime
import re

import pytest

from app import db as dbmod
from app.models import (Appointment, Conversation, Lead, LeadComment, Message, Notification, PipelineStage, Tenant, User,
                        WhatsAppNumber)
from app.services import access
from tests.conftest import make_tenant

SUB = "acs"
PASS = "Senha-Forte-12345"
H = {"Host": f"{SUB}.localhost"}
SINCE_LOCAL = "2026-12-01"
OLD, NEW = datetime.datetime(2026, 11, 20, 15), datetime.datetime(2026, 12, 5, 15)  # UTC


@pytest.fixture(scope="module")
def world(client):
    tid = make_tenant(client, SUB)
    admin = {"email": f"admin@{SUB}.test", "password": "Senha12345!"}
    client.post("/login", data=admin, headers=H)
    for key, nm in (("comercial", "c1"), ("comercial_nova", "c2"), ("comercial_mentoria", "c3"), ("social", "s1"), ("dona", "d1")):
        r = client.post("/acessos/novo", headers=H, follow_redirects=False,
                        data={"name": nm, "email": f"{nm}@{SUB}.test", "password": PASS, "perfil": key, "desde": SINCE_LOCAL})
        assert r.status_code == 303 and "Acesso+criado" in r.headers["location"], r.headers["location"]
    s = dbmod.SessionLocal()
    stage = s.query(PipelineStage).filter_by(tenant_id=tid, name="Novo").first()
    num = WhatsAppNumber(tenant_id=tid, label="clinica", phone_number="+5500000000000")
    s.add(num); s.flush()
    ids = {}

    def lead(key, front, created, msgs, phone):
        ld = Lead(tenant_id=tid, name=f"Paciente {key}", phone=phone, front=front, stage_id=stage.id, created_at=created,
                  last_inbound_at=msgs[-1][1], last_outbound_at=msgs[-1][1])
        s.add(ld); s.flush()
        cv = Conversation(tenant_id=tid, lead_id=ld.id, whatsapp_number_id=num.id, last_message_at=msgs[-1][1])
        s.add(cv); s.flush()
        for body, when, media in msgs:
            m = Message(conversation_id=cv.id, direction="in", body=body, created_at=when, media_id="mid" if media else "")
            s.add(m); s.flush()
            if media:
                ids["media_" + body] = m.id
        ids[key] = ld.id
        return ld

    lead("part", "Paciente particular", datetime.datetime(2026, 11, 10),
         [("SEGREDO-ANTIGO-PART", OLD, True), ("VISIVEL-NOVO-PART", NEW, False)], "5500000000011")
    lead("ment", "Mentoria", datetime.datetime(2026, 12, 3), [("VISIVEL-NOVO-MENT", NEW, False)], "5500000000012")
    lead("ment_old", "Mentoria", datetime.datetime(2026, 10, 1), [("SEGREDO-ANTIGO-MENT", OLD, False)], "5500000000013")
    s.add(LeadComment(tenant_id=tid, lead_id=ids["part"], body="NOTA-ANTIGA-PART", created_at=OLD))
    s.add(LeadComment(tenant_id=tid, lead_id=ids["part"], body="NOTA-NOVA-PART", created_at=NEW))
    s.commit()
    users = {u.name: u.id for u in s.query(User).filter_by(tenant_id=tid)}
    for nm in ("c1", "c2", "c3", "s1", "d1"):
        s.add(Notification(tenant_id=tid, user_id=users[nm], kind="recado", lead_id=ids["part"], title="AVISO-PART", created_at=NEW))
        s.add(Notification(tenant_id=tid, user_id=users[nm], kind="recado", lead_id=ids["ment"], title="AVISO-MENT", created_at=NEW))
    s.commit(); s.close()
    return ids


def login(client, nm):
    client.cookies.clear()
    r = client.post("/login", data={"email": f"{nm}@{SUB}.test", "password": PASS}, headers=H, follow_redirects=False)
    assert r.status_code == 302, nm
    return nm


def texts(client, ids, paths):
    out = {}
    for p in paths:
        r = client.get(p, headers=H, follow_redirects=False)
        out[p] = (r.status_code, r.text if r.status_code == 200 else "")
    return out


def blob(client, ids, extra=()):
    paths = ["/", "/inbox", f"/inbox/{ids['part']}", f"/inbox/{ids['ment']}", f"/inbox/{ids['ment_old']}", f"/leads/{ids['part']}",
             f"/leads/{ids['ment']}", f"/leads/{ids['ment_old']}", "/busca?q=SEGREDO", "/busca?q=VISIVEL", "/busca?q=NOTA", "/busca?q=ANTIGO",
             "/notificacoes", "/nav-contadores", "/arquivados", "/agendamentos", "/tarefas", "/recados",
             f"/inbox-atualizar?lead={ids['part']}", f"/inbox-atualizar?lead={ids['ment_old']}", *extra]
    res = texts(client, ids, paths)
    return res, "\n".join(t for _, t in res.values())


def test_comercial_completo_ve_tudo(client, world):
    login(client, "c1")
    res, text = blob(client, world)
    assert "SEGREDO-ANTIGO-PART" in text and "VISIVEL-NOVO-MENT" in text and "NOTA-ANTIGA-PART" in text


def test_comercial_nova_so_ve_a_partir_da_data(client, world):
    login(client, "c2")
    res, text = blob(client, world)
    for proibido in ("SEGREDO-ANTIGO-PART", "SEGREDO-ANTIGO-MENT", "NOTA-ANTIGA-PART"):
        assert proibido not in text, proibido
    assert "VISIVEL-NOVO-PART" in text and "NOTA-NOVA-PART" in text
    # lead que só tem conversa antiga: nem abre
    assert res[f"/leads/{world['ment_old']}"][0] in (302, 303, 307, 403, 404)
    assert res[f"/inbox/{world['ment_old']}"][0] != 200 or "SEGREDO-ANTIGO-MENT" not in res[f"/inbox/{world['ment_old']}"][1]


def test_mentoria_so_ve_frente_mentoria(client, world):
    login(client, "c3")
    res, text = blob(client, world)
    assert "VISIVEL-NOVO-PART" not in text and "SEGREDO-ANTIGO-PART" not in text and "NOTA-NOVA-PART" not in text
    assert "AVISO-PART" not in text
    assert "VISIVEL-NOVO-MENT" in text or "SEGREDO-ANTIGO-MENT" in text  # vê as da frente dela, com histórico
    assert res[f"/leads/{world['part']}"][0] in (302, 303, 307, 403, 404)
    assert client.get(f"/media/{world['media_SEGREDO-ANTIGO-PART']}", headers=H).status_code == 404


def test_social_nao_ve_nada_de_paciente(client, world):
    login(client, "s1")
    res, text = blob(client, world)
    for proibido in ("SEGREDO", "VISIVEL", "NOTA-", "AVISO-", "Paciente part", "Paciente ment"):
        assert proibido not in text, proibido
    assert client.get(f"/media/{world['media_SEGREDO-ANTIGO-PART']}", headers=H).status_code in (403, 404)
    assert client.get("/", headers=H, follow_redirects=False).headers["location"].startswith("/dashboard?aba=criativos")


def test_ficha_da_comercial_nova_nao_mostra_nem_apaga_anotacao_antiga(client, world):
    sdb = dbmod.SessionLocal()
    ld = sdb.get(Lead, world["part"]); ld.profile = '{"notas": "ANOTACAO-DA-FICHA-ANTIGA"}'; sdb.commit()
    login(client, "c2")
    assert "ANOTACAO-DA-FICHA-ANTIGA" not in client.get(f"/leads/{world['part']}", headers=H).text
    client.post(f"/leads/{world['part']}/ficha-clinica", headers=H, data={"frente": "Paciente particular", "procura": "Full Face"})
    sdb.expire_all(); assert "ANOTACAO-DA-FICHA-ANTIGA" in sdb.get(Lead, world["part"]).profile
    login(client, "c1")
    assert "ANOTACAO-DA-FICHA-ANTIGA" in client.get(f"/leads/{world['part']}", headers=H).text
    sdb.close()


def test_midia_da_comercial_nova_antes_da_data_nao_abre(client, world):
    login(client, "c2")
    assert client.get(f"/media/{world['media_SEGREDO-ANTIGO-PART']}", headers=H).status_code == 404


def test_doutora_le_mas_nao_altera_nem_abre_o_perigoso(client, world):
    login(client, "d1")
    _, text = blob(client, world)
    assert "SEGREDO-ANTIGO-PART" in text  # vê tudo
    for p in ("/whatsapp", "/equipe", "/configuracoes", "/acessos", "/prazos"):
        assert client.get(p, headers=H, follow_redirects=False).status_code in (302, 403), p
    r = client.post(f"/leads/{world['part']}/ficha-clinica", headers=H, data={"frente": "Mentoria"}, follow_redirects=False)
    assert r.status_code in (303, 403)
    s = dbmod.SessionLocal(); assert s.get(Lead, world["part"]).front == "Paciente particular"; s.close()


def _routes():
    from app.main import app
    out = []
    for r in app.routes:
        if hasattr(r, "methods") and hasattr(r, "path"):
            for m in r.methods - {"HEAD", "OPTIONS"}:
                out.append((m, re.sub(r"\{[^}]+\}", "x", r.path)))
    return sorted(set(out))


@pytest.mark.parametrize("nm,profile", [("c1", "comercial"), ("c2", "comercial_nova"), ("c3", "comercial_mentoria"), ("s1", "social"), ("d1", "dona")])
def test_toda_rota_fora_da_lista_do_perfil_e_recusada(client, world, nm, profile):
    """Percorre TODAS as rotas do sistema: o que a lista do perfil não permite nunca devolve 200."""
    login(client, nm)
    bad = []
    for method, path in _routes():
        if path.startswith(("/static", "/webhooks", "/go", "/convite", "/admin", "/internal", "/health", "/privacidade", "/login", "/logout")):
            continue
        if access.allowed(profile, method, path, ""):
            continue
        r = client.request(method, path, headers=H, follow_redirects=False)
        if r.status_code not in (302, 303, 307, 403):
            bad.append((method, path, r.status_code))
    assert not bad, bad


def test_painel_so_pra_admin_da_agencia(client, world):
    for nm in ("c1", "c2", "c3", "s1", "d1"):
        login(client, nm)
        assert client.get("/acessos", headers=H, follow_redirects=False).status_code in (302, 403)
        r = client.post("/acessos/novo", headers=H, data={"name": "x", "email": "x@x.com", "password": PASS, "perfil": "comercial"}, follow_redirects=False)
        assert r.status_code in (302, 403)
    s = dbmod.SessionLocal(); assert s.query(User).filter_by(email="x@x.com").count() == 0; s.close()


# tabela FIXA (escrita à mão, independente do código): o que cada perfil nunca pode abrir, nem digitando o endereço
NUNCA = {
    "comercial": [("GET", "/whatsapp"), ("GET", "/whatsapp/x/qr"), ("POST", "/whatsapp/x/remover"), ("GET", "/equipe"), ("POST", "/equipe/niveis"),
                  ("GET", "/configuracoes"), ("POST", "/configuracoes/gatilhos"), ("GET", "/auditoria"), ("GET", "/acessos"), ("POST", "/acessos/novo"),
                  ("GET", "/dashboard?aba=trafego"), ("GET", "/dashboard?aba=integracoes"), ("GET", "/dashboard?aba=clientes"),
                  ("POST", "/dashboard/meta-contas"), ("POST", "/leads/excluir-em-massa"), ("GET", "/inbox-equipe"), ("GET", "/prazos")],
    "social": [("GET", "/"), ("GET", "/inbox"), ("GET", "/leads/x"), ("GET", "/busca?q=abc"), ("GET", "/media/x"), ("GET", "/notificacoes"),
               ("GET", "/agendamentos"), ("GET", "/whatsapp"), ("GET", "/equipe"), ("GET", "/configuracoes"), ("GET", "/acessos"),
               ("GET", "/dashboard?aba=comercial"), ("GET", "/dashboard?aba=trafego"), ("GET", "/dashboard"), ("POST", "/leads/novo"),
               ("GET", "/inbox-atualizar"), ("GET", "/auditoria")],
    "dona": [("GET", "/whatsapp"), ("GET", "/whatsapp/x/qr"), ("GET", "/equipe"), ("GET", "/configuracoes"), ("GET", "/acessos"), ("GET", "/prazos"),
             ("POST", "/leads/x/reply"), ("POST", "/leads/x/stage"), ("POST", "/acessos/novo"),
             # tráfego é só da agência: a doutora nem vê que existe
             ("GET", "/dashboard?aba=trafego"), ("GET", "/dashboard?aba=trafego&visao=cliente"), ("GET", "/dashboard?aba=criativos"),
             ("GET", "/dashboard?aba=mql"), ("GET", "/dashboard?aba=clientes"), ("POST", "/dashboard/metas"), ("POST", "/dashboard/quebra-meta"),
             ("POST", "/dashboard/frente-campanha")],
}
NUNCA["comercial_nova"] = NUNCA["comercial_mentoria"] = NUNCA["comercial"]
SEMPRE = {  # e o que precisa continuar abrindo (senão o bloqueio "funciona" derrubando o CRM inteiro)
    "comercial": [("GET", "/inbox"), ("GET", "/busca?q=abc"), ("GET", "/"), ("GET", "/dashboard?aba=comercial"), ("GET", "/agendamentos")],
    "social": [("GET", "/dashboard?aba=criativos"), ("GET", "/meu-perfil")],
    "dona": [("GET", "/inbox"), ("GET", "/dashboard?aba=comercial"), ("GET", "/auditoria"), ("GET", "/")],
}
SEMPRE["comercial_nova"] = SEMPRE["comercial_mentoria"] = SEMPRE["comercial"]


@pytest.mark.parametrize("nm,profile", [("c1", "comercial"), ("c2", "comercial_nova"), ("c3", "comercial_mentoria"), ("s1", "social"), ("d1", "dona")])
def test_tabela_fixa_do_que_nunca_e_permitido(client, world, nm, profile):
    s = dbmod.SessionLocal()
    if not s.query(User).filter_by(email=f"{nm}@{SUB}.test", is_active=True).first():  # (a remoção do c1 em outro teste)
        s.close(); pytest.skip("pessoa removida por outro teste")
    s.close()
    login(client, nm)
    for method, path in NUNCA[profile]:
        r = client.request(method, path, headers=H, follow_redirects=False)
        assert r.status_code in (302, 303, 307, 403), (profile, method, path, r.status_code)
        if r.status_code in (302, 303, 307):
            assert not r.headers["location"].startswith(path.split("?")[0] + "?") or path.startswith("/dashboard"), (profile, path, r.headers["location"])
    for method, path in SEMPRE[profile]:
        r = client.request(method, path, headers=H, follow_redirects=False)
        assert r.status_code in (200, 404), (profile, method, path, r.status_code)  # 404 = lead de teste "x" que não existe


def test_painel_valida_e_remove(client, world):
    client.cookies.clear()
    client.post("/login", data={"email": f"admin@{SUB}.test", "password": "Senha12345!"}, headers=H)
    r = client.post("/acessos/novo", headers=H, follow_redirects=False, data={"name": "n", "email": "curta@x.com", "password": "123", "perfil": "comercial"})
    assert "senha" in r.headers["location"].lower()
    r = client.post("/acessos/novo", headers=H, follow_redirects=False, data={"name": "n", "email": "nova@x.com", "password": PASS, "perfil": "comercial_nova"})
    assert "data+de+in" in r.headers["location"]  # nova sem data não cria
    s = dbmod.SessionLocal(); person = s.query(User).filter_by(email="c1@acs.test").first()
    client.post(f"/acessos/{person.id}/remover", headers=H)
    s.expire_all(); assert s.get(User, person.id).is_active is False; s.close()
    client.cookies.clear()
    assert client.post("/login", data={"email": "c1@acs.test", "password": PASS}, headers=H, follow_redirects=False).status_code != 302


def test_outro_cliente_sem_o_recurso_nao_muda(client):
    make_tenant(client, "sem", segment="agencia", theme="junta", email="admin@sem.test")
    H2 = {"Host": "sem.localhost"}
    client.cookies.clear()
    client.post("/login", data={"email": "admin@sem.test", "password": "Senha12345!"}, headers=H2)
    assert client.get("/acessos", headers=H2, follow_redirects=False).status_code == 403
    assert client.get("/configuracoes", headers=H2).status_code == 200

