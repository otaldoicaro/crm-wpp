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
    assert home.status_code == 200 and "icone-ortoclinic.png" in home.text and "--side-bg: #12267A" in home.text
    assert "logo-ortoclinic.png" in client.get("/login", headers=H).text
    Hd = _login(client, "dani6", "clinica", "clinica")
    home = client.get("/", headers=Hd)
    assert home.status_code == 200 and "--side-bg" not in home.text  # o tema da Danielle segue com o padrão (grafite/laranja) do CSS
    assert "--side-bg" not in themes.theme_css(themes.THEMES["clinica"])
