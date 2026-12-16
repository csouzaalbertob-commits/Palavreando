import difflib
import io
import json
import logging
import os
import re
from datetime import timedelta

import qrcode
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Count, Max, ProtectedError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from alunos.models import Aluno, Matricula, ResultadoLeitura
from .forms import FraseForm, PalavraForm
from .models import (
    BlocoHistoria,
    Frase,
    Historia,
    HistoricoDitado,
    Palavra,
    PartidaBatalha,
    RespostaCompreensao,
    ResultadoOuvirEFalar,
    SolicitacaoNivel,
)
from .signals import fatiar_pdf_em_blocos
from autentica.services import resolver_ciclo_letivo

logger = logging.getLogger(__name__)

app_name = 'palavra'

MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB


def _obter_aluno_do_professor(request, aluno_id):
    """Retorna o Aluno apenas se pertencer ao professor autenticado."""
    if not aluno_id or not str(aluno_id).isdigit():
        return None
    return get_object_or_404(Aluno, pk=int(aluno_id), professor=request.user)


def _limitar_inteiro(valor, minimo=0, maximo=100000, padrao=0):
    try:
        num = int(valor)
        return max(minimo, min(num, maximo))
    except (ValueError, TypeError):
        return padrao


@login_required
def selecionar_aluno(request):
    alunos = Aluno.objects.filter(professor=request.user).order_by('nome_completo')
    return render(request, 'palavra/selecionar_aluno.html', {'alunos': alunos})


@login_required
def ficha_aluno(request):
    ciclo_selecionado, anos_disponiveis, somente_leitura = resolver_ciclo_letivo(request)

    # Lista de alunos do professor para o dropdown (prioriza matriculados no ciclo + todos os registros)
    alunos = (
        Aluno.todos_registros.filter(professor=request.user)
        .order_by('nome_completo')
    )

    aluno_id = str(request.GET.get('aluno_id', '')).strip()
    aluno = None
    matricula_ciclo = None
    historico_matriculas = []
    desempenho = None

    if aluno_id.isdigit():
        aluno = get_object_or_404(
            Aluno.todos_registros, id=int(aluno_id), professor=request.user
        )

        matricula_ciclo = (
            Matricula.objects.select_related('turma', 'ano_letivo')
            .filter(aluno=aluno, ano_letivo=ciclo_selecionado)
            .first()
        )
        historico_matriculas = list(
            aluno.matriculas.select_related('turma', 'ano_letivo')
            .order_by('-ano_letivo__ano')
        )

        resultados_60s = (
            ResultadoLeitura.objects.filter(
                aluno=aluno,
                matricula__ano_letivo=ciclo_selecionado,
            )
            .prefetch_related('respostas_palavras')
            .order_by('-data_realizacao')
        )

        partidas_batalha = (
            PartidaBatalha.objects.filter(
                models.Q(jogador_1=aluno, matricula_j1__ano_letivo=ciclo_selecionado)
                | models.Q(jogador_2=aluno, matricula_j2__ano_letivo=ciclo_selecionado)
            )
            .select_related('jogador_1', 'jogador_2', 'vencedor')
            .order_by('-criado_em')
        )

        resultados_ouvir_falar = ResultadoOuvirEFalar.objects.filter(
            aluno=aluno,
            matricula__ano_letivo=ciclo_selecionado,
        ).order_by('-data_realizacao')

        historicos_ditado = (
            HistoricoDitado.objects.filter(
                aluno=aluno,
                matricula__ano_letivo=ciclo_selecionado,
            )
            .select_related('frase')
            .order_by('-data_registro')
        )

        respostas_historia = (
            RespostaCompreensao.objects.filter(
                aluno=aluno,
                matricula__ano_letivo=ciclo_selecionado,
            )
            .select_related('bloco__historia')
            .order_by('-data_realizacao')
        )

        desempenho = {
            'leituras_60s': resultados_60s,
            'partidas_batalha': partidas_batalha,
            'ouvir_falar': resultados_ouvir_falar,
            'ditados': historicos_ditado,
            'respostas_historia': respostas_historia,
        }

    context = {
        'alunos': alunos,
        'aluno': aluno,
        'matricula_ciclo': matricula_ciclo,
        'historico_matriculas': historico_matriculas,
        'ciclo_selecionado': ciclo_selecionado,
        'anos_disponiveis': anos_disponiveis,
        'somente_leitura': somente_leitura,
        'desempenho': desempenho,
    }
    return render(request, 'palavra/fichaluno.html', context)


@login_required
def exibir_palavras(request):
    aluno_id = request.GET.get('aluno_id')
    modo_atividade = request.GET.get('modo', '60s')
    nivel = request.GET.get('nivel', '').strip()

    aluno = _obter_aluno_do_professor(request, aluno_id) if aluno_id else None

    palavras_qs = Palavra.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    )
    if nivel.isdigit():
        palavras_qs = palavras_qs.filter(dificuldade=int(nivel))

    palavras_lista = list(
        palavras_qs.values('id', 'texto', 'dificuldade', 'tipo')
    )

    context = {
        'aluno': aluno,
        'aluno_id': aluno.id if aluno else None,
        'modo': modo_atividade,
        'nivel': nivel,
        'palavras': palavras_lista,
        'palavras_json': json.dumps(palavras_lista, ensure_ascii=False),
    }
    return render(request, 'palavra/exibir_palavras.html', context)


@login_required
def cadastrar_frase(request):
    if request.method == 'POST':
        texto = (request.POST.get('texto') or '').strip()
        nivel_raw = str(request.POST.get('nivel', '1')).strip()
        nivel = nivel_raw if nivel_raw in {'1', '2', '3'} else '1'

        if texto:
            Frase.objects.create(
                texto=texto,
                nivel=nivel,
                professor=request.user,
            )
            messages.success(request, 'Frase cadastrada com sucesso!')
            return redirect('palavra:cadastrar_frase')

    frases = Frase.objects.filter(professor=request.user).order_by('-criado_em')
    return render(request, 'palavra/cadastrar_frase.html', {'frases': frases})


@login_required
@require_POST
def excluir_frase(request, frase_id):
    frase = get_object_or_404(Frase, id=frase_id, professor=request.user)
    try:
        frase.delete()
        messages.success(request, 'Frase excluída com sucesso!')
    except ProtectedError:
        messages.error(
            request,
            'Não é possível excluir esta frase pois já existem ditados realizados com ela.',
        )
    return redirect('palavra:cadastrar_frase')


@login_required
def modo(request):
    aluno_id_raw = request.GET.get('aluno_id', '').strip()
    if not aluno_id_raw.isdigit():
        return redirect('palavra:selecionar_aluno')

    aluno = get_object_or_404(Aluno, pk=int(aluno_id_raw), professor=request.user)
    return render(request, 'palavra/modo.html', {'aluno': aluno})


@login_required
def jogo_60s(request):
    aluno_id = request.GET.get('aluno_id')
    modo_atividade = request.GET.get('modo', '60s')
    nivel = request.GET.get('nivel', '').strip()
    aluno = _obter_aluno_do_professor(request, aluno_id) if aluno_id else None

    palavras_qs = Palavra.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    )
    if nivel.isdigit():
        palavras_qs = palavras_qs.filter(dificuldade=int(nivel))

    palavras_lista = list(palavras_qs.values_list('texto', flat=True))

    context = {
        'aluno': aluno,
        'aluno_id': aluno.id if aluno else None,
        'modo': modo_atividade,
        'nivel': nivel,
        'palavras': palavras_lista,
        'palavras_json': json.dumps(palavras_lista, ensure_ascii=False),
    }
    return render(request, 'palavra/jogo_60s.html', context)


@login_required
def modo_batalha(request):
    aluno_id = request.GET.get('aluno_id')
    aluno = _obter_aluno_do_professor(request, aluno_id)
    if not aluno:
        return redirect('palavra:selecionar_aluno')

    with transaction.atomic():
        tempo_limite = timezone.now() - timedelta(seconds=60)

        # Limpa apenas salas expiradas da turma deste professor
        PartidaBatalha.objects.filter(
            status='aguardando',
            jogador_2__isnull=True,
            jogador_1__professor=request.user,
            criado_em__lt=tempo_limite,
        ).delete()

        # Mantém na sala ativa se o aluno já estiver participando
        partida = (
            PartidaBatalha.objects.select_for_update()
            .filter(
                models.Q(jogador_1=aluno) | models.Q(jogador_2=aluno),
                status__in=['aguardando', 'em_andamento'],
                criado_em__gte=tempo_limite,
            )
            .order_by('-id')
            .first()
        )

        # Pareamento restrito aos alunos do mesmo professor
        if not partida:
            partida = (
                PartidaBatalha.objects.select_for_update()
                .filter(
                    status='aguardando',
                    jogador_2__isnull=True,
                    jogador_1__professor=request.user,
                    criado_em__gte=tempo_limite,
                )
                .exclude(jogador_1=aluno)
                .order_by('id')
                .first()
            )

            if partida:
                partida.jogador_2 = aluno
                partida.status = 'em_andamento'
                partida.save(update_fields=['jogador_2', 'status'])
            else:
                partida = PartidaBatalha.objects.create(
                    jogador_1=aluno, jogador_2=None, status='aguardando'
                )

    oponente = (
        partida.jogador_2 if partida.jogador_1 == aluno else partida.jogador_1
    )

    base_palavras = Palavra.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    )
    palavras_dict = {
        1: list(base_palavras.filter(dificuldade=1).values('id', 'texto', 'tipo')),
        2: list(base_palavras.filter(dificuldade=2).values('id', 'texto', 'tipo')),
        3: list(base_palavras.filter(dificuldade=3).values('id', 'texto', 'tipo')),
    }

    context = {
        'aluno': aluno,
        'partida': partida,
        'oponente': oponente,
        'palavras_json': json.dumps(palavras_dict, ensure_ascii=False),
    }
    return render(request, 'palavra/batalha.html', context)


@login_required
def ouvir_falar(request):
    aluno_id = request.GET.get('aluno_id')
    nivel_raw = str(request.GET.get('nivel', '1')).strip()
    nivel = int(nivel_raw) if nivel_raw.isdigit() else 1
    modo_atividade = request.GET.get('modo', 'ouvir_falar')

    aluno = _obter_aluno_do_professor(request, aluno_id) if aluno_id else None

    base_qs = Palavra.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True),
        tipo='P',
    )
    palavras_qs = base_qs.filter(dificuldade=nivel)
    if not palavras_qs.exists():
        palavras_qs = base_qs

    palavras_lista = list(palavras_qs.values('id', 'texto', 'dificuldade'))

    context = {
        'aluno': aluno,
        'aluno_id': aluno.id if aluno else None,
        'nivel': nivel,
        'modo': modo_atividade,
        'palavras': palavras_lista,
        'palavras_json': json.dumps(palavras_lista, ensure_ascii=False),
    }
    return render(request, 'palavra/ouvir_falar.html', context)


def normalizar_texto(texto):
    """Remove pontuações extras e limpa espaços."""
    texto = re.sub(r'[^\w\s]', '', texto.lower())
    return texto.strip()


@login_required
def ditado(request):
    aluno_id = request.GET.get('aluno_id')
    nivel = str(request.GET.get('nivel', '1')).strip()

    aluno = _obter_aluno_do_professor(request, aluno_id) if aluno_id else None

    base_frases = Frase.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    )
    frases_qs = base_frases.filter(nivel=nivel)
    if not frases_qs.exists():
        frases_qs = base_frases

    frases_lista = list(frases_qs.values('id', 'texto', 'nivel'))

    context = {
        'aluno': aluno,
        'aluno_id': aluno.id if aluno else None,
        'nivel': nivel,
        'frases_json': json.dumps(frases_lista, ensure_ascii=False),
    }
    return render(request, 'palavra/ditado.html', context)


@login_required
@require_POST
def salvar_resultado_ditado(request):
    try:
        data = json.loads(request.body)
        frase_id = data.get('frase_id')
        texto_digitado = data.get('texto_digitado', '')
        aluno_id = data.get('aluno_id')
        pulou = bool(data.get('pulou') or data.get('poulou', False))
        tempo_gasto = _limitar_inteiro(data.get('tempo_gasto', 0), 0, 7200, 0)

        if not frase_id or not aluno_id:
            return JsonResponse(
                {'status': 'erro', 'mensagem': 'Dados incompletos.'}, status=400
            )

        frase = get_object_or_404(
            Frase.objects.filter(
                models.Q(professor=request.user) | models.Q(professor__isnull=True)
            ),
            id=frase_id,
        )
        aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)

        original_bruto = frase.texto.strip()
        digitado_bruto = str(texto_digitado).strip()

        palavras_originais = normalizar_texto(original_bruto).split()
        palavras_digitadas = normalizar_texto(digitado_bruto).split()

        total_palavras = len(palavras_originais)
        relatorio_palavras = []
        palavras_com_erro = []

        if total_palavras == 0 or pulou:
            pontuacao_final = 0
            palavras_com_erro = palavras_originais.copy()
        else:
            valor_por_palavra = 100.0 / total_palavras
            pontos_acumulados = 0.0

            matcher = difflib.SequenceMatcher(
                None, palavras_originais, palavras_digitadas
            )
            status_originais = [None] * total_palavras
            usados_digitados = set()

            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                if tag == 'equal':
                    for idx in range(i1, i2):
                        status_originais[idx] = {
                            'digitado': palavras_originais[idx],
                            'status': 'correto',
                        }
                        pontos_acumulados += valor_por_palavra
                        usados_digitados.add(j1 + (idx - i1))

                elif tag in ('replace', 'delete', 'insert'):
                    orig_sub = palavras_originais[i1:i2]
                    dig_sub = palavras_digitadas[j1:j2]

                    for idx, orig in enumerate(orig_sub):
                        orig_index = i1 + idx
                        melhor_match_idx = -1
                        melhor_sim = 0.0

                        for d_idx, dig in enumerate(dig_sub):
                            real_d_idx = j1 + d_idx
                            if real_d_idx in usados_digitados:
                                continue
                            sim = difflib.SequenceMatcher(None, orig, dig).ratio()
                            if sim > melhor_sim:
                                melhor_sim = sim
                                melhor_match_idx = real_d_idx

                        if melhor_match_idx != -1 and melhor_sim >= 0.85:
                            dig_palavra = palavras_digitadas[melhor_match_idx]
                            usados_digitados.add(melhor_match_idx)
                            status_originais[orig_index] = {
                                'digitado': dig_palavra,
                                'status': 'ortografia',
                            }
                            pontos_acumulados += valor_por_palavra * 0.5
                            palavras_com_erro.append(
                                f'{orig} (grafia: {dig_palavra})'
                            )
                        else:
                            status_originais[orig_index] = {
                                'digitado': '[omitida]',
                                'status': 'omissao',
                            }
                            palavras_com_erro.append(f'{orig} (omitida)')

            for i, orig in enumerate(palavras_originais):
                item = status_originais[i]
                if item:
                    relatorio_palavras.append({
                        'original': orig,
                        'digitado': item['digitado'],
                        'status': item['status'],
                    })
                else:
                    relatorio_palavras.append({
                        'original': orig,
                        'digitado': '[omitida]',
                        'status': 'omissao',
                    })

            pontuacao_final = round(pontos_acumulados)

        HistoricoDitado.objects.create(
            aluno=aluno,
            frase=frase,
            usuario_professor=request.user,
            texto_original=original_bruto,
            texto_digitado=digitado_bruto if not pulou else '[PULOU]',
            pontuacao=pontuacao_final,
            erros_palavra=(
                ', '.join(palavras_com_erro)
                if palavras_com_erro
                else 'Nenhum erro'
            ),
            tempo_gasto=tempo_gasto,
        )

        return JsonResponse({
            'status': 'sucesso',
            'pontuacao': pontuacao_final,
            'texto_correto': original_bruto,
            'texto_digitado': digitado_bruto,
            'relatorio': relatorio_palavras,
        })

    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'JSON inválido.'}, status=400
        )
    except Exception:
        logger.exception('Erro interno ao salvar resultado do ditado')
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'Erro interno ao salvar resultado.'},
            status=500,
        )


@login_required
@require_POST
def criar_solicitacao(request):
    try:
        data = json.loads(request.body)
        aluno_id = data.get('aluno_id')
        nivel = _limitar_inteiro(data.get('nivel', 1), 1, 10, 1)

        aluno = get_object_or_404(Aluno, pk=aluno_id, professor=request.user)

        SolicitacaoNivel.objects.filter(
            aluno=aluno, status='pendente'
        ).delete()

        solicitacao = SolicitacaoNivel.objects.create(
            aluno=aluno,
            professor=request.user,
            nivel=nivel,
            status='pendente',
        )

        return JsonResponse({
            'status': 'sucesso',
            'solicitacao_id': solicitacao.id,
        })
    except json.JSONDecodeError:
        return JsonResponse({'error': 'JSON inválido.'}, status=400)


@login_required
def checar_status_solicitacao(request, solicitacao_id):
    solicitacao = get_object_or_404(
        SolicitacaoNivel, pk=solicitacao_id, aluno__professor=request.user
    )
    return JsonResponse({
        'status': solicitacao.status,
        'nivel': solicitacao.nivel,
        'aluno_id': solicitacao.aluno.id,
    })


@login_required
def checar_solicitacao_pendente(request):
    """Retorna a primeira solicitação pendente dos alunos deste professor."""
    solicitacao = (
        SolicitacaoNivel.objects.filter(
            status='pendente', aluno__professor=request.user
        )
        .select_related('aluno')
        .first()
    )
    if solicitacao:
        return JsonResponse({
            'status': 'tem_solicitacao',
            'solicitacao_id': solicitacao.id,
            'aluno_nome': solicitacao.aluno.nome_completo,
            'nivel': solicitacao.nivel,
        })
    return JsonResponse({'status': 'sem_solicitacao'})


@login_required
@require_POST
def responder_solicitacao(request, solicitacao_id):
    """O professor aprova ou recusa a solicitação de um de seus alunos."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'JSON inválido.'}, status=400
        )

    status_resposta = data.get('status')
    if status_resposta not in ('aprovado', 'recusado'):
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'Status inválido.'}, status=400
        )

    solicitacao = get_object_or_404(
        SolicitacaoNivel, id=solicitacao_id, aluno__professor=request.user
    )
    solicitacao.status = status_resposta
    solicitacao.save(update_fields=['status'])
    return JsonResponse({'status': 'sucesso'})


@login_required
@require_POST
def deletar_palavra(request, palavra_id):
    palavra = get_object_or_404(Palavra, id=palavra_id, professor=request.user)
    try:
        palavra.delete()
        messages.success(request, 'Palavra removida com sucesso!')
    except ProtectedError:
        messages.error(
            request,
            'Esta palavra já foi utilizada em avaliações e não pode ser excluída.',
        )
    return redirect('palavra:gerenciar_palavras')


@login_required
def gerenciar_palavras(request):
    if request.method == 'POST':
        form = PalavraForm(request.POST)
        if form.is_valid():
            palavra = form.save(commit=False)
            palavra.professor = request.user
            palavra.save()
            messages.success(request, 'Palavra cadastrada com sucesso!')
            return redirect('palavra:gerenciar_palavras')
    else:
        form = PalavraForm()

    palavras = Palavra.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    ).order_by('-criado_em')
    return render(
        request,
        'palavra/gerenciar_palavras.html',
        {'form': form, 'palavras': palavras},
    )


@login_required
def gerar_qrcode_aluno(request, aluno_id, prof_id):
    aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)
    domain = request.build_absolute_uri('/')[:-1]

    caminho_avaliacao = reverse('palavra:exibir_palavras')
    url_avaliacao = (
        f'{domain}{caminho_avaliacao}?aluno_id={aluno.id}&prof_id={request.user.id}'
    )

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(url_avaliacao)
    qr.make(fit=True)

    img = qr.make_image(fill_color='black', back_color='white')

    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)

    return HttpResponse(buffer.getvalue(), content_type='image/png')


@login_required
@require_POST
def registrar_resultado_ouvir_falar(request):
    try:
        data = json.loads(request.body)
        aluno_id = data.get('aluno_id')

        if not aluno_id:
            return JsonResponse(
                {'status': 'erro', 'mensagem': 'Aluno não informado.'},
                status=400,
            )

        aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)

        palavras_puladas = data.get('palavras_puladas', [])
        if not isinstance(palavras_puladas, list):
            palavras_puladas = []

        resultado = ResultadoOuvirEFalar.objects.create(
            aluno=aluno,
            pontuacao_total=_limitar_inteiro(data.get('pontuacao_total', 0)),
            palavras_acertadas=_limitar_inteiro(
                data.get('palavras_acertadas', 0), 0, 5000, 0
            ),
            palavras_ignoradas=len(palavras_puladas),
            tempo_segundos=_limitar_inteiro(
                data.get('tempo_segundos', 60), 0, 7200, 60
            ),
            palavras_com_demora=(
                data.get('palavras_com_demora', [])
                if isinstance(data.get('palavras_com_demora'), list)
                else []
            ),
            palavras_puladas=palavras_puladas,
            palavras_erradas=(
                data.get('palavras_erradas', [])
                if isinstance(data.get('palavras_erradas'), list)
                else []
            ),
        )

        return JsonResponse({
            'status': 'sucesso',
            'mensagem': 'Resultado do Ouvir e Falar salvo com sucesso!',
            'id_resultado': resultado.id,
        })

    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'JSON inválido.'}, status=400
        )
    except Exception:
        logger.exception('Erro interno ao registrar resultado Ouvir e Falar')
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'Erro interno ao salvar resultado.'},
            status=500,
        )


@login_required
@require_POST
def registrar_resposta(request):
    try:
        data = json.loads(request.body)

        aluno_id = data.get('aluno_id')
        if not aluno_id:
            return JsonResponse(
                {'status': 'erro', 'mensagem': 'Aluno não informado.'},
                status=400,
            )

        aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)

        raw_demora = data.get('palavras_com_demora', [])
        demora_lista = []
        if isinstance(raw_demora, list):
            for item in raw_demora:
                if isinstance(item, dict):
                    demora_lista.append(str(item.get('palavra', '')).strip())
                elif item:
                    demora_lista.append(str(item).strip())

        raw_puladas = data.get('palavras_puladas', []) or data.get(
            'palavras_ignoradas', []
        )
        puladas_lista = []
        if isinstance(raw_puladas, list):
            for item in raw_puladas:
                if isinstance(item, dict):
                    puladas_lista.append(str(item.get('palavra', '')).strip())
                elif item:
                    puladas_lista.append(str(item).strip())

        raw_erradas = data.get('palavras_erradas', [])
        erradas_lista = []
        if isinstance(raw_erradas, list):
            for item in raw_erradas:
                if isinstance(item, dict):
                    real = str(item.get('palavra_real', '')).strip()
                    errada = str(item.get('palavra_errada', '')).strip()
                    erradas_lista.append(f'{real} (falou: {errada})')
                elif item:
                    erradas_lista.append(str(item).strip())

        resultado = ResultadoLeitura.objects.create(
            aluno=aluno,
            pontuacao_total=_limitar_inteiro(data.get('pontuacao_total', 0)),
            palavras_acertadas=_limitar_inteiro(
                data.get('palavras_acertadas', 0), 0, 5000, 0
            ),
            palavras_ignoradas=len(puladas_lista),
            tempo_segundos=_limitar_inteiro(
                data.get('tempo_segundos', 60), 0, 7200, 60
            ),
            palavras_com_demora=list(set(filter(None, demora_lista))),
            palavras_puladas=list(set(filter(None, puladas_lista))),
            palavras_erradas=list(set(filter(None, erradas_lista))),
        )

        return JsonResponse({
            'status': 'sucesso',
            'mensagem': 'Resultado salvo com sucesso!',
            'id_resultado': resultado.id,
        })

    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'JSON inválido.'}, status=400
        )
    except Exception:
        logger.exception('Erro interno ao registrar resposta de leitura')
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'Erro interno ao salvar resultado.'},
            status=500,
        )


@login_required
@require_POST
def salvar_resultado(request):
    try:
        data = json.loads(request.body)
        aluno = get_object_or_404(
            Aluno, id=data.get('aluno_id'), professor=request.user
        )

        raw_demora = data.get('palavras_com_demora', [])
        demora_lista = raw_demora if isinstance(raw_demora, list) else []

        resultado = ResultadoLeitura.objects.create(
            aluno=aluno,
            pontuacao_total=_limitar_inteiro(data.get('pontuacao_total', 0)),
            palavras_acertadas=_limitar_inteiro(
                data.get('palavras_acertadas', 0), 0, 5000, 0
            ),
            palavras_ignoradas=_limitar_inteiro(
                data.get('palavras_ignoradas', 0), 0, 5000, 0
            ),
            palavras_com_demora=demora_lista,
        )

        return JsonResponse({
            'status': 'sucesso',
            'mensagem': 'Resultado salvo com sucesso!',
            'id_resultado': resultado.id,
        })

    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'JSON inválido.'}, status=400
        )
    except Exception:
        logger.exception('Erro interno em salvar_resultado')
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'Erro interno ao salvar resultado.'},
            status=500,
        )


@login_required
def ranking_recordes(request):
    ciclo_selecionado, anos_disponiveis, somente_leitura = resolver_ciclo_letivo(request)

    ranking = (
        Aluno.objects.filter(
            professor=request.user,
            matriculas__ano_letivo=ciclo_selecionado,
        )
        .annotate(
            maior_pontuacao=Max(
                'resultados__pontuacao_total',
                filter=models.Q(resultados__matricula__ano_letivo=ciclo_selecionado),
            ),
            total_testes=Count(
                'resultados',
                filter=models.Q(resultados__matricula__ano_letivo=ciclo_selecionado),
            ),
        )
        .filter(maior_pontuacao__isnull=False)
        .order_by('-maior_pontuacao', 'total_testes')
    )

    return render(request, 'palavra/ranking.html', {
        'ranking': ranking,
        'ciclo_selecionado': ciclo_selecionado,
        'anos_disponiveis': anos_disponiveis,
        'somente_leitura': somente_leitura,
    })


# === Leitura de História ===
@login_required
def iniciar_leitura_historia(request, aluno_id):
    nivel = str(request.GET.get('nivel', '1')).strip()
    historia_id = str(request.GET.get('historia_id', '')).strip()

    aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)

    historias_permitidas = Historia.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    )

    if historia_id.isdigit():
        historia = historias_permitidas.filter(id=int(historia_id)).first()
    else:
        historia = historias_permitidas.filter(nivel=nivel).first()

    if not historia:
        return render(request, 'palavra/sem_historias.html', {'aluno': aluno})

    blocos = [
        {
            'id': b.id,
            'ordem_bloco': b.ordem_bloco,
            'trecho_texto': b.trecho_texto,
            'imagem_url': b.imagem.url if b.imagem else None,
        }
        for b in historia.blocos.all().order_by('ordem_bloco')
    ]

    context = {
        'aluno': aluno,
        'aluno_id': aluno.id,
        'historia': historia,
        'blocos_json': json.dumps(blocos, ensure_ascii=False),
    }
    return render(request, 'palavra/leitura_historia.html', context)


@login_required
@require_POST
def salvar_resposta_historia(request):
    """Salva a resposta do aluno (texto ou voz) para cada bloco lido."""
    try:
        data = json.loads(request.body)
        aluno_id = data.get('aluno_id')
        bloco_id = data.get('bloco_id')
        resposta = str(data.get('resposta', '')).strip()
        tipo_resposta = data.get('tipo_resposta', 'texto')
        if tipo_resposta not in ('texto', 'voz'):
            tipo_resposta = 'texto'
        tempo_gasto = _limitar_inteiro(data.get('tempo_gasto', 0), 0, 7200, 0)

        if not aluno_id or not bloco_id or not resposta:
            return JsonResponse(
                {
                    'status': 'erro',
                    'mensagem': 'Preencha a resposta antes de prosseguir.',
                },
                status=400,
            )

        aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)
        bloco = get_object_or_404(
            BlocoHistoria.objects.filter(
                models.Q(historia__professor=request.user)
                | models.Q(historia__professor__isnull=True)
            ),
            id=bloco_id,
        )

        RespostaCompreensao.objects.create(
            aluno=aluno,
            bloco=bloco,
            tipo_resposta=tipo_resposta,
            resposta_aluno=resposta[:5000],
            tempo_resposta_segundos=tempo_gasto,
        )

        return JsonResponse(
            {'status': 'sucesso', 'mensagem': 'Resposta salva com sucesso!'}
        )

    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'JSON inválido.'}, status=400
        )
    except Exception:
        logger.exception('Erro interno ao salvar resposta de história')
        return JsonResponse(
            {'status': 'erro', 'mensagem': 'Erro interno ao salvar resposta.'},
            status=500,
        )


@login_required
def detalhe_resposta_historia_professor(request, resposta_id):
    """Exibe a resposta exata enviada pelo aluno vinculada ao professor."""
    resposta_obj = get_object_or_404(
        RespostaCompreensao.objects.select_related('aluno', 'bloco__historia'),
        id=resposta_id,
        aluno__professor=request.user,
    )

    context = {
        'resposta': resposta_obj,
        'aluno': resposta_obj.aluno,
        'bloco': resposta_obj.bloco,
        'historia': resposta_obj.bloco.historia,
    }
    return render(request, 'palavra/detalhe_resposta_professor.html', context)


def _validar_upload_pdf(arquivo_pdf):
    """Valida extensão, tamanho e assinatura mágica (%PDF) do arquivo enviado."""
    if not arquivo_pdf:
        return
    if arquivo_pdf.size > MAX_PDF_SIZE_BYTES:
        raise ValidationError('O arquivo PDF excede o limite máximo de 10 MB.')
    if not arquivo_pdf.name.lower().endswith('.pdf'):
        raise ValidationError('Apenas arquivos com extensão .pdf são permitidos.')
    cabecalho = arquivo_pdf.read(5)
    arquivo_pdf.seek(0)
    if cabecalho != b'%PDF-':
        raise ValidationError('O arquivo enviado não é um PDF válido.')


@login_required
def cadastrar_historia(request):
    if request.method == 'POST':
        titulo = (request.POST.get('titulo') or '').strip()
        nivel_raw = str(request.POST.get('nivel', '1')).strip()
        nivel = nivel_raw if nivel_raw in {'1', '2', '3'} else '1'
        arquivo_pdf = request.FILES.get('arquivo_pdf')

        if not titulo:
            messages.error(request, 'O título da história é obrigatório.')
            return redirect('palavra:cadastrar_historia')

        try:
            _validar_upload_pdf(arquivo_pdf)
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect('palavra:cadastrar_historia')

        with transaction.atomic():
            historia = Historia.objects.create(
                titulo=titulo,
                nivel=nivel,
                arquivo_pdf=arquivo_pdf,
                professor=request.user,
            )

            # Caso o cadastro seja manual por blocos de texto (sem PDF)
            if not arquivo_pdf:
                texto_completo_acumulado = []
                bloco_index = 1

                while f'trecho_texto_{bloco_index}' in request.POST:
                    trecho = request.POST.get(
                        f'trecho_texto_{bloco_index}', ''
                    ).strip()
                    imagem = request.FILES.get(f'imagem_bloco_{bloco_index}')

                    if trecho:
                        bloco = BlocoHistoria(
                            historia=historia,
                            ordem_bloco=bloco_index,
                            trecho_texto=trecho,
                        )
                        if imagem:
                            bloco.imagem = imagem

                        bloco.save()
                        texto_completo_acumulado.append(trecho)

                    bloco_index += 1

                historia.texto_completo = '\n\n'.join(texto_completo_acumulado)
                historia.save(update_fields=['texto_completo'])

        messages.success(request, 'História cadastrada com sucesso!')
        return redirect('palavra:cadastrar_historia')

    historias = Historia.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True)
    ).order_by('-id')
    return render(
        request, 'palavra/cadastrar_historia.html', {'historias': historias}
    )


@login_required
def listar_historias_por_nivel(request):
    nivel = str(request.GET.get('nivel', '1')).strip()
    historias = Historia.objects.filter(
        models.Q(professor=request.user) | models.Q(professor__isnull=True),
        nivel=nivel,
    ).values('id', 'titulo')

    return JsonResponse({
        'status': 'sucesso',
        'historias': list(historias),
    })


@login_required
@require_POST
def editar_historia(request, historia_id):
    """Atualiza título, nível e opcionalmente substitui o PDF refazendo os blocos."""
    historia = get_object_or_404(
        Historia, id=historia_id, professor=request.user
    )

    titulo = (request.POST.get('titulo') or '').strip()
    nivel_raw = str(request.POST.get('nivel', '1')).strip()
    nivel = nivel_raw if nivel_raw in {'1', '2', '3'} else '1'
    novo_pdf = request.FILES.get('arquivo_pdf')

    if not titulo:
        messages.error(request, 'O título da história não pode ficar em branco.')
        return redirect('palavra:cadastrar_historia')

    try:
        _validar_upload_pdf(novo_pdf)

        with transaction.atomic():
            historia.titulo = titulo
            historia.nivel = nivel

            if novo_pdf:
                if historia.arquivo_pdf:
                    historia.arquivo_pdf.delete(save=False)

                for bloco in historia.blocos.all():
                    if bloco.imagem:
                        bloco.imagem.delete(save=False)
                historia.blocos.all().delete()

                historia.arquivo_pdf = novo_pdf
                historia.save()
                transaction.on_commit(
                    lambda h_id=historia.id: fatiar_pdf_em_blocos(h_id)
                )
            else:
                historia.save(update_fields=['titulo', 'nivel'])

        messages.success(
            request, f'História "{historia.titulo}" atualizada com sucesso!'
        )
    except ValidationError as exc:
        messages.error(request, exc.message)
    except ProtectedError:
        messages.error(
            request,
            'Não é possível substituir o PDF pois já existem respostas de alunos vinculadas a esta história.',
        )
    except Exception:
        logger.exception('Erro ao atualizar história ID=%s', historia_id)
        messages.error(request, 'Erro interno ao atualizar a história.')

    return redirect('palavra:cadastrar_historia')


@login_required
@require_POST
def excluir_historia(request, historia_id):
    historia = get_object_or_404(
        Historia, id=historia_id, professor=request.user
    )

    try:
        with transaction.atomic():
            if historia.arquivo_pdf:
                historia.arquivo_pdf.delete(save=False)
            for bloco in historia.blocos.all():
                if bloco.imagem:
                    bloco.imagem.delete(save=False)
            historia.delete()

        messages.success(request, 'História eliminada com sucesso!')
    except ProtectedError:
        messages.error(
            request,
            'Não é possível excluir esta história pois já existem respostas de alunos vinculadas a ela.',
        )

    return redirect('palavra:cadastrar_historia')