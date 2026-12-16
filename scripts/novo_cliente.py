"""Cria (ou atualiza) um cliente no CRM em produção, via /admin/bootstrap-tenant.

Jeito mais simples (Web console da Hostinger; o token é lido do próprio servidor, ninguém vê):
    docker exec -it crm-app python scripts/novo_cliente.py

Ou no Terminal do Mac, dentro da pasta crm (aí pede o token, digitado escondido):
    python3 scripts/novo_cliente.py

Pergunta tudo na tela; senha e token não aparecem nem ficam salvos em lugar nenhum.
Só usa bibliotecas padrão do Python.
"""

import getpass
import json
import os
import urllib.error
import urllib.request

# dentro do servidor (container crm-app): fala direto com o CRM e usa o token de lá
IN_SERVER = bool(os.environ.get("ADMIN_SETUP_TOKEN"))
CRM_URL = f"http://localhost:{os.environ.get('PORT', '8000')}" if IN_SERVER else "https://crm.novaviseu.com.br"  # qualquer endereço do VPS serve
THEMES = ["junta", "novaviseu", "conexao", "clinica", "ortoclinic"]
SEGMENTS = ["autopecas", "seminovos", "agencia", "clinica", "odontologia"]  # ramo: motivos de perda e sugestões de etapa (app/segments.py)


def ask(label: str, default: str = "") -> str:
    value = input(f"{label}{f' [{default}]' if default else ''}: ").strip()
    return value or default


def main() -> None:
    print("\n== Novo cliente no CRM ==\n")
    name = ask("Nome do cliente")
    subdomain = ask("Identificador curto (sem espaço/acento)")
    theme = ask(f"Tema visual {THEMES}", subdomain if subdomain in THEMES else "junta")
    segment = ask(f"Ramo {SEGMENTS}", "autopecas")
    domain = ask("Domínio próprio (ex: crm.cliente.com.br; Enter = sem domínio por enquanto)").lower()
    email = ask("E-mail do gestor (login de admin)")
    password = getpass.getpass("Senha pra esse gestor (não aparece ao digitar): ")
    token = os.environ.get("ADMIN_SETUP_TOKEN") or getpass.getpass(
        "ADMIN_SETUP_TOKEN (no VPS: grep ADMIN_SETUP_TOKEN /opt/crm-config/crm.env; não aparece ao colar): ")

    payload = json.dumps(
        {"subdomain": subdomain, "tenant_name": name, "theme": theme, "segment": segment, "custom_domain": domain,
         "admin_email": email, "admin_password": password}
    ).encode()
    request = urllib.request.Request(
        f"{CRM_URL}/admin/bootstrap-tenant",
        data=payload,
        headers={"Content-Type": "application/json", "X-Setup-Token": token},
        method="POST",
    )
    print("\nEnviando (se o servidor estiver dormindo, pode levar ~1 minuto)...")
    try:
        with urllib.request.urlopen(request, timeout=120) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print("❌ Token errado (confira em /opt/crm-config/crm.env no VPS).")
        else:
            print(f"❌ Erro {exc.code}: {exc.read().decode()[:300]}")
        return

    print("\n✅ Pronto!")
    print(f"   Cliente: {name} ({'criado agora' if data.get('created_tenant') else 'já existia, atualizado'})")
    print(f"   Tema: {data.get('theme')} · Ramo: {data.get('segment')}")
    print(f"   Login do gestor: https://{data.get('subdomain')}.179-236-226-37.sslip.io/login")
    if data.get("custom_domain"):
        print(f"   Quando o DNS estiver pronto: https://{data.get('custom_domain')}/login")
    print("   Depois de entrar: menu Equipe > copie o link de convite e mande pros vendedores.\n")


if __name__ == "__main__":
    main()
