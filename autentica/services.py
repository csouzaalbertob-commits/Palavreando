from django.db import models
import json
import logging
from collections import Counter
from django.db import models
from django.db.models import Count, Prefetch, Sum, Value
from django.db.models.functions import Coalesce

from alunos.models import Aluno, AnoLetivo, Matricula, ResultadoLeitura
from palavra.models import (
    HistoricoDitado,
    RespostaCompreensao,
    ResultadoOuvirEFalar,
)

logger = logging.getLogger(__name__)


def resolver_ciclo_letivo(request):
    """
    Resolve o ciclo letivo selecionado (?ano=YYYY) ou retorna o AnoLetivo vigente.
    Retorna (ciclo_selecionado, anos_disponiveis, somente_leitura).
    """
    ciclo_vigente = AnoLetivo.obter_vigente()
    anos_disponiveis = list(AnoLetivo.objects.all().order_by('-ano'))

    ano_param = str(request.GET.get('ano', '')).strip()
    ciclo_selecionado = ciclo_vigente

    if ano_param.isdigit():
        encontrado = AnoLetivo.objects.filter(ano=int(ano_param)).first()
        if encontrado:
            ciclo_selecionado = encontrado

    somente_leitura = bool(ciclo_selecionado.encerrado or not ciclo_selecionado.ativo)
    return ciclo_selecionado, anos_disponiveis, somente_leitura


def _extrair_palavras_demora(valor_bruto, contador: Counter) -> None:
    if not valor_bruto:
        return

    if isinstance(valor_bruto, str):
        try:
            palavras = json.loads(valor_bruto)
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("Falha ao decodificar JSON de palavras_com_demora: %s", exc)
            return
    else:
        palavras = valor_bruto

    if not isinstance(palavras, (list, tuple)):
        return

    for item in palavras:
        texto_p = item.get('palavra', '') if isinstance(item, dict) else str(item or '')
        chave = texto_p.strip().upper()
        if chave:
            contador[chave] += 1


def montar_contexto_dashboard(professor, ciclo_selecionado):
    """
    Monta todos os indicadores, gráficos, rankings e históricos do dashboard
    filtrados estritamente pelo professor logado e pelo AnoLetivo selecionado.
    """
    # 1. Alunos matriculados no ciclo selecionado (com fallback para campo legado ano_letivo)
    matriculas_qs = (
        Matricula.objects.select_related('aluno', 'turma', 'ano_letivo')
        .filter(
            ano_letivo=ciclo_selecionado,
            aluno__professor=professor,
        )
        .exclude(situacao='arquivado')
        .order_by('aluno__nome_completo')
    )
    mapa_matriculas = {m.aluno_id: m for m in matriculas_qs}

    if mapa_matriculas:
        alunos_qs = Aluno.todos_registros.filter(id__in=mapa_matriculas.keys())
    else:
        alunos_qs = Aluno.objects.filter(
            professor=professor,
            ano_letivo=ciclo_selecionado.ano,
        )

    alunos = list(
        alunos_qs.prefetch_related(
            Prefetch(
                'resultados',
                queryset=ResultadoLeitura.objects.filter(
                    matricula__ano_letivo=ciclo_selecionado
                ).order_by('data_realizacao'),
                to_attr='lista_60s',
            ),
            Prefetch(
                'resultados_ouvir_falar',
                queryset=ResultadoOuvirEFalar.objects.filter(
                    matricula__ano_letivo=ciclo_selecionado
                ).order_by('data_realizacao'),
                to_attr='lista_ouvir_falar',
            ),
        ).order_by('nome_completo')
    )
    total_alunos = len(alunos)

    # 2. Top 10 Alunos para o Gráfico Combinado
    labels_grafico = []
    dados_60s = []
    dados_ouvir_falar = []
    dados_projecao = []

    for aluno in alunos[:10]:
        nome_curto = (
            aluno.nome_completo.split()[0]
            if getattr(aluno, 'nome_completo', None)
            else str(aluno)
        )
        labels_grafico.append(nome_curto)

        historico_60s = getattr(aluno, 'lista_60s', [])
        historico_of = getattr(aluno, 'lista_ouvir_falar', [])

        max_60s = max((r.pontuacao_total for r in historico_60s), default=0)
        max_ouvir_falar = max((r.pontuacao_total for r in historico_of), default=0)

        dados_60s.append(max_60s)
        dados_ouvir_falar.append(max_ouvir_falar)

        maior_combinado = max(max_60s, max_ouvir_falar)
        dados_projecao.append(round(maior_combinado * 1.15, 1))

    # 3. Recordes de Leitura e Tendência no Ciclo
    alunos_recordes = []
    for aluno in alunos:
        historico_60s = getattr(aluno, 'lista_60s', [])
        historico_of = getattr(aluno, 'lista_ouvir_falar', [])

        total_testes = len(historico_60s) + len(historico_of)

        res_60s_max = max(historico_60s, key=lambda r: r.pontuacao_total, default=None)
        res_of_max = max(historico_of, key=lambda r: r.pontuacao_total, default=None)

        pts_60s = res_60s_max.pontuacao_total if res_60s_max else 0
        pts_of = res_of_max.pontuacao_total if res_of_max else 0

        if pts_of > pts_60s:
            maior_pontuacao = pts_of
            data_recorde = res_of_max.data_realizacao
        else:
            maior_pontuacao = pts_60s
            data_recorde = res_60s_max.data_realizacao if res_60s_max else None

        todos_testes = sorted(
            [{'pts': r.pontuacao_total, 'data': r.data_realizacao} for r in historico_60s]
            + [{'pts': r.pontuacao_total, 'data': r.data_realizacao} for r in historico_of],
            key=lambda x: x['data'],
        )

        tendencia = 'sem_dados'
        taxa_evolucao = 0

        if len(todos_testes) >= 2:
            ultimo = todos_testes[-1]['pts']
            penultimo = todos_testes[-2]['pts']

            if penultimo > 0:
                variacao = round(((ultimo - penultimo) / penultimo) * 100)
            else:
                variacao = 100 if ultimo > 0 else 0

            taxa_evolucao = abs(variacao)
            if variacao > 0:
                tendencia = 'subindo'
            elif variacao < 0:
                tendencia = 'caindo'
            else:
                tendencia = 'estavel'
        elif len(todos_testes) == 1:
            tendencia = 'inicial'

        mat_aluno = mapa_matriculas.get(aluno.id)
        alunos_recordes.append({
            'aluno': aluno,
            'matricula': mat_aluno,
            'total_testes': total_testes,
            'maior_pontuacao': maior_pontuacao,
            'data_recorde': data_recorde,
            'tendencia': tendencia,
            'taxa_evolucao': taxa_evolucao,
        })

    alunos_recordes.sort(key=lambda x: x['maior_pontuacao'], reverse=True)

    # 4. Destaques (Melhor Aluno e Aluno com Dificuldade)
    melhor_aluno = None
    aluno_dificuldade = None

    if alunos_recordes:
        melhor_item = alunos_recordes[0]
        if melhor_item['maior_pontuacao'] > 0:
            melhor_aluno = {
                'nome_completo': melhor_item['aluno'].nome_completo,
                'maior_pontuacao': melhor_item['maior_pontuacao'],
                'data_recorde': melhor_item['data_recorde'],
            }

        pior_item = alunos_recordes[-1]
        aluno_dificuldade = {
            'nome_completo': pior_item['aluno'].nome_completo,
            'menor_pontuacao': pior_item['maior_pontuacao'],
            'data_recorde': pior_item['data_recorde'],
        }

    # 5. Ranking do Ciclo
    ranking_alunos = (
        alunos_qs.annotate(
            pontuacao_total=Coalesce(
                Sum(
                    'resultados__pontuacao_total',
                    filter=models.Q(resultados__matricula__ano_letivo=ciclo_selecionado),
                ),
                Value(0),
            )
        )
        .order_by('-pontuacao_total')[:5]
    )

    # 6. Palavras com Maior Demora no Ciclo
    contador_demora = Counter()
    for aluno in alunos:
        for res in getattr(aluno, 'lista_60s', []):
            _extrair_palavras_demora(res.palavras_com_demora, contador_demora)
        for res in getattr(aluno, 'lista_ouvir_falar', []):
            _extrair_palavras_demora(res.palavras_com_demora, contador_demora)

    palavras_dificuldade = [
        {'texto': p, 'total_atrasos': qtd}
        for p, qtd in contador_demora.most_common(5)
    ]

    # 7. Histórico de Ditados no Ciclo
    alunos_ditado = (
        alunos_qs.filter(historicos_ditado__matricula__ano_letivo=ciclo_selecionado)
        .prefetch_related(
            Prefetch(
                'historicos_ditado',
                queryset=HistoricoDitado.objects.filter(
                    matricula__ano_letivo=ciclo_selecionado
                )
                .select_related('frase')
                .order_by('-data_registro'),
            )
        )
        .distinct()
    )

    cards_alunos_ditado = []
    for aluno in alunos_ditado:
        historicos = list(aluno.historicos_ditado.all())
        qtd_ditados = len(historicos)

        if qtd_ditados > 0:
            total_pontos = sum(h.pontuacao for h in historicos)
            total_tempo = sum(getattr(h, 'tempo_gasto', 0) for h in historicos)
            media_pontos = round(total_pontos / qtd_ditados)

            cards_alunos_ditado.append({
                'aluno': aluno,
                'historicos': historicos,
                'qtd_ditados': qtd_ditados,
                'media_pontos': media_pontos,
                'tempo_total': total_tempo,
            })

    # 8. Leitura Dinâmica de Compreensão (Histórias) no Ciclo
    leituras_recentes = (
        RespostaCompreensao.objects.filter(
            aluno__professor=professor,
            matricula__ano_letivo=ciclo_selecionado,
        )
        .select_related('aluno', 'bloco__historia')
        .annotate(total_blocos_historia=Count('bloco__historia__blocos', distinct=True))
        .order_by('-data_realizacao')
    )

    historico_leituras = {}
    for resp in leituras_recentes:
        aluno = resp.aluno
        historia = resp.bloco.historia
        chave = (aluno.id, historia.id)

        if chave not in historico_leituras:
            historico_leituras[chave] = {
                'aluno_nome': aluno.nome_completo,
                'historia_titulo': historia.titulo,
                'total_blocos_historia': resp.total_blocos_historia,
                'blocos_lidos': 0,
                'respostas': [],
                'ultima_data': resp.data_realizacao,
            }

        historico_leituras[chave]['blocos_lidos'] += 1
        historico_leituras[chave]['respostas'].append({
            'ordem_bloco': resp.bloco.ordem_bloco,
            'trecho_texto': resp.bloco.trecho_texto,
            'resposta_aluno': resp.resposta_aluno,
            'tipo_resposta': resp.tipo_resposta,
            'tempo': resp.tempo_resposta_segundos,
        })

    return {
        'total_alunos': total_alunos,
        'melhor_aluno': melhor_aluno,
        'aluno_dificuldade': aluno_dificuldade,
        'alunos_recordes': alunos_recordes,
        'ranking_alunos': ranking_alunos,
        'palavras_dificuldade': palavras_dificuldade,
        'cards_alunos_ditado': cards_alunos_ditado,
        'labels_grafico_json': json.dumps(labels_grafico),
        'dados_60s_json': json.dumps(dados_60s),
        'dados_ouvir_falar_json': json.dumps(dados_ouvir_falar),
        'dados_projecao_json': json.dumps(dados_projecao),
        'leituras': list(historico_leituras.values()),
    }