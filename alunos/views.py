import base64
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.db.models import Avg, Max, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from autentica.models import Escola
from autentica.services import resolver_ciclo_letivo
from .forms import AlunoForm
from .models import Aluno, AnoLetivo, Matricula, ResultadoLeitura

logger = logging.getLogger(__name__)

app_name = 'alunos'


@login_required
def todos_alunos(request):
    status_filtro = request.GET.get('status', '')
    ciclo_selecionado, anos_disponiveis, somente_leitura = resolver_ciclo_letivo(request)

    alunos = (
        Aluno.todos_registros.filter(
            professor=request.user,
            matriculas__ano_letivo=ciclo_selecionado,
        )
        .distinct()
        .order_by('nome_completo')
    )

    if status_filtro:
        alunos = alunos.filter(status=status_filtro)

    return render(request, 'alunos/todos_alunos.html', {
        'alunos': alunos,
        'status_filtro': status_filtro,
        'ciclo_selecionado': ciclo_selecionado,
        'anos_disponiveis': anos_disponiveis,
        'somente_leitura': somente_leitura,
    })


@login_required
@require_POST
def alterar_status_aluno(request, aluno_id):
    aluno = get_object_or_404(Aluno.todos_registros, id=aluno_id, professor=request.user)
    acao = request.POST.get('acao')

    if acao == 'arquivar':
        aluno.arquivar()
        messages.warning(request, f'{aluno.nome_completo} foi arquivado.')
    elif acao == 'ativar':
        aluno.ativar()
        messages.success(request, f'{aluno.nome_completo} foi reativado com sucesso!')
    elif acao == 'promover':
        nova_serie = request.POST.get('nova_serie')
        nova_turma = request.POST.get('nova_turma')
        aluno.promover(nova_serie=nova_serie, nova_turma=nova_turma)
        messages.success(
            request,
            f'{aluno.nome_completo} foi promovido para o ano letivo {aluno.ano_letivo}!',
        )
    elif acao == 'manter':
        nova_turma = request.POST.get('nova_turma')
        aluno.manter(nova_turma=nova_turma)
        messages.info(
            request,
            f'{aluno.nome_completo} foi marcado como mantido na série para {aluno.ano_letivo}.',
        )

    return redirect(f'/palavra/aluno/ficha/?aluno_id={aluno.id}')


@login_required
def lista_alunos(request):
    ciclo_selecionado, anos_disponiveis, somente_leitura = resolver_ciclo_letivo(request)

    perfil_prof = getattr(request.user, 'perfilprofessor', None)
    escola_professor = perfil_prof.escola if perfil_prof else None

    if escola_professor:
        queryset = Aluno.objects.filter(
            escola=escola_professor,
            professor=request.user,
            matriculas__ano_letivo=ciclo_selecionado,
        ).distinct()
    elif request.user.is_superuser:
        queryset = Aluno.objects.filter(
            matriculas__ano_letivo=ciclo_selecionado
        ).distinct()
    else:
        queryset = Aluno.objects.none()

    query = request.GET.get('q')
    if query:
        queryset = queryset.filter(
            Q(nome_completo__icontains=query) | Q(turma__icontains=query)
        )

    alunos = queryset.select_related('escola').order_by('nome_completo')

    return render(request, 'alunos/lista_alunos.html', {
        'alunos': alunos,
        'ciclo_selecionado': ciclo_selecionado,
        'anos_disponiveis': anos_disponiveis,
        'somente_leitura': somente_leitura,
    })


@login_required
def cadastrar_aluno(request):
    escola_prof = None
    if (
        hasattr(request.user, 'perfilprofessor')
        and request.user.perfilprofessor.escola_id
    ):
        escola_prof = request.user.perfilprofessor.escola
    else:
        escola_prof = Escola.objects.first()

    if not escola_prof:
        messages.error(
            request,
            "Nenhuma escola cadastrada no sistema. Cadastre uma escola antes de criar alunos.",
        )
        return redirect("autentica:dashboard")

    if request.method == 'POST':
        form = AlunoForm(request.POST, request.FILES)
        if form.is_valid():
            ciclo_vigente = AnoLetivo.obter_vigente()
            aluno = form.save(commit=False)
            aluno.professor = request.user
            aluno.escola = escola_prof
            aluno.ano_letivo = ciclo_vigente.ano

            foto_base64 = request.POST.get('foto_webcam')
            if foto_base64 and 'data:image' in foto_base64:
                format_str, imgstr = foto_base64.split(';base64,')
                ext = format_str.split('/')[-1]
                data = ContentFile(
                    base64.b64decode(imgstr), name=f'aluno_{aluno.nome_completo}.{ext}'
                )
                aluno.foto = data

            aluno.save()
            aluno._garantir_turma_e_matricula(
                ano_num=ciclo_vigente.ano,
                serie=aluno.serie,
                nome_turma=aluno.turma,
                situacao='cursando',
            )
            messages.success(request, f'Aluno {aluno.nome_completo} cadastrado com sucesso!')
            return redirect('alunos:carteirinha', aluno_id=aluno.id)
    else:
        form = AlunoForm()

    return render(request, 'alunos/cadastrar_aluno.html', {'form': form})


@login_required
@require_POST
def excluir_aluno(request, aluno_id):
    aluno = get_object_or_404(Aluno.todos_registros, id=aluno_id, professor=request.user)
    nome = aluno.nome_completo
    aluno.arquivar()
    messages.success(request, f'O aluno "{nome}" foi removido da sua lista.')
    return redirect('alunos:lista_alunos')


@login_required
def carteirinha(request, aluno_id):
    aluno = get_object_or_404(Aluno.todos_registros, id=aluno_id, professor=request.user)
    return render(request, 'alunos/carteirinha.html', {'aluno': aluno})


@login_required
@require_POST
def salvar_resultado(request):
    try:
        data = json.loads(request.body)
        aluno_id = data.get('aluno_id')

        aluno = get_object_or_404(Aluno, id=aluno_id, professor=request.user)
        ResultadoLeitura.objects.create(
            aluno=aluno,
            matricula=aluno.matricula_atual,
            pontuacao_total=data.get('pontuacao', 0),
            palavras_acertadas=data.get('acertos', 0),
            palavras_ignoradas=data.get('erros', 0),
            palavras_com_demora=data.get('demoradas', []),
            palavras_puladas=data.get('puladas', []),
            palavras_erradas=data.get('erradas', []),
        )
        return JsonResponse(
            {'status': 'sucesso', 'message': 'Resultado salvo com sucesso!'}
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'erro', 'message': 'JSON inválido.'}, status=400
        )
    except Exception as exc:
        logger.exception("Erro ao salvar resultado de leitura 60s: %s", exc)
        return JsonResponse(
            {'status': 'erro', 'message': 'Erro interno ao salvar resultado.'}, status=500
        )


def _extrair_lista_palavras(valor_campo):
    if not valor_campo:
        return []

    dados = valor_campo
    if isinstance(valor_campo, str):
        valor_str = valor_campo.strip()
        if not valor_str or valor_str == '[]':
            return []
        try:
            dados = json.loads(valor_str)
        except (json.JSONDecodeError, TypeError):
            return [p.strip().upper() for p in valor_str.split(',') if p.strip()]

    palavras_extraidas = []

    if isinstance(dados, list):
        for item in dados:
            if isinstance(item, dict):
                palavra = (
                    item.get('palavra')
                    or item.get('palavra_real')
                    or item.get('texto')
                )
                if palavra:
                    errada = item.get('palavra_errada')
                    if errada:
                        palavras_extraidas.append(f"{str(palavra).upper()} (falou: {errada})")
                    else:
                        palavras_extraidas.append(str(palavra).strip().upper())
            elif item:
                palavras_extraidas.append(str(item).strip().upper())

    return palavras_extraidas


@login_required
def api_ficha_aluno(request, aluno_id):
    aluno = get_object_or_404(Aluno.todos_registros, pk=aluno_id, professor=request.user)
    ciclo_selecionado, _, _ = resolver_ciclo_letivo(request)

    resultados = ResultadoLeitura.objects.filter(
        aluno=aluno,
        matricula__ano_letivo=ciclo_selecionado,
    ).order_by('data_realizacao')

    total_testes = resultados.count()
    media_ppm = resultados.aggregate(Avg('ppm'))['ppm__avg'] or 0
    media_precisao = resultados.aggregate(Avg('precisao'))['precisao__avg'] or 0
    maior_pontuacao = resultados.aggregate(Max('pontuacao_total'))['pontuacao_total__max'] or 0

    labels_datas = []
    pontuacoes_historico = []

    for res in resultados:
        labels_datas.append(res.data_realizacao.strftime('%d/%m %H:%M'))
        pontuacoes_historico.append(res.pontuacao_total)

    predicao = []
    tendencia_texto = "Estável"

    if len(pontuacoes_historico) >= 2:
        ultimo = pontuacoes_historico[-1]
        penultimo = pontuacoes_historico[-2]
        diferenca = ultimo - penultimo
        labels_datas.extend(['Prox. 1', 'Prox. 2'])
        predicao = [None] * (len(pontuacoes_historico) - 1)
        predicao.append(ultimo)
        p1 = max(0, round(ultimo + diferenca))
        p2 = max(0, round(p1 + diferenca))
        predicao.extend([p1, p2])

        if diferenca > 0:
            tendencia_texto = f"Crescimento (+{diferenca} pts)"
        elif diferenca < 0:
            tendencia_texto = f"Apoio necessário ({diferenca} pts)"
    else:
        predicao = pontuacoes_historico.copy()

    palavras_demoradas, palavras_ignoradas, palavras_errou = [], [], []
    for res in resultados:
        palavras_demoradas.extend(_extrair_lista_palavras(res.palavras_com_demora))
        palavras_ignoradas.extend(_extrair_lista_palavras(res.palavras_puladas))
        palavras_errou.extend(_extrair_lista_palavras(res.palavras_erradas))

    matricula_ciclo = Matricula.objects.select_related('turma').filter(
        aluno=aluno, ano_letivo=ciclo_selecionado
    ).first()

    data = {
        'sucesso': True,
        'ano_letivo': ciclo_selecionado.ano,
        'nome': aluno.nome_completo,
        'serie': matricula_ciclo.turma.serie if matricula_ciclo else getattr(aluno, 'serie', ''),
        'turma': matricula_ciclo.turma.nome if matricula_ciclo else getattr(aluno, 'turma', ''),
        'foto_url': aluno.foto.url if aluno.foto else None,
        'total_testes': total_testes,
        'ppm': round(media_ppm, 1),
        'precisao': round(media_precisao, 1),
        'maior_pontuacao': maior_pontuacao,
        'labels_datas': labels_datas,
        'historico': pontuacoes_historico,
        'predicao': predicao,
        'tendencia_texto': tendencia_texto,
        'palavras_demoradas': list(set(palavras_demoradas)),
        'palavras_ignoradas': list(set(palavras_ignoradas)),
        'palavras_errou': list(set(palavras_errou)),
    }
    return JsonResponse(data)