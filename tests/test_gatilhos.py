from app import db as dbmod
from app.models import WhatsAppNumber, Lead, PipelineStage, StageTrigger, Tenant, Conversation
from app.services import triggers
from tests.conftest import make_tenant


def test_match_ignora_variaveis_acento_e_caixa():
    t = "O valor da consulta é {valor}. Para confirmar, é preciso pagar o sinal de {sinal}."
    assert triggers.matches(t, "o VALOR da consulta é R$ 350. Para confirmar, e preciso pagar o sinal de R$ 100.")
    assert not triggers.matches(t, "Olá, tudo bem?")
    assert not triggers.matches("{valor}", "qualquer coisa")  # sem texto fixo
    assert not triggers.matches("ok", "ok")  # curto demais


def test_gatilho_avanca_so_pra_frente(client):
    tid = make_tenant(client, "gat")
    s = dbmod.SessionLocal()
    try:
        t = s.get(Tenant, tid)
        st = {x.name: x for x in s.query(PipelineStage).filter_by(tenant_id=tid)}
        s.add_all([StageTrigger(tenant_id=tid, name="Sinal", text="Para confirmar a consulta pague o sinal de {valor}", stage_id=st["Agendada"].id),
                   StageTrigger(tenant_id=tid, name="Confirmou", text="Recebemos o seu sinal, consulta confirmada!", stage_id=st["Fechada"].id)])
        lead = Lead(tenant_id=tid, name="x", phone="5500000000001", stage_id=st["Em contato"].id)
        num = WhatsAppNumber(tenant_id=tid, label="n", phone_number="+5500000000000")
        s.add_all([lead, num]); s.flush(); s.add(Conversation(lead_id=lead.id, tenant_id=tid, whatsapp_number_id=num.id)); s.commit()
        assert triggers.on_outbound(s, lead, "Para confirmar a consulta pague o sinal de R$ 100") is True
        s.flush(); s.refresh(lead); assert lead.stage.name == "Agendada"
        assert triggers.on_outbound(s, lead, "Para confirmar a consulta pague o sinal de R$ 100") is False  # já está
        assert triggers.on_outbound(s, lead, "recebemos o seu SINAL, consulta confirmada!") is True
        s.flush(); s.refresh(lead); assert lead.stage.name == "Fechada"
        assert triggers.on_outbound(s, lead, "Para confirmar a consulta pague o sinal de R$ 100") is False  # nunca volta
    finally:
        s.close()


def test_outro_ramo_nao_dispara(client):
    tid = make_tenant(client, "agj", segment="agencia", theme="junta")
    s = dbmod.SessionLocal()
    try:
        st = s.query(PipelineStage).filter_by(tenant_id=tid, name="Qualificado").first()
        s.add(StageTrigger(tenant_id=tid, name="x", text="texto bem comprido de teste", stage_id=st.id))
        lead = Lead(tenant_id=tid, name="y", phone="5500000000002", stage_id=s.query(PipelineStage).filter_by(tenant_id=tid, name="Em atendimento").first().id)
        s.add(lead); s.commit()
        assert triggers.on_outbound(s, lead, "texto bem comprido de teste") is False  # recurso não está ligado
    finally:
        s.close()


def test_tela_e_rota_de_gatilhos(client):
    make_tenant(client, "tela")
    H = {"Host": "tela.localhost"}
    client.post("/login", data={"email": "admin@tela.test", "password": "Senha12345!"}, headers=H)
    page = client.get("/configuracoes?aba=mensagens", headers=H)
    assert page.status_code == 200 and "Mensagens-gatilho" in page.text
    s = dbmod.SessionLocal()
    stage = s.query(PipelineStage).join(Tenant, Tenant.id == PipelineStage.tenant_id).filter(Tenant.subdomain == "tela", PipelineStage.name == "Agendada").first()
    r = client.post("/configuracoes/gatilhos", headers=H, follow_redirects=False,
                    data={"novo_nome_1": "Sinal", "novo_texto_1": "Pague o sinal de {valor} para confirmar", "novo_etapa_1": stage.id})
    assert r.status_code == 302
    assert s.query(StageTrigger).filter_by(name="Sinal", stage_id=stage.id).count() == 1
    s.close()
    # cliente de outro ramo nem vê a tela
    make_tenant(client, "outro", segment="agencia", theme="junta", email="admin@outro.test")
    H2 = {"Host": "outro.localhost"}
    client.post("/login", data={"email": "admin@outro.test", "password": "Senha12345!"}, headers=H2)
    assert "Mensagens-gatilho" not in client.get("/configuracoes?aba=mensagens", headers=H2).text
    assert client.post("/configuracoes/gatilhos", headers=H2, data={}, follow_redirects=False).status_code == 403
