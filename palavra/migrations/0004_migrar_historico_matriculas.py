from django.db import migrations


def popular_matriculas_e_resultados(apps, schema_editor):
    AnoLetivo = apps.get_model('alunos', 'AnoLetivo')
    Turma = apps.get_model('alunos', 'Turma')
    AtribuicaoDocente = apps.get_model('alunos', 'AtribuicaoDocente')
    Aluno = apps.get_model('alunos', 'Aluno')
    Matricula = apps.get_model('alunos', 'Matricula')
    ResultadoLeitura = apps.get_model('alunos', 'ResultadoLeitura')

    ResultadoOuvirEFalar = apps.get_model('palavra', 'ResultadoOuvirEFalar')
    PartidaBatalha = apps.get_model('palavra', 'PartidaBatalha')
    ResultadoDitado = apps.get_model('palavra', 'ResultadoDitado')
    HistoricoDitado = apps.get_model('palavra', 'HistoricoDitado')
    RespostaCompreensao = apps.get_model('palavra', 'RespostaCompreensao')

    ciclo_2026, _ = AnoLetivo.objects.get_or_create(
        ano=2026,
        defaults={'descricao': 'Ano Letivo 2026', 'ativo': True},
    )
    if not AnoLetivo.objects.filter(ativo=True).exists():
        ciclo_2026.ativo = True
        ciclo_2026.save(update_fields=['ativo'])

    mapa_matricula_atual = {}

    for aluno in Aluno.objects.all().iterator():
        ano_aluno = aluno.ano_letivo or 2026
        ciclo, _ = AnoLetivo.objects.get_or_create(
            ano=ano_aluno,
            defaults={'descricao': f'Ano Letivo {ano_aluno}', 'ativo': (ano_aluno == 2026)},
        )

        turma_obj, _ = Turma.objects.get_or_create(
            escola=aluno.escola,
            ano_letivo=ciclo,
            professor_titular=aluno.professor,
            serie=aluno.serie or '',
            nome=aluno.turma or 'Única',
        )

        if aluno.professor_id:
            AtribuicaoDocente.objects.get_or_create(
                professor_id=aluno.professor_id,
                turma=turma_obj,
                defaults={'papel': 'titular', 'ativo': True},
            )

        situacao_map = {
            'arquivado': 'arquivado',
            'transferido': 'transferido',
        }
        situacao = situacao_map.get(aluno.status, 'cursando')

        mat, _ = Matricula.objects.get_or_create(
            aluno=aluno,
            ano_letivo=ciclo,
            defaults={
                'turma': turma_obj,
                'situacao': situacao,
            },
        )
        mapa_matricula_atual[aluno.id] = mat.id

    for aluno_id, mat_id in mapa_matricula_atual.items():
        ResultadoLeitura.objects.filter(aluno_id=aluno_id, matricula__isnull=True).update(matricula_id=mat_id)
        ResultadoOuvirEFalar.objects.filter(aluno_id=aluno_id, matricula__isnull=True).update(matricula_id=mat_id)
        ResultadoDitado.objects.filter(aluno_id=aluno_id, matricula__isnull=True).update(matricula_id=mat_id)
        HistoricoDitado.objects.filter(aluno_id=aluno_id, matricula__isnull=True).update(matricula_id=mat_id)
        RespostaCompreensao.objects.filter(aluno_id=aluno_id, matricula__isnull=True).update(matricula_id=mat_id)
        PartidaBatalha.objects.filter(jogador_1_id=aluno_id, matricula_j1__isnull=True).update(matricula_j1_id=mat_id)
        PartidaBatalha.objects.filter(jogador_2_id=aluno_id, matricula_j2__isnull=True).update(matricula_j2_id=mat_id)


class Migration(migrations.Migration):

    dependencies = [
        ('palavra', '0003_historicoditado_matricula_and_more'),
        ('alunos', '0004_anoletivo_alter_aluno_escola_alter_aluno_professor_and_more'),
    ]

    operations = [
        migrations.RunPython(popular_matriculas_e_resultados, migrations.RunPython.noop),
    ]
