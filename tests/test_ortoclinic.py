"""Ortoclinic (ramo "odontologia", tema "ortoclinic"): frentes configuráveis, rótulos genéricos e cores do tema.
A Dra. Danielle (ramo "clinica") não pode mudar."""
import json

from app import db as dbmod
from app import themes
from app.models import Lead, PipelineStage, Tenant
from app.services import access, ficha_clinica as fc
from tests.conftest import make_tenant


def _login(client, sub, segment, theme):
    make_tenant(client, sub, segment=segment, theme=theme)
    H = {"Host": f"{sub}.localhost"}
    client.post("/login", data={"email": f"admin@{sub}.test", "password": "Senha12345!"}, headers=H)
    return H


def _tenant(sub):
    s = dbmod.SessionLocal()
    return s, s.query(Tenant).filter_by(subdomain=sub).first()


def test_frentes_do_ramo_e_da_danielle(client):
    _login(client, "orto1", "odontologia", "ortoclinic")
    _login(client, "dani1", "clinica", "clinica")
    s, orto = _tenant("orto1")
    _, dani = _tenant("dani1")
    assert fc.fronts(orto) == ["Avaliação Inicial", "Implantes", "Aparelho ortodôntico", "Limpeza", "Extração", "Lentes",
                               "Clareamento", "Outros procedimentos"]
    assert fc.fronts(dani) == ["Paciente particular", "Paciente modelo", "Mentoria"]  # não mudou
    assert fc.mentoria(orto) == "" and fc.mentoria(dani) == "Mentoria"
    assert "Lente de porcelana" in fc.options(orto)["procedimentos"] and "Full Face" in fc.options(dani)["procedimentos"]
    s.close()


def test_frente_pelo_nome_da_campanha(client):
    _login(client, "orto2", "odontologia", "ortoclinic")
    s, orto = _tenant("orto2")
    assert fc.guess("[Implante] t4-frio | Ortoclinic", orto) == "Implantes"
    assert fc.guess("Aparelho invisível - t3", orto) == "Aparelho ortodôntico"
    assert fc.guess("Lentes de contato dental", orto) == "Lentes"
    assert fc.guess("Extração de siso", orto) == "Extração"
    assert fc.guess("Ortoclinic | institucional", orto) == ""  # o nome da clínica não define a frente: o painel pergunta
    assert fc.guess("[MENTORIA] Mentoradas", orto) == ""
    assert fc.guess("[MENTORIA] Mentoradas") == "Mentoria"  # padrão antigo (sem cliente) igual ao de antes
    s.close()


def test_ficha_sem_mentoria_e_frente_invalida(client):
    H = _login(client, "orto3", "odontologia", "ortoclinic")
    s, orto = _tenant("orto3")
    stage = s.query(PipelineStage).filter_by(tenant_id=orto.id, name="Novo").first()
    lead = Lead(tenant_id=orto.id, name="L", phone="5500000000031", stage_id=stage.id)
    s.add(lead); s.commit(); lid = lead.id
    page = client.get(f"/leads/{lid}", headers=H)
    assert page.status_code == 200 and "Implantes" in page.text and "Valor da mentoria" not in page.text
    client.post(f"/leads/{lid}/ficha-clinica", headers=H, data={"frente": "Mentoria", "procura": "Limpeza"})  # não existe aqui
    s.expire_all(); assert s.get(Lead, lid).front == ""
    client.post(f"/leads/{lid}/ficha-clinica", headers=H, data={"frente": "Implantes", "procura": "Limpeza", "profissao": "x"})
    s.expire_all(); lead = s.get(Lead, lid)
    assert lead.front == "Implantes" and "profissao" not in json.loads(lead.profile)
    s.close()


def test_admin_edita_as_frentes(client):
    H = _login(client, "orto4", "odontologia", "ortoclinic")
    page = client.get("/configuracoes?aba=prazos", headers=H)
    assert "Frentes (serviços)" in page.text
    client.post("/configuracoes/ficha", headers=H, data={"frentes": "Implantes\nProtocolo\nImplantes", "procedimentos": "Implante", "objecoes": "Preço"})
    s, orto = _tenant("orto4")
    assert fc.fronts(orto) == ["Implantes", "Protocolo"]
    s.close()
    # a Dra. Danielle não ganha o campo nem consegue trocar as frentes
    Hd = _login(client, "dani4", "clinica", "clinica")
    assert "Frentes (serviços)" not in client.get("/configuracoes?aba=prazos", headers=Hd).text
    client.post("/configuracoes/ficha", headers=Hd, data={"frentes": "Qualquer", "procedimentos": "Full Face", "objecoes": "Preço"})
    s, dani = _tenant("dani4")
    assert fc.fronts(dani) == ["Paciente particular", "Paciente modelo", "Mentoria"]
    s.close()


def test_rotulos_e_etapas(client):
    H = _login(client, "orto5", "odontologia", "ortoclinic")  # (o cookie de login é um só: cada cliente pede logo depois de entrar)
    page = client.get("/acessos", headers=H)
    assert "Dono(a)" in page.text and "Doutora" not in page.text and "mentoradas" not in page.text
    Hd = _login(client, "dani5", "clinica", "clinica")
    page = client.get("/acessos", headers=Hd)
    assert page.status_code == 200 and "Doutora" in page.text and "mentoradas" in page.text
    s, orto = _tenant("orto5")
    names = [st.name for st in s.query(PipelineStage).filter_by(tenant_id=orto.id).order_by(PipelineStage.order)]
    assert names == ["Novo", "Em contato", "Qualificado", "Avaliação agendada", "Fechada", "Perdida"]
    assert "comercial_mentoria" not in access.profiles_for(orto) and "comercial_mentoria" in access.PROFILES
    s.close()


def test_tema_ortoclinic_e_menu_lateral_por_tema(client):
    H = _login(client, "orto6", "odontologia", "ortoclinic")
    home = client.get("/", headers=H)
    assert home.status_code == 200 and "icone-ortoclinic.png" in home.text and "--side-bg: #0A1850" in home.text
    assert "logo-ortoclinic.png" in client.get("/login", headers=H).text
    Hd = _login(client, "dani6", "clinica", "clinica")
    home = client.get("/", headers=Hd)
    assert home.status_code == 200 and "--side-bg" not in home.text  # o tema da Danielle segue com o padrão (grafite/laranja) do CSS
    assert "--side-bg" not in themes.theme_css(themes.THEMES["clinica"])


def test_relatorio_do_funil(client):
    import datetime
    from app.models import Appointment, CampaignSpend, UtmAttribution
    from app.segments import INVALID_REASON
    from app.services import relatorio_funil as rf

    H = _login(client, "orto7", "odontologia", "ortoclinic")
    s, orto = _tenant("orto7")
    assert "Resultado do funil" not in client.get("/dashboard", headers=H).text  # recurso só aparece quando ligado
    orto.features = (orto.features or "") or ",".join(__import__("app.features", fromlist=["x"]).DEFAULTS_BY_SEGMENT["odontologia"])
    orto.features += ",relatorio_funil"
    s.commit()
    client.post("/configuracoes/ficha", headers=H, data={"dentistas": "Dra. A\nDra. B", "procedimentos": "Implante", "objecoes": "Preço"})
    st = {x.name: x for x in s.query(PipelineStage).filter_by(tenant_id=orto.id)}
    now = datetime.datetime.utcnow()

    def mk(n, stage, camp="[Implante] t1", loss="", profile=None):
        lead = Lead(tenant_id=orto.id, name=f"P{n}", phone=f"55000000001{n:02d}", stage_id=st[stage].id, loss_reason=loss,
                    reached_order=0 if stage == "Perdida" else st[stage].order, created_at=now, profile=json.dumps(profile or {}))
        s.add(lead); s.flush()
        if camp:
            s.add(UtmAttribution(lead_id=lead.id, utm_campaign=camp))
        return lead

    mk(1, "Novo"); mk(2, "Avaliação agendada"); mk(3, "Perdida", loss=INVALID_REASON); mk(4, "Perdida", loss="Fora do perfil / região")
    mk(5, "Novo", camp="")  # orgânico: fora da conta da agência
    sold = mk(6, "Fechada", profile={"dentista": "Dra. A", "valor_tratamento": 8000.0})
    s.add(Appointment(tenant_id=orto.id, lead_id=sold.id, at=now, status="veio"))
    s.add(CampaignSpend(tenant_id=orto.id, platform="meta", campaign="[Implante] t1", date=now.date(), spend=500.0))
    s.commit()
    page = client.get("/dashboard?date_range=30d", headers=H)
    assert page.status_code == 200 and "Resultado do funil" in page.text
    assert "Leads - agência: 5\n" in page.text and "Leads - clínica: 4\n" in page.text  # (o inválido sai da clínica)
    assert "*Agendamento: 2 (50%)" in page.text and "*Comparecimento: 1 (25%)" in page.text and "Leads de fora: 1 (25%)" in page.text
    assert "Dra. A: R$8.000,00" in page.text and "Dra. B: R$0,00" in page.text and "*TICKET MÉDIO: R$8.000,00" in page.text
    assert "Valor leads: R$100,00" in page.text  # 500 ÷ 5 leads da agência
    assert "Resultado do funil" in client.get("/dashboard?aba=trafego", headers=H).text  # também na aba Tráfego
    # período lançado à mão
    client.post("/dashboard/relatorio-manual", headers=H, data={"periodo": "01/12 a 21/12", "invest": "1.464,05", "leads_ag": "53",
                "leads_cl": "39", "fora": "2", "agend": "19", "comp": "11", "fech": "0", "dentistas": "Dra. A: 0"})
    page = client.get("/dashboard", headers=H)
    assert "Período: 01/12 a 21/12" in page.text and "Investimento: R$1.464,05" in page.text and "Valor leads: R$27,62" in page.text
    assert "Leads de fora: 2 (5%)" in page.text and "*Agendamento: 19 (49%)" in page.text and "*Comparecimento: 11 (28%)" in page.text
    s.close()


def test_filtro_trafego_pago(client):
    import datetime
    from app.models import UtmAttribution
    from app.services import channels

    H = _login(client, "orto8", "odontologia", "ortoclinic")
    s, orto = _tenant("orto8")
    assert "Tráfego pago (Meta + Google)" not in client.get("/dashboard", headers=H).text  # só aparece com o recurso ligado
    orto.features = (orto.features or "") + ",filtro_trafego_pago"
    s.commit()
    assert "Tráfego pago (Meta + Google)" in client.get("/dashboard", headers=H).text
    st = s.query(PipelineStage).filter_by(tenant_id=orto.id, name="Novo").first()
    now = datetime.datetime.utcnow()
    for n, (src, camp) in enumerate([("facebook", "c1"), ("google", "c2"), ("", "")]):
        lead = Lead(tenant_id=orto.id, name=f"T{n}", phone=f"5500000002{n:02d}", stage_id=st.id, created_at=now)
        s.add(lead); s.flush()
        if src:
            s.add(UtmAttribution(lead_id=lead.id, utm_source=src, utm_campaign=camp))
    s.commit()
    leads = s.query(Lead).filter(Lead.tenant_id == orto.id).all()
    assert sorted(l.name for l in leads if channels.lead_matches(l, "trafego", {})) == ["T0", "T1"]
    assert channels.spend_matches("x", "meta", "trafego") and channels.spend_matches("x", "google", "trafego")
    assert not channels.spend_matches("x", "bing", "trafego")
    assert client.get("/dashboard?canal=trafego", headers=H).status_code == 200
    s.close()
