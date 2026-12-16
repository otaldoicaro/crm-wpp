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
