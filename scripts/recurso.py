"""🔧 Liga, desliga, mostra ou esconde um recurso (o mesmo de ⚙ Configurações → Recursos) num cliente.

Cada CRM só vê em ⚙ Configurações o que usa. Recurso novo pedido pra um cliente aparece só nele:

No terminal do VPS:
    docker exec -i crm-app python -m scripts.recurso agendamentos conexao ligar      # liga e aparece na tela
    docker exec -i crm-app python -m scripts.recurso agendamentos conexao mostrar    # aparece na tela, desligado
    docker exec -i crm-app python -m scripts.recurso agendamentos conexao desligar   # desliga (continua na tela)
    docker exec -i crm-app python -m scripts.recurso agendamentos conexao esconder   # desliga e some da tela
    docker exec -i crm-app python -m scripts.recurso lista conexao                   # o que aparece e o que está ligado

Também serve pros blocos de Configurações que não são liga/desliga: proximo_contato, selos_campanha,
etiquetas_venda, msg_formulario (mostrar/esconder). "todos" no lugar do cliente vale pra todos (só se pedirem TODOS).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # pasta do CRM

from app import features
from app.db import SessionLocal
from app.models import Tenant


ACTIONS = ("ligar", "desligar", "mostrar", "esconder")


def _tenants(db, who):
    query = db.query(Tenant)
    if who != "todos":
        query = query.filter(Tenant.subdomain == who)
    return query.order_by(Tenant.name).all()


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "lista":
        db = SessionLocal()
        try:
            for tenant in _tenants(db, sys.argv[2]):
                on = features.enabled(tenant)
                print(f"\n{tenant.name} ({tenant.subdomain}) — o que aparece em ⚙ Configurações:")
                for key in sorted(features.menu(tenant)):
                    state = ("✅ ligado" if key in on else "⬜ desligado") if key in features.FEATURES else "📋 bloco"
                    print(f"  {state:12} {key}")
                hidden_on = sorted(on & features.SCREEN_HIDDEN)
                if hidden_on:
                    print("  (ligados fora da tela: " + ", ".join(hidden_on) + ")")
        finally:
            db.close()
        return
    if len(sys.argv) != 4 or sys.argv[3] not in ACTIONS:
        print("use: python -m scripts.recurso <recurso> <identificador do cliente | todos> <ligar | desligar | mostrar | esconder>")
        print("     python -m scripts.recurso lista <identificador do cliente | todos>")
        return
    key, who, action = sys.argv[1:]
    if key not in features.FEATURES and key not in features.BLOCKS:
        print(f"recurso '{key}' não existe. Os que existem: {', '.join(list(features.FEATURES) + list(features.BLOCKS))}")
        return
    if key in features.BLOCKS and action in ("ligar", "desligar"):
        print(f"'{key}' é um bloco de Configurações: use mostrar ou esconder")
        return
    db = SessionLocal()
    try:
        tenants = _tenants(db, who)
        if not tenants:
            print(f"cliente '{who}' não encontrado")
            return
        for tenant in tenants:
            shown = set(features.menu(tenant))
            on = features.enabled(tenant)
            if action in ("ligar", "mostrar"):
                shown.add(key)
            if action == "esconder":
                shown.discard(key)
            if key in features.FEATURES:
                if action == "ligar":
                    on = on | {key}
                elif action in ("desligar", "esconder"):
                    on = on - {key}
                tenant.features = features.store(on)
            tenant.features_menu = features.store_menu(shown)
            db.add(tenant)
            print(f"  ✔ {tenant.name}: {action}")
        db.commit()
        print(f"\nPronto: '{key}' → {action} em {len(tenants)} cliente(s).")
        if action == "esconder" and key in features.BLOCKS:
            print("Obs: bloco que o cliente ainda usa (ex: texto preenchido) continua aparecendo até ser apagado na tela.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
