from django.db.models import Avg, Count, Q, Sum
from alunos.models import Aluno, AnoLetivo, Matricula, ResultadoLeitura
from palavra.models import (
    HistoricoDitado,
    PartidaBatalha,
    RespostaCompreensao,
    ResultadoDitado,
    ResultadoOuvirEFalar,
)


def resolver_ciclo_letivo(request):
    """
    Retorna (ano_selecionado, anos_disponiveis, somente_leitura).
    Por padrão filtra o AnoLetivo vigente (ativo=True).
    Se ?ano=YYYY for passado na URL, carrega aquele ciclo; se encerrado ou
    diferente do vigente, sinaliza somente_leitura=True para a interface.
    """
    ciclo_vigente = AnoLetivo.obter_vigente()
    anos_disponiveis = list(AnoLetivo.objects.all().order_by('-ano'))

    ano_param = request.GET.get('ano')
    ciclo_selecionado = ciclo_vigente

    if ano_param and str(ano_param).isdigit():
        encontrado = AnoLetivo.objects.filter(ano=int(ano_param)).first()
        if encontrado:
            ciclo_selecionado = encontrado

    somente_leitura = bool(ciclo_selecionado.encerrado or not ciclo_selecionado.ativo)
    return ciclo_selecionado, anos_disponiveis, somente_leitura


def obter_matriculas_do_professor(professor, ciclo_letivo):
    """
    Retorna as matrículas do ciclo selecionado pertencentes ao professor,
    já com select_related para evitar consultas N+1.
    """
    return (
        Matricula.objects.select_related('aluno', 'turma', 'ano_letivo')
        .filter(
            ano_letivo=ciclo_letivo,
            aluno__professor=professor,
        )
        .exclude(situacao='arquivado')
        .order_by('turma__serie', 'turma__nome', 'aluno__nome_completo')
    )


def resumir_desempenho_matricula(matricula):
    """
    Consolida todas as atividades pedagógicas vinculadas a uma Matrícula específica
    (preservando a separação histórica entre anos letivos).
    """
    leituras_60s = ResultadoLeitura.objects.filter(matricula=matricula)
    ouvir_falar = ResultadoOuvirEFalar.objects.filter(matricula=matricula)
    ditados = ResultadoDitado.objects.filter(matricula=matricula)
    historias = RespostaCompreensao.objects.filter(matricula=matricula)
    batalhas = PartidaBatalha.objects.filter(
        Q(matricula_j1=matricula) | Q(matricula_j2=matricula),
        status='finalizada',
    )

    agg_60s = leituras_60s.aggregate(
        total=Count('id'),
        pontos=Sum('pontuacao_total'),
        media_ppm=Avg('ppm'),
        media_precisao=Avg('precisao'),
    )
    agg_of = ouvir_falar.aggregate(
        total=Count('id'),
        pontos=Sum('pontuacao_total'),
    )
    agg_dit = ditados.aggregate(
        total=Count('id'),
        pontos=Sum('pontuacao'),
        media_nota=Avg('pontuacao'),
    )

    pontos_totais = (
        (agg_60s['pontos'] or 0)
        + (agg_of['pontos'] or 0)
        + (agg_dit['pontos'] or 0)
    )

    return {
        'matricula': matricula,
        'aluno': matricula.aluno,
        'turma': matricula.turma,
        'ano_letivo': matricula.ano_letivo,
        'situacao': matricula.get_situacao_display(),
        'pontos_totais': pontos_totais,
        'qtd_60s': agg_60s['total'] or 0,
        'media_ppm': round(agg_60s['media_ppm'] or 0, 1),
        'media_precisao': round(agg_60s['media_precisao'] or 0, 1),
        'qtd_ouvir_falar': agg_of['total'] or 0,
        'qtd_ditados': agg_dit['total'] or 0,
        'media_ditado': round(agg_dit['media_nota'] or 0, 1),
        'qtd_historias': historias.count(),
        'qtd_batalhas': batalhas.count(),
    }