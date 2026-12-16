import logging
import os
import sys
import threading
import time
from django.conf import settings

logger = logging.getLogger(__name__)


def validar_arquivos_e_ambiente():
    """Valida configurações, diretórios e ambiente sem tocar no ORM/Banco."""
    alertas = []
    erros = []

    if settings.DEBUG:
        alertas.append("DEBUG está ativado! Desative em ambiente de produção (aprendi.arvity.com.br).")

    secret_key = getattr(settings, 'SECRET_KEY', '')
    if len(secret_key) < 32 or secret_key in ['', 'django-insecure-dummy-key', 'sua_chave_padrao']:
        erros.append("SECRET_KEY é insegura ou muito curta (mínimo recomendado: 32 caracteres)!")

    if not getattr(settings, 'EMAIL_HOST_USER', '') or not getattr(settings, 'EMAIL_HOST_PASSWORD', ''):
        alertas.append("Credenciais SMTP (EMAIL_HOST_USER/PASSWORD) não configuradas no .env.")

    diretorios_criticos = [
        ('MEDIA_ROOT', getattr(settings, 'MEDIA_ROOT', None)),
        ('STATIC_ROOT', getattr(settings, 'STATIC_ROOT', None)),
    ]

    for nome, caminho in diretorios_criticos:
        if not caminho:
            alertas.append(f"{nome} não está configurado.")
        elif not os.path.exists(caminho):
            try:
                os.makedirs(caminho, exist_ok=True)
                logger.info("Diretório %s criado: %s", nome, caminho)
            except Exception as e:
                erros.append(f"Não foi possível criar {nome}: {str(e)}")

    for a in alertas:
        logger.warning("⚠️ %s", a)

    if erros and not settings.DEBUG:
        for e in erros:
            logger.error("❌ %s", e)
        sys.exit(1)


def verificar_banco_assincrono():
    """Executa o teste de banco de dados após o carregamento completo do Django."""
    def _testar():
        time.sleep(0.5)
        try:
            from django.db import connection
            connection.ensure_connection()
            logger.info("✅ Conexão com o Banco de Dados verificada com sucesso.")
        except Exception:
            logger.exception("❌ Falha de conexão com o banco de dados")

    thread = threading.Thread(target=_testar, daemon=True)
    thread.start()