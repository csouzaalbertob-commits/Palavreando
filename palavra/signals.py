import logging
import pymupdf as fitz
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import BlocoHistoria, Historia

logger = logging.getLogger(__name__)


def fatiar_pdf_em_blocos(historia_id: int) -> None:
    """Processa o PDF da história e cria os blocos de leitura com imagens."""
    historia = Historia.objects.filter(id=historia_id).first()
    if not historia or not historia.arquivo_pdf:
        return

    # Evita reprocessamento caso blocos já existam
    if historia.blocos.exists():
        return

    try:
        with fitz.open(historia.arquivo_pdf.path) as doc:
            texto_completo = ""
            bloco_num = 1

            for page_index in range(len(doc)):
                page = doc[page_index]
                texto_pagina_bruto = page.get_text("text")

                paragrafos_brutos = texto_pagina_bruto.split('\n\n')
                paragrafos_limpos = [
                    " ".join(p.split()) for p in paragrafos_brutos if " ".join(p.split())
                ]

                texto_pagina_tratado = "\n\n".join(paragrafos_limpos)
                texto_completo += texto_pagina_tratado + "\n\n"

                pix = page.get_pixmap(dpi=150)
                image_bytes = pix.tobytes("png")
                imagem_conteudo = ContentFile(image_bytes)
                nome_imagem = f"historia_{historia.id}_pag_{page_index + 1}.png"

                for i in range(0, len(paragrafos_limpos), 2):
                    trecho = "\n\n".join(paragrafos_limpos[i:i + 2])

                    bloco = BlocoHistoria(
                        historia=historia,
                        ordem_bloco=bloco_num,
                        trecho_texto=trecho,
                    )

                    if i == 0:
                        bloco.imagem.save(nome_imagem, imagem_conteudo, save=False)

                    bloco.save()
                    bloco_num += 1

        Historia.objects.filter(id=historia.id).update(
            texto_completo=texto_completo.strip()
        )
    except Exception:
        logger.exception("Erro ao processar PDF da história ID=%s com PyMuPDF", historia_id)


@receiver(post_save, sender=Historia)
def processar_pdf_historia(sender, instance, created, **kwargs):
    if created and instance.arquivo_pdf:
        transaction.on_commit(lambda: fatiar_pdf_em_blocos(instance.id))