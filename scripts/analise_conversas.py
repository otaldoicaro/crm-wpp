"""📊 Análise das conversas de UM cliente num período (padrão: últimos 30 dias). SÓ LÊ: não muda nada no CRM.

Responde: por que o cliente não responde, em que horário as conversas acontecem, tempo de resposta do
cliente e dos vendedores, e o que mais pesa na conversão (funil, origem, vendedor, 1ª resposta, tentativas).
Não mostra telefone nem o texto das conversas; só números agregados (e o nome dos vendedores).

No terminal do VPS (fora do horário de pico, a leitura é pesada):
    docker exec -i crm-app python -m scripts.analise_conversas conexao          # últimos 30 dias
    docker exec -i crm-app python -m scripts.analise_conversas conexao 60       # últimos 60 dias
"""

import datetime
import os
import re
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.getcwd())  # pasta do CRM (no Docker, /app)

from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.models import Conversation, Lead, Message, Tenant
from app.services.after_hours import is_open
from app.timeutil import to_local

AUTO_WINDOW = datetime.timedelta(minutes=3)  # mensagem nossa logo após a automática = ainda é a automática
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
FAIXAS_1A = [(5, "até 5 min"), (15, "5–15 min"), (60, "15–60 min"), (240, "1–4 h"), (1440, "4–24 h"), (10**9, "mais de 24 h")]

# o que a ÚLTIMA mensagem do vendedor falava (pra ver em que ponto a conversa esfriou)
TEMAS = [
    ("preço / parcela", r"\b(r\$|valor|parcela|entrada|\d+\s*x\b|financi|simula)"),
    ("pediu documento / dados", r"\b(cpf|rg\b|cnh|documento|comprovante|renda|nome completo|data de nascimento)"),
    ("convidou pra visita", r"\b(visita|vir (na|a) loja|passar aqui|agendar|agendamento|horario|te esperamos|aguardamos)"),
    ("perguntou da troca", r"\b(troca|seu carro|carro na troca|avalia)"),
    ("mandou foto/vídeo/detalhes", r"\b(foto|video|vídeo|link|segue|detalhes|km\b|quilometragem)"),
    ("perguntou se ainda tem interesse", r"\b(ainda tem interesse|ainda esta|ainda está|conseguiu ver|conseguiu|retorno|me avise|qualquer duvida|qualquer dúvida)"),
]


def norm(text: str) -> str:
    text = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "—"


def dur(minutes) -> str:
    if minutes is None:
        return "—"
    if minutes < 1:
        return "<1 min"
    if minutes < 60:
        return f"{minutes:.0f} min"
    if minutes < 1440:
        return f"{minutes / 60:.1f} h"
    return f"{minutes / 1440:.1f} dias"


def resumo(valores: list) -> str:
    if not valores:
        return "sem dados"
    v = sorted(valores)
    p = lambda q: v[min(len(v) - 1, int(q * (len(v) - 1)))]
    return f"mediana {dur(statistics.median(v))} · média {dur(statistics.mean(v))} · 75% até {dur(p(.75))} · 90% até {dur(p(.9))}  (n={len(v)})"


def faixa(minutos: float) -> str:
    for limite, nome in FAIXAS_1A:
        if minutos <= limite:
            return nome
    return FAIXAS_1A[-1][1]


def titulo(texto: str) -> None:
    print(f"\n{'=' * 78}\n{texto}\n{'=' * 78}")


def origem(lead: Lead) -> str:
    a = lead.attribution
    if a and a.ctwa_clid or (a and a.ad_id):
        return "Anúncio Meta (clique pro WhatsApp)"
    if a and (a.gclid or a.tracking_code):
        return "Google Ads"
    if a and (a.utm_source or a.fbclid):
        return f"Site/formulário ({a.utm_source or 'meta'})"
    return {"whatsapp": "WhatsApp direto", "site_form": "Formulário/site"}.get(lead.source, lead.source or "outro")


def main() -> None:
    if len(sys.argv) < 2:
        print("Use: python -m scripts.analise_conversas <identificador> [dias]")
        return
    quem = sys.argv[1]
    dias = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    db = SessionLocal()
    try:
        tenant = db.query(Tenant).filter(Tenant.subdomain == quem).first()
        if not tenant:
            print(f"Cliente '{quem}' não encontrado.")
            return
        agora = datetime.datetime.utcnow()
        desde = agora - datetime.timedelta(days=dias)
        leads = (db.query(Lead).options(joinedload(Lead.stage), joinedload(Lead.assigned_user), joinedload(Lead.attribution))
                 .filter(Lead.tenant_id == tenant.id, Lead.created_at >= desde, Lead.deleted_at.is_(None),
                         Lead.is_group.is_(False), Lead.no_mirror.is_(False), Lead.tag != "outro").all())
        ids = [l.id for l in leads]
        msgs_por_lead = defaultdict(list)
        for i in range(0, len(ids), 500):
            conv_ids = {c.id: c.lead_id for c in db.query(Conversation.id, Conversation.lead_id)
                        .filter(Conversation.lead_id.in_(ids[i:i + 500])).all()}
            if not conv_ids:
                continue
            for m in (db.query(Message).filter(Message.conversation_id.in_(list(conv_ids))).order_by(Message.created_at)):
                if m.call_dir:
                    continue  # ligação não é mensagem
                msgs_por_lead[conv_ids[m.conversation_id]].append(m)

        print(f"📊 {tenant.name} — leads criados nos últimos {dias} dias (desde {to_local(desde):%d/%m/%Y})")
        print(f"Horário da loja no CRM: {tenant.business_hours}")
        print(f"Leads analisados: {len(leads)} (sem grupos, lixeira, contatos 'outro' nem conversas não espelhadas)")

        tempos_cliente, tempos_vend = [], []          # minutos
        tempos_cliente_h, tempos_vend_h = defaultdict(list), defaultdict(list)  # por hora do dia em que a pergunta foi feita
        resp_vend_aberto, resp_vend_fechado = [], []
        por_vend = defaultdict(lambda: {"leads": 0, "ganho": 0, "perdido": 0, "primeira": [], "tempos": [], "sem_resp": 0, "msgs": 0})
        chegada_h, chegada_d = Counter(), Counter()
        msg_in_h, msg_out_h = Counter(), Counter()
        grupos = defaultdict(lambda: Counter())       # (dimensão, valor) -> contadores
        classes = Counter()
        classes_origem = defaultdict(Counter)
        ultimo_tema = Counter()
        tentativas_vs_resp = defaultdict(lambda: [0, 0])  # nº de msgs humanas antes da 1ª resposta -> [leads, responderam]
        msgs_ganho, msgs_perdido = [], []
        dias_fechar = []
        perda = Counter()
        sem_resposta_agora = []
        fora_horario = Counter()
        primeira_h = defaultdict(lambda: [0, 0, 0])   # faixa -> [leads, ganhos, cliente respondeu]
        audio_cliente = [0, 0]
        parcelado = Counter()

        for lead in leads:
            ms = msgs_por_lead.get(lead.id, [])
            etapa = lead.stage
            ganho = bool(etapa and etapa.is_won)
            perdido = bool(etapa and etapa.is_lost)
            vend = lead.assigned_user.name if lead.assigned_user else "(sem vendedor)"
            org = origem(lead)
            auto_em = [t for t in (lead.auto_hello_at, lead.after_hours_at) if t]

            def automatica(m):
                return m.direction == "out" and any(abs(m.created_at - t) <= AUTO_WINDOW for t in auto_em)

            entradas = [m for m in ms if m.direction == "in"]
            humanas = [m for m in ms if m.direction == "out" and not automatica(m)]
            chegada = lead.created_at
            loc = to_local(chegada)
            chegada_h[loc.hour] += 1
            chegada_d[loc.weekday()] += 1
            aberto = is_open(tenant, chegada)
            fora_horario["dentro" if aberto else "fora"] += 1
            for m in entradas:
                msg_in_h[to_local(m.created_at).hour] += 1
            for m in humanas:
                msg_out_h[to_local(m.created_at).hour] += 1

            # --- 1ª resposta humana
            primeira = None
            if humanas:
                primeira = max(0.0, (humanas[0].created_at - chegada).total_seconds() / 60)
            fx = faixa(primeira) if primeira is not None else "nunca respondemos"
            primeira_h[fx][0] += 1
            primeira_h[fx][1] += int(ganho)
            primeira_h[fx][2] += int(bool(entradas and (not humanas or entradas[-1].created_at > humanas[0].created_at)))
            vv = por_vend[vend]
            vv["leads"] += 1
            vv["ganho"] += int(ganho)
            vv["perdido"] += int(perdido)
            vv["msgs"] += len(humanas)
            if primeira is not None:
                vv["primeira"].append(primeira)
            else:
                vv["sem_resp"] += 1

            # --- tempos de resposta (alterna cliente/vendedor)
            esperando_desde, esperando_quem = None, None
            for m in ms:
                if m.direction == "in":
                    if esperando_quem == "cliente" and esperando_desde:
                        t = (m.created_at - esperando_desde).total_seconds() / 60
                        tempos_cliente.append(t)
                        tempos_cliente_h[to_local(esperando_desde).hour].append(t)
                    if esperando_quem != "vendedor":
                        esperando_desde, esperando_quem = m.created_at, "vendedor"
                elif not automatica(m):
                    if esperando_quem == "vendedor" and esperando_desde:
                        t = (m.created_at - esperando_desde).total_seconds() / 60
                        tempos_vend.append(t)
                        vv["tempos"].append(t)
                        tempos_vend_h[to_local(esperando_desde).hour].append(t)
                        (resp_vend_aberto if is_open(tenant, esperando_desde) else resp_vend_fechado).append(t)
                    if esperando_quem != "cliente":
                        esperando_desde, esperando_quem = m.created_at, "cliente"

            # --- por que não respondeu: classificação do estado final
            ultima = ms[-1] if ms else None
            ultima_humana = humanas[-1] if humanas else None
            if ganho:
                classe = "✅ Ganho"
            elif not ms:
                classe = "Sem nenhuma mensagem no CRM"
            elif not entradas:
                classe = "Cliente NUNCA respondeu (só mandamos)" if humanas else "Só recebeu a mensagem automática (ninguém do time chamou)"
            elif not humanas:
                classe = "Cliente falou e NINGUÉM do time respondeu"
            elif ultima.direction == "in" and (agora - ultima.created_at) > datetime.timedelta(hours=24):
                classe = "Cliente falou por último e ficou sem resposta (>24h)"
            elif ultima.direction == "in":
                classe = "Aguardando nossa resposta (<24h)"
            elif perdido:
                classe = "Perdido (cliente parou de responder ou desistiu)"
            else:
                classe = "Cliente parou de responder depois da nossa última mensagem"
            classes[classe] += 1
            classes_origem[org][classe] += 1
            if classe.startswith(("Cliente parou", "Perdido", "Cliente NUNCA")) and ultima_humana:
                texto = norm(ultima_humana.body)
                tema = next((n for n, rx in TEMAS if re.search(rx, texto)), "outro assunto / mensagem curta")
                if ultima_humana.media_type:
                    tema = f"mandou {ultima_humana.media_type} (sem texto)" if not texto.strip() else tema
                ultimo_tema[tema] += 1
            if classe.startswith(("Cliente falou e NINGUÉM", "Cliente falou por último")):
                sem_resposta_agora.append(lead)

            # --- tentativas x resposta
            if humanas:
                antes = [m for m in humanas if not entradas or m.created_at < entradas[0].created_at]
                n = min(len(antes), 6)
                tentativas_vs_resp[n][0] += 1
                tentativas_vs_resp[n][1] += int(bool(entradas))

            # --- conversão
            for dim, val in (("origem", org), ("vendedor", vend), ("chegada", "dentro do horário" if aberto else "fora do horário")):
                grupos[dim][(val, "leads")] += 1
                grupos[dim][(val, "respondeu")] += int(bool(entradas))
                grupos[dim][(val, "ganho")] += int(ganho)
            if ganho:
                msgs_ganho.append(len(ms))
            elif perdido:
                msgs_perdido.append(len(ms))
            if ganho and lead.closed_at:
                dias_fechar.append((lead.closed_at - lead.created_at).total_seconds() / 86400)
            if perdido:
                perda[lead.loss_reason or "(sem motivo informado)"] += 1
            audio_cliente[0] += sum(1 for m in entradas if m.media_type == "audio")
            audio_cliente[1] += len(entradas)
            if lead.pay_mode:
                parcelado[(lead.pay_mode, "leads")] += 1
                parcelado[(lead.pay_mode, "ganho")] += int(ganho)

        total = len(leads) or 1
        # ---------------------------------------------------------------- relatório
        titulo("1. FUNIL: onde os leads estão hoje")
        por_etapa = Counter((l.stage.name if l.stage else "(sem etapa)") for l in leads)
        for nome, n in por_etapa.most_common():
            print(f"  {nome:<32}{n:>5}  {pct(n, total)}")
        ganhos = sum(1 for l in leads if l.stage and l.stage.is_won)
        print(f"\n  Conversão (Ganho / leads do período): {ganhos} de {len(leads)} = {pct(ganhos, len(leads))}")
        print("  (lead recente ainda pode virar venda: o ciclo de venda de carro passa de 30 dias)")

        titulo("2. POR QUE O CLIENTE NÃO RESPONDE / A CONVERSA PARA")
        for nome, n in classes.most_common():
            print(f"  {nome:<62}{n:>5}  {pct(n, total)}")
        if ultimo_tema:
            print("\n  Sobre o que era a ÚLTIMA mensagem do time quando o cliente sumiu (só quem parou de responder):")
            soma = sum(ultimo_tema.values())
            for nome, n in ultimo_tema.most_common():
                print(f"    {nome:<42}{n:>5}  {pct(n, soma)}")
        print("\n  Por origem do lead (quantos NUNCA responderam / ficaram sem nossa resposta):")
        for org, c in sorted(classes_origem.items(), key=lambda kv: -sum(kv[1].values())):
            t = sum(c.values())
            nunca = c["Cliente NUNCA respondeu (só mandamos)"] + c["Só recebeu a mensagem automática (ninguém do time chamou)"]
            ign = c["Cliente falou e NINGUÉM do time respondeu"] + c["Cliente falou por último e ficou sem resposta (>24h)"]
            print(f"    {org:<40}{t:>5} leads · nunca responderam {pct(nunca, t):>4} · ficaram sem resposta nossa {pct(ign, t):>4}")
        print("\n  Quantas mensagens do time antes do cliente responder (1ª vez):")
        for n in sorted(tentativas_vs_resp):
            l, r = tentativas_vs_resp[n]
            print(f"    {n}{'+' if n == 6 else ''} mensagem(ns) do time antes: {l:>4} leads · {pct(r, l)} responderam")
        print("\n  Motivos de perda registrados:")
        for nome, n in perda.most_common(12):
            print(f"    {nome:<44}{n:>5}")
        if not perda:
            print("    (nenhum lead perdido no período)")

        titulo("3. HORÁRIO")
        print("  Quando o lead chega (hora de Brasília):")
        maximo = max(chegada_h.values() or [1])
        for h in range(24):
            n = chegada_h[h]
            print(f"    {h:02d}h {'█' * round(20 * n / maximo):<20} {n:>4}  | msgs do cliente {msg_in_h[h]:>5} | msgs do time {msg_out_h[h]:>5}"
                  f" | resp. do time (mediana) {dur(statistics.median(tempos_vend_h[h])) if tempos_vend_h[h] else '—'}")
        print("\n  Dia da semana em que o lead chega: " + " · ".join(f"{DIAS[d]} {chegada_d[d]}" for d in range(7)))
        dentro, fora = fora_horario["dentro"], fora_horario["fora"]
        print(f"\n  Chegaram DENTRO do horário da loja: {dentro} ({pct(dentro, total)}) · FORA: {fora} ({pct(fora, total)})")
        for val in ("dentro do horário", "fora do horário"):
            l, r, g = (grupos["chegada"][(val, k)] for k in ("leads", "respondeu", "ganho"))
            print(f"    {val:<20}{l:>5} leads · cliente respondeu {pct(r, l):>4} · ganho {pct(g, l):>4}")

        titulo("4. TEMPO DE RESPOSTA")
        print(f"  Time (vendedores) responde ao cliente:  {resumo(tempos_vend)}")
        print(f"     — cliente escreveu com a loja ABERTA:  {resumo(resp_vend_aberto)}")
        print(f"     — cliente escreveu com a loja FECHADA: {resumo(resp_vend_fechado)}")
        print(f"  Cliente responde ao time:               {resumo(tempos_cliente)}")
        print("\n  1ª resposta humana ao lead novo (desde que o lead chegou):")
        for _, nome in FAIXAS_1A + [(0, "nunca respondemos")]:
            l, g, r = primeira_h.get(nome, [0, 0, 0])
            if l:
                print(f"    {nome:<20}{l:>5} leads ({pct(l, total):>4}) · ganho {pct(g, l):>4}")
        print("\n  Por vendedor (leads que ficaram com cada um):")
        print(f"    {'vendedor':<24}{'leads':>6}{'ganho':>7}{'sem 1ª resp.':>14}  1ª resposta (mediana)   resp. ao cliente (mediana)")
        for nome, v in sorted(por_vend.items(), key=lambda kv: -kv[1]["leads"]):
            print(f"    {nome[:23]:<24}{v['leads']:>6}{pct(v['ganho'], v['leads']):>7}{v['sem_resp']:>14}  "
                  f"{dur(statistics.median(v['primeira'])) if v['primeira'] else '—':<22}  "
                  f"{dur(statistics.median(v['tempos'])) if v['tempos'] else '—'}")

        titulo("5. O QUE MAIS PESA NA CONVERSÃO (itens extras)")
        for dim, rotulo in (("origem", "Por origem"), ("vendedor", "Por vendedor")):
            print(f"  {rotulo}:")
            nomes = sorted({k[0] for k in grupos[dim]}, key=lambda n: -grupos[dim][(n, "leads")])
            for n in nomes:
                l, r, g = (grupos[dim][(n, k)] for k in ("leads", "respondeu", "ganho"))
                print(f"    {n[:40]:<42}{l:>5} leads · cliente respondeu {pct(r, l):>4} · ganho {pct(g, l):>4}")
        print(f"\n  Mensagens por conversa: ganhos mediana {statistics.median(msgs_ganho) if msgs_ganho else '—'}"
              f" · perdidos mediana {statistics.median(msgs_perdido) if msgs_perdido else '—'}")
        if dias_fechar:
            print(f"  Tempo até fechar a venda (dos ganhos do período): {resumo([d * 1440 for d in dias_fechar])}")
        if audio_cliente[1]:
            print(f"  Áudios entre as mensagens do cliente: {pct(audio_cliente[0], audio_cliente[1])}")
        for modo in ("avista", "parcelado"):
            l, g = parcelado[(modo, "leads")], parcelado[(modo, "ganho")]
            if l:
                print(f"  Pagamento {modo}: {l} leads · ganho {pct(g, l)}")
        parados = [l for l in leads if l.stage and not l.stage.is_won and not l.stage.is_lost and l.stage_entered_at
                   and (agora - l.stage_entered_at) > datetime.timedelta(days=7)]
        print(f"  Leads em aberto parados na mesma etapa há mais de 7 dias: {len(parados)}")
        print(f"  Clientes que escreveram e seguem sem resposta do time agora: {len(sem_resposta_agora)}")
        print("\nFim. Cole este resultado de volta na conversa.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
