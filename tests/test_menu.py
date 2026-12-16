"""🧭 Menu lateral por perfil, filtros rápidos do funil e gaveta do lead (só no CRM com o recurso)."""
import datetime

import pytest

from app import db as dbmod
from app.models import Conversation, Lead, Message, PipelineStage, UtmAttribution, WhatsAppNumber
from app.services import publico
from tests.conftest import make_tenant

SUB, PASS = "mnu", "Senha-Forte-12345"
H = {"Host": f"{SUB}.localhost"}
ADMIN = {"email": f"admin@{SUB}.test", "password": "Senha12345!"}


def login(client, email, password=PASS):
    client.cookies.clear()
    assert client.post("/login", data={"email": email, "password": password}, headers=H, follow_redirects=False).status_code == 302


def test_publico_pelo_nome_da_campanha():
    assert publico.of("ML | captação | paciente particular | env-wpp | ig | t4-frio | br") == "frio"
    assert publico.of("ML | captação | paciente particular | env-wpp | ig | t3-envt | br") == "quente"
    assert publico.of("ML | black | mentoradas") == ""   # "env-wpp" sozinho não é público quente


@pytest.fixture(scope="module")
def world(client):
    tid = make_tenant(client, SUB)
    login(client, **{"email": ADMIN["email"], "password": ADMIN["password"]})
    for nm, key in (("c1", "comercial"), ("d1", "dona"), ("s1", "social")):
        client.post("/acessos/novo", headers=H, data={"name": nm, "email": f"{nm}@{SUB}.test", "password": PASS, "perfil": key, "desde": "2026-12-01"})
    s = dbmod.SessionLocal()
    stages = {st.name: st.id for st in s.query(PipelineStage).filter_by(tenant_id=tid)}
    num = WhatsAppNumber(tenant_id=tid, label="x", phone_number="+5500000000000"); s.add(num); s.flush()
    now = datetime.datetime.utcnow()

    def lead(name, stage, camp, answered):
        ld = Lead(tenant_id=tid, name=name, phone="55" + str(abs(hash(name)))[:10], stage_id=stages[stage], created_at=now,
                  last_inbound_at=now, last_outbound_at=(now + datetime.timedelta(minutes=5)) if answered else None)
        s.add(ld); s.flush()
        s.add(UtmAttribution(lead_id=ld.id, utm_campaign=camp))
        cv = Conversation(tenant_id=tid, lead_id=ld.id, whatsapp_number_id=num.id, last_message_at=now); s.add(cv); s.flush()
        s.add(Message(conversation_id=cv.id, direction="in", body="oi", created_at=now))

    lead("LEAD-FRIO-SEM-RESP", "Novo", "ML | x | t4-frio | br", False)
    lead("LEAD-QUENTE-RESP", "Qualificado", "ML | x | t3-envt | br", True)
    lead("LEAD-AGENDADA", "Agendada", "ML | y", True)
    s.commit(); s.close()
    return tid


def page(client, path):
    return client.get(path, headers=H).text


def test_filtros_rapidos(client, world):
    login(client, **ADMIN)
    cases = {"": ("LEAD-FRIO-SEM-RESP", "LEAD-QUENTE-RESP", "LEAD-AGENDADA"), "resposta": ("LEAD-FRIO-SEM-RESP",), "mql": ("LEAD-QUENTE-RESP",),
             "sql": ("LEAD-AGENDADA",), "frio": ("LEAD-FRIO-SEM-RESP",), "quente": ("LEAD-QUENTE-RESP",)}
    names = {"LEAD-FRIO-SEM-RESP", "LEAD-QUENTE-RESP", "LEAD-AGENDADA"}
    for key, shown in cases.items():
        html = page(client, "/?date_range=30d" + (f"&filtro={key}" if key else ""))
        for n in names:
            assert (n in html) == (n in shown), (key, n)


def test_menu_de_cada_perfil(client, world):
    login(client, **ADMIN)
    html = page(client, "/")
    for item in ("Campanhas", "Metas", "Criativos", "Integrações", "Acessos", "Conversas", "Leads"):
        assert item in html.split("</aside>")[0], item
    for email in (f"c1@{SUB}.test", f"d1@{SUB}.test"):  # comercial e doutora: nem sabem que existe tráfego
        login(client, email)
        side = page(client, "/").split("</aside>")[0]
        assert "<aside" in side and "Leads" in side and "Conversas" in side
        for oculto in ("Campanhas", "Metas", "Criativos", "Integrações", "Acessos", "Equipe", "Configurações", "Tráfego"):
            assert oculto not in side, (email, oculto)
    login(client, f"s1@{SUB}.test")
    side = page(client, "/dashboard?aba=criativos").split("</aside>")[0]
    assert "Criativos" in side and "Leads" not in side and "Conversas" not in side and "Campanhas" not in side


def test_gaveta_e_autosave_so_com_o_recurso(client, world):
    login(client, **ADMIN)
    assert 'id="drawer"' in page(client, "/") and "quick-filters" in page(client, "/")
    client.cookies.clear()
    make_tenant(client, "mnu2", segment="agencia", theme="junta")
    h2 = {"Host": "mnu2.localhost"}
    client.post("/login", data={"email": "admin@mnu2.test", "password": "Senha12345!"}, headers=h2)
    html = client.get("/?filtro=frio", headers=h2).text
    assert 'id="drawer"' not in html and "quick-filters" not in html and '<aside class="side"' not in html and "<header" in html


def test_coluna_sem_conversa_so_aparece_com_lead(client, world):
    login(client, **ADMIN)
    html = page(client, "/")
    assert "<h3>Lead sem conversa</h3>" not in html and "<h3>Novo</h3>" in html   # vazia: some; as outras ficam
    assert "Mais filtros" in html
    s = dbmod.SessionLocal()
    st = s.query(PipelineStage).filter_by(tenant_id=world, name="Lead sem conversa").first()
    if st is None:  # a etapa nasce na 1ª vez que um lead sem conversa chega
        st = PipelineStage(tenant_id=world, name="Lead sem conversa", order=-1); s.add(st); s.flush()
    s.add(Lead(tenant_id=world, name="SEM-CONVERSA-X", phone="5511900000001", stage_id=st.id)); s.commit(); s.close()
    assert "<h3>Lead sem conversa</h3>" in page(client, "/") and "SEM-CONVERSA-X" in page(client, "/")  # com lead, aparece


# ---------- 📸 Instagram ----------
def test_instagram_cruza_meta_business_com_o_gerenciador(client, world, monkeypatch):
    from app.models import CampaignSpend, Tenant
    from app.services import instagram_perfil as ig

    today = datetime.date.today()
    answers = {
        "followers_count": {"followers_count": 1000, "username": "perfil_teste"},
        "follower_count": {"data": [{"values": [{"end_time": f"{(today + datetime.timedelta(days=1)).isoformat()}T08:00:00+0000", "value": 10},
                                                 {"end_time": f"{today.isoformat()}T08:00:00+0000", "value": 4}]}]},
        "reach": {"data": [{"values": [{"end_time": f"{(today + datetime.timedelta(days=1)).isoformat()}T08:00:00+0000", "value": 500}]}]},
    }

    def fake_get(url, params=None):
        if url.endswith("/insights"):
            return answers[params["metric"]]
        if url.endswith("/instagram_accounts"):
            return {"data": [{"id": "999", "username": "perfil_teste"}]}
        return answers["followers_count"]

    monkeypatch.setattr(ig, "_get", fake_get)
    monkeypatch.setattr(ig, "META_ADS_ACCESS_TOKEN", "x")
    s = dbmod.SessionLocal()
    t = s.query(Tenant).filter_by(subdomain=SUB).first()
    t.meta_ad_accounts = "123"
    s.add(CampaignSpend(tenant_id=t.id, platform="meta", source="meta_api", date=today, campaign="c", ad_id="a", follows=3))
    s.commit()
    assert ig.sync_tenant(s, t) == ig.DAYS
    d = ig.build(s, t, 7)
    assert d["followers"] == 1000 and d["new"] == 14 and d["ads"] == 3 and d["organic"] == 11 and d["reach"] == 500
    assert d["series"][-1]["followers"] == 1000 and d["series"][-2]["followers"] == 990   # de trás pra frente
    s.close()


def test_instagram_erro_do_meta_vira_aviso_e_acesso_por_perfil(client, world, monkeypatch):
    from app.services import instagram_perfil as ig
    from app.services.meta_spend import MetaError

    monkeypatch.setattr(ig, "_get", lambda *a, **k: (_ for _ in ()).throw(MetaError("sem permissão")))
    monkeypatch.setattr(ig, "META_ADS_ACCESS_TOKEN", "x")
    login(client, **ADMIN)
    assert client.post("/instagram-perfil/atualizar", headers=H, follow_redirects=False).status_code == 303
    html = page(client, "/instagram-perfil")
    assert "sem permissão" in html and "instagram_manage_insights" in html and "Atualizar agora" in html
    for email, esperado in ((f"s1@{SUB}.test", 200), (f"d1@{SUB}.test", 200), (f"c1@{SUB}.test", 403)):
        login(client, email)
        r = client.get("/instagram-perfil", headers=H, follow_redirects=False)
        assert r.status_code in ((302, 303, 307, 403) if esperado == 403 else (200,)), email
        assert "Atualizar agora" not in r.text      # só a agência atualiza
        assert client.post("/instagram-perfil/atualizar", headers=H, follow_redirects=False).status_code in (302, 303, 307, 403) and \
            client.post("/instagram-perfil/atualizar", headers=H, follow_redirects=False).status_code != 303
    login(client, f"s1@{SUB}.test")
    side = page(client, "/instagram-perfil").split("</aside>")[0]
    assert "Instagram" in side and "Leads" not in side


def test_instagram_nao_existe_em_outro_cliente(client):
    client.cookies.clear()
    h2 = {"Host": "mnu2.localhost"}
    client.post("/login", data={"email": "admin@mnu2.test", "password": "Senha12345!"}, headers=h2)
    assert client.get("/instagram-perfil", headers=h2).status_code == 404
