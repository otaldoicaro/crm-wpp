import json
from app import db as dbmod
from app.models import Lead, PipelineStage, Tenant
from tests.conftest import make_tenant


def _login(client, sub):
    make_tenant(client, sub)
    H = {"Host": f"{sub}.localhost"}
    client.post("/login", data={"email": f"admin@{sub}.test", "password": "Senha12345!"}, headers=H)
    return H


def test_ficha_salva_e_listas_editaveis(client):
    H = _login(client, "fch")
    s = dbmod.SessionLocal()
    tid = s.query(Tenant).filter_by(subdomain="fch").first().id
    lead = Lead(tenant_id=tid, name="L", phone="5500000000009", stage_id=s.query(PipelineStage).filter_by(tenant_id=tid, name="Novo").first().id)
    s.add(lead); s.commit(); lid = lead.id
    page = client.get(f"/leads/{lid}", headers=H)
    assert page.status_code == 200 and "O que ela procura" in page.text and "Valor da mentoria" in page.text
    r = client.post(f"/leads/{lid}/ficha-clinica", headers=H, follow_redirects=False,
                    data={"frente": "Mentoria", "procura": "Full Face", "objecao": "Preço", "valor_consulta": "350,00",
                          "profissao": "Biomédica", "valor_mentoria": "12.000,00", "notas": "quer quinta"})
    assert r.status_code == 302
    s.expire_all(); lead = s.get(Lead, lid)
    d = json.loads(lead.profile)
    assert lead.front == "Mentoria" and d["procura"] == "Full Face" and d["valor_consulta"] == 350.0 and d["valor_mentoria"] == 12000.0
    # lista editável: adiciona "Lábios", tira "Toxina"; o valor já salvo continua valendo
    client.post("/configuracoes/ficha", headers=H, data={"procedimentos": "Full Face\nLábios\nOutro", "objecoes": "Preço\nMedo"})
    page = client.get(f"/leads/{lid}", headers=H)
    assert "Lábios" in page.text and ">Toxina<" not in page.text
    # opção inventada fora da lista não é aceita
    client.post(f"/leads/{lid}/ficha-clinica", headers=H, data={"frente": "Mentoria", "procura": "Qualquer coisa"})
    s.expire_all(); assert json.loads(s.get(Lead, lid).profile)["procura"] == "Full Face"  # a inventada não entra
    s.close()
