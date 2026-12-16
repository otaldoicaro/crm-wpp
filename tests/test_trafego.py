"""🚨 Alerta de diferença Meta x WhatsApp e 🎬 hook/retenção por anúncio (só pro CRM com os recursos)."""
import datetime

import pytest

from app import db as dbmod
from app.models import CampaignSpend, Lead, PipelineStage, UtmAttribution
from app.services import meta_spend, quebra_meta
from tests.conftest import make_tenant

SUB, PASS = "trf", "Senha-Forte-12345"
H = {"Host": f"{SUB}.localhost"}
ADMIN = {"email": f"admin@{SUB}.test", "password": "Senha12345!"}


def test_regra_do_limite():
    assert quebra_meta.check(10, 10, 20) is None
    assert quebra_meta.check(10, 8, 20) is None          # 20% exato não alerta
    assert quebra_meta.check(10, 7, 20)["more"] == "Meta contou mais"
    assert quebra_meta.check(4, 9, 20)["more"] == "WhatsApp tem mais"
    assert quebra_meta.check(3, 1, 20) is None           # amostra pequena demais
    assert quebra_meta.check(0, 0, 20) is None


def test_leitura_dos_campos_de_video_e_seguidores():
    row = {"video_thruplay_watched_actions": [{"action_type": "video_view", "value": "12"}],
           "actions": [{"action_type": "video_view", "value": "40"}, {"action_type": "follow", "value": "3"},
                       {"action_type": "instagram_profile_follow_v2", "value": "2"}]}
    assert meta_spend._video(row, "video_thruplay_watched_actions") == 12
    assert meta_spend._video(row, "video_p100_watched_actions") == 0
    assert meta_spend._action(row, "video_view") == 40
    assert meta_spend._action(row, *meta_spend.FOLLOW_TYPES) == 5


@pytest.fixture(scope="module")
def world(client):
    tid = make_tenant(client, SUB)
    s = dbmod.SessionLocal()
    stage = s.query(PipelineStage).filter_by(tenant_id=tid, name="Novo").first()
    day = datetime.date.today()
    for ad, conv in (("ad1", 10), ("ad2", 10)):
        s.add(CampaignSpend(tenant_id=tid, platform="meta", source="meta_api", date=day, campaign="Camp A", adset="Conj " + ad,
                            ad="Anuncio " + ad, campaign_id="c1", adset_id="s" + ad, ad_id=ad, spend=50.0, impressions=1000,
                            clicks=30, meta_conversations=conv, video_3s=300, video_thruplay=120, follows=4))
    # ad1: 4 pessoas no WhatsApp (diferença de 60%); ad2: 10 pessoas (bate)
    for ad, n in (("ad1", 4), ("ad2", 10)):
        for i in range(n):
            ld = Lead(tenant_id=tid, name=f"{ad}-{i}", phone=f"55000{ad}{i:03d}", stage_id=stage.id)
            s.add(ld); s.flush()
            s.add(UtmAttribution(lead_id=ld.id, ad_id=ad))
    s.commit(); s.close()
    return tid


def login(client, email, password):
    client.cookies.clear()
    assert client.post("/login", data={"email": email, "password": password}, headers=H, follow_redirects=False).status_code == 302


def test_painel_mostra_alerta_so_no_conjunto_que_diverge(client, world):
    login(client, **ADMIN)
    html = client.get("/dashboard?aba=trafego&date_range=30d", headers=H).text
    assert "Diferença acima de 20%" in html
    assert "Conj ad1" in html and html.count("Conjunto</td>") == 1   # só o conjunto do ad1
    assert "Hook, retenção e seguidores" in html and "30,0%" in html and "40,0%" in html


def test_limite_editavel_so_pelo_admin_e_limitado(client, world):
    login(client, **ADMIN)
    assert client.post("/dashboard/quebra-meta", headers=H, data={"limite": "80"}, follow_redirects=False).status_code == 302
    assert "Diferença acima" not in client.get("/dashboard?aba=trafego&date_range=30d", headers=H).text  # 60% < 80%
    client.post("/dashboard/quebra-meta", headers=H, data={"limite": "1"})  # abaixo do mínimo vira 5%
    assert quebra_meta.limit(dbmod.SessionLocal(), world) == 5.0
    client.post("/dashboard/quebra-meta", headers=H, data={"limite": ""})  # vazio volta ao padrão
    assert quebra_meta.limit(dbmod.SessionLocal(), world) == 20.0


def test_outros_perfis_nao_veem_nem_mudam_o_alerta(client, world):
    login(client, **ADMIN)
    for nm, key in (("c1", "comercial"), ("s1", "social"), ("d1", "dona")):
        client.post("/acessos/novo", headers=H, data={"name": nm, "email": f"{nm}@{SUB}.test", "password": PASS, "perfil": key, "desde": "2026-12-01"})
    for nm in ("c1", "s1", "d1"):
        login(client, f"{nm}@{SUB}.test", PASS)
        r = client.post("/dashboard/quebra-meta", headers=H, data={"limite": "50"}, follow_redirects=False)
        assert r.status_code in (302, 303, 307, 403), nm
        assert quebra_meta.limit(dbmod.SessionLocal(), world) == 20.0, nm
    for nm in ("c1", "s1"):  # comercial e social não abrem a aba de tráfego
        login(client, f"{nm}@{SUB}.test", PASS)
        r = client.get("/dashboard?aba=trafego", headers=H, follow_redirects=False)
        assert r.status_code != 200 or "Diferença" not in r.text
    login(client, "s1@trf.test", PASS)  # social vê hook e retenção nos criativos, sem paciente
    html = client.get("/dashboard?aba=criativos", headers=H).text
    assert "Hook" in html and "Retenção" in html and "ad1-0" not in html and "Diferença" not in html


def test_outro_cliente_sem_os_recursos_nao_muda(client):
    client.cookies.clear()
    make_tenant(client, "trf2", segment="agencia", theme="junta")
    h2 = {"Host": "trf2.localhost"}
    client.cookies.clear()
    client.post("/login", data={"email": "admin@trf2.test", "password": "Senha12345!"}, headers=h2)
    html = client.get("/dashboard?aba=trafego", headers=h2).text
    assert "alerta-quebra" not in html and "hook-retencao" not in html
    assert client.post("/dashboard/quebra-meta", headers=h2, data={"limite": "30"}, follow_redirects=False).status_code == 403
    s = dbmod.SessionLocal()
    from app.models import Tenant
    assert meta_spend._wants_extra(s, s.query(Tenant).filter_by(subdomain="trf2").first()) is False
    assert meta_spend._wants_extra(s, s.query(Tenant).filter_by(subdomain=SUB).first()) is True


# ---------- 🎯 frente por campanha ----------
def test_frente_pelo_nome_da_campanha():
    from app.services import ficha_clinica as fc

    assert fc.guess("[MENTORIA] Mentoradas | Leads") == "Mentoria"
    assert fc.guess("Pacientes modelo - dezembro") == "Paciente modelo"
    assert fc.guess("Camp A") == ""


def test_painel_pergunta_a_frente_e_vale_pros_proximos_leads(client, world):
    from app.models import Tenant
    from app.services import ficha_clinica as fc

    login(client, **ADMIN)
    html = client.get("/dashboard?aba=trafego&date_range=30d", headers=H).text
    assert "Não foi possível identificar a frente de 1 campanha" in html and "Camp A" in html
    # confirma: os leads sem frente dessa campanha são preenchidos
    r = client.post("/dashboard/frente-campanha", headers=H, data={"nome": "Camp A", "frente": "Paciente modelo"}, follow_redirects=False)
    assert r.status_code == 302
    s = dbmod.SessionLocal()
    tid = s.query(Tenant).filter_by(subdomain=SUB).first().id
    assert s.query(Lead).filter(Lead.tenant_id == tid, Lead.front == "Paciente modelo").count() == 0  # leads do teste não têm utm_campaign
    # lead novo da campanha entra marcado
    stage = s.query(PipelineStage).filter_by(tenant_id=tid, name="Novo").first()
    ld = Lead(tenant_id=tid, name="novo", phone="5500099990001", stage_id=stage.id)
    s.add(ld); s.flush()
    s.add(UtmAttribution(lead_id=ld.id, utm_campaign="camp a  "))
    s.commit(); s.refresh(ld)
    assert fc.apply_to_lead(s, ld) is True and ld.front == "Paciente modelo"
    ld2 = Lead(tenant_id=tid, name="manual", phone="5500099990002", stage_id=stage.id, front="Mentoria")
    s.add(ld2); s.flush(); s.add(UtmAttribution(lead_id=ld2.id, utm_campaign="Camp A")); s.commit(); s.refresh(ld2)
    assert fc.apply_to_lead(s, ld2) is False and ld2.front == "Mentoria"  # quem já tem frente não é trocado
    s.close()
    # o filtro por frente no tráfego só conta leads dela
    html = client.get("/dashboard?aba=trafego&date_range=30d&frente=Mentoria", headers=H).text
    assert '<td class="num">20</td><td class="num">1</td>' in html  # 20 conversas do Meta x 1 pessoa da frente Mentoria


def test_frente_campanha_so_o_admin_da_agencia_muda(client, world):
    for nm in ("c1", "s1", "d1"):
        login(client, f"{nm}@{SUB}.test", PASS)
        r = client.post("/dashboard/frente-campanha", headers=H, data={"nome": "Camp B", "frente": "Mentoria"}, follow_redirects=False)
        assert r.status_code in (302, 303, 307, 403), nm
    from app.models import Tenant
    from app.services import ficha_clinica as fc

    s = dbmod.SessionLocal()
    assert "camp b" not in fc.campaign_map(s.query(Tenant).filter_by(subdomain=SUB).first())
    client.cookies.clear()
    make_tenant(client, "trf3", segment="agencia", theme="junta")
    h3 = {"Host": "trf3.localhost"}
    client.post("/login", data={"email": "admin@trf3.test", "password": "Senha12345!"}, headers=h3)
    assert client.post("/dashboard/frente-campanha", headers=h3, data={"nome": "x", "frente": "Mentoria"}, follow_redirects=False).status_code == 403
    assert "frente-campanha" not in client.get("/dashboard?aba=trafego", headers=h3).text


# ---------- 👀 duas visões ----------
def test_doutora_nao_abre_nada_de_trafego(client, world):
    login(client, f"d1@{SUB}.test", PASS)
    for q in ("", "&visao=trafego", "&visao=cliente"):
        r = client.get("/dashboard?aba=trafego&date_range=30d" + q, headers=H, follow_redirects=False)
        assert r.status_code in (302, 303, 307, 403), q
        assert "Investido" not in r.text and "Conj ad1" not in r.text
    html = client.get("/dashboard", headers=H).text  # a visão geral comercial dela não tem tráfego nem menu de tráfego
    assert "Campanhas" not in html and "Metas" not in html and "Criativos" not in html and "R$ 1.169" not in html


def test_agencia_ve_a_completa_por_padrao_e_alterna(client, world):
    login(client, **ADMIN)
    full = client.get("/dashboard?aba=trafego&date_range=30d", headers=H).text
    assert "Visão do tráfego (completa)" in full and "alerta-quebra" in full
    simple = client.get("/dashboard?aba=trafego&date_range=30d&visao=cliente", headers=H).text
    assert "O que cada frente trouxe" in simple and "alerta-quebra" not in simple


def test_visoes_nao_aparecem_em_outro_cliente(client):
    client.cookies.clear()
    h3 = {"Host": "trf3.localhost"}
    client.post("/login", data={"email": "admin@trf3.test", "password": "Senha12345!"}, headers=h3)
    html = client.get("/dashboard?aba=trafego&visao=cliente", headers=h3).text
    assert "O que cada frente trouxe" not in html and "Visão do cliente" not in html
