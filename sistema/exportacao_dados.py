import logging
import os
import tempfile
from datetime import datetime
from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management import call_command

logger = logging.getLogger(__name__)


def realizar_backup_banco():
    """Gera o dump em JSON apenas dos dados de desempenho dos alunos nos módulos."""
    data_atual = datetime.now().strftime('%Y-%m-%d_%H-%M')
    nome_anexo = f"desempenho_alunos_{data_atual}.json"
    destinatario = getattr(settings, 'BACKUP_RECIPIENT_EMAIL', 'prof.carlospopo@gmail.com')

    modelos_desempenho = [
        'alunos.aluno',
        'alunos.resultadoleitura',      # Desafio 60s
        'palavra.resultadoouvirefalar',  # Ouvir e Falar
        'palavra.historicoditado',       # Ditado Eletrônico
    ]

    caminho_temporario = None
    try:
        # Cria arquivo temporário isolado fora da pasta do projeto (permissão 0600)
        with tempfile.NamedTemporaryFile(
            mode='w',
            encoding='utf-8',
            suffix='.json',
            prefix='palavreando_backup_',
            delete=False
        ) as temp_file:
            caminho_temporario = temp_file.name
            call_command('dumpdata', *modelos_desempenho, '--indent', '2', stdout=temp_file)

        logger.info("Dump de desempenho gerado com sucesso: %s", nome_anexo)

        assunto = f"📊 [Palavreando Mestrado] Relatório de Desempenho dos Alunos - {data_atual}"
        mensagem = (
            "Olá Carlos,\n\n"
            "Segue em anexo o arquivo JSON contendo exclusivamente os dados de desempenho "
            "dos alunos registrados nos 3 módulos (Desafio 60s, Ouvir e Falar, Ditado Eletrônico) "
            "para sua análise no Mestrado.\n\n"
            "Atenciosamente,\nSistema Palavreando"
        )

        email = EmailMessage(
            subject=assunto,
            body=mensagem,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[destinatario],
        )

        with open(caminho_temporario, 'rb') as f:
            email.attach(nome_anexo, f.read(), 'application/json')

        email.send(fail_silently=False)
        logger.info("Backup de desempenho enviado com sucesso para %s", destinatario)

    except Exception:
        logger.exception("Falha crítica ao processar ou enviar backup de desempenho.")
        raise

    finally:
        if caminho_temporario and os.path.exists(caminho_temporario):
            try:
                os.remove(caminho_temporario)
            except OSError:
                logger.warning("Não foi possível remover arquivo temporário: %s", caminho_temporario)