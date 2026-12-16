from io import BytesIO
import re
import qrcode
from django.contrib.auth.models import User
from django.core.files import File
from django.db import models, transaction
from django.db.models import Avg, Max
from django.utils import timezone

from autentica.models import Escola


NIVEIS_ENSINO = [
    ('EF1', 'Ensino Fundamental I'),
    ('EF2', 'Ensino Fundamental II'),
    ('EM', 'Ensino Médio'),
]


class AlunoAtivoManager(models.Manager):
    """Retorna por padrão apenas alunos que NÃO estão arquivados."""
    def get_queryset(self):
        return super().get_queryset().exclude(status='arquivado')


class AnoLetivo(models.Model):
    ano = models.PositiveIntegerField(unique=True, verbose_name='Ano Letivo')
    descricao = models.CharField(max_length=100, blank=True, verbose_name='Descrição')
    data_inicio = models.DateField(null=True, blank=True, verbose_name='Data de Início')
    data_fim = models.DateField(null=True, blank=True, verbose_name='Data de Término')
    ativo = models.BooleanField(default=False, verbose_name='Ciclo Vigente')
    encerrado = models.BooleanField(default=False, verbose_name='Ciclo Encerrado')

    class Meta:
        ordering = ['-ano']
        verbose_name = 'Ano Letivo'
        verbose_name_plural = 'Anos Letivos'

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.ativo:
                AnoLetivo.objects.exclude(pk=self.pk).filter(ativo=True).update(ativo=False)
            super().save(*args, **kwargs)

    @classmethod
    def obter_vigente(cls):
        ciclo = cls.objects.filter(ativo=True).first()
        if ciclo:
            return ciclo
        ano_corrente = timezone.localdate().year
        ciclo, _ = cls.objects.get_or_create(
            ano=ano_corrente,
            defaults={'descricao': f'Ano Letivo {ano_corrente}', 'ativo': True},
        )
        return ciclo

    def __str__(self):
        estado = 'Vigente' if self.ativo else ('Encerrado' if self.encerrado else 'Inativo')
        return f'{self.ano} ({estado})'


class Turma(models.Model):
    TURNO_CHOICES = [
        ('manha', 'Manhã'),
        ('tarde', 'Tarde'),
        ('integral', 'Integral'),
        ('noite', 'Noite'),
    ]

    escola = models.ForeignKey(
        Escola, on_delete=models.PROTECT, related_name='turmas'
    )
    ano_letivo = models.ForeignKey(
        AnoLetivo, on_delete=models.PROTECT, related_name='turmas'
    )
    nome = models.CharField(max_length=50, verbose_name='Turma')
    serie = models.CharField(max_length=50, blank=True, verbose_name='Série / Ano')
    nivel_ensino = models.CharField(
        max_length=10, choices=NIVEIS_ENSINO, default='EF1', verbose_name='Nível de Ensino'
    )
    turno = models.CharField(max_length=20, choices=TURNO_CHOICES, default='manha')
    professor_titular = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='turmas_titulares',
        null=True,
        blank=True,
    )
    ativa = models.BooleanField(default=True)

    class Meta:
        ordering = ['-ano_letivo__ano', 'serie', 'nome']
        verbose_name = 'Turma'
        verbose_name_plural = 'Turmas'
        constraints = [
            models.UniqueConstraint(
                fields=['escola', 'ano_letivo', 'professor_titular', 'serie', 'nome'],
                name='uniq_turma_escola_ano_prof_serie_nome',
            )
        ]

    def __str__(self):
        prefixo = f'{self.serie} - ' if self.serie else ''
        return f'{prefixo}{self.nome} ({self.ano_letivo.ano})'


class AtribuicaoDocente(models.Model):
    PAPEL_CHOICES = [
        ('titular', 'Professor Titular'),
        ('auxiliar', 'Professor Auxiliar / Apoio'),
        ('aee', 'Atendimento Educacional Especializado'),
    ]

    professor = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='atribuicoes_docentes',
    )
    turma = models.ForeignKey(
        Turma,
        on_delete=models.PROTECT,
        related_name='docentes_atribuidos',
    )
    papel = models.CharField(max_length=20, choices=PAPEL_CHOICES, default='titular')
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Atribuição Docente'
        verbose_name_plural = 'Atribuições Docentes'
        constraints = [
            models.UniqueConstraint(
                fields=['professor', 'turma'],
                name='uniq_professor_turma_atribuicao',
            )
        ]

    def __str__(self):
        return f'{self.professor.get_full_name() or self.professor.username} -> {self.turma}'


class Aluno(models.Model):
    STATUS_CHOICES = [
        ('ativo', 'Ativo'),
        ('inativo', 'Inativo'),
        ('arquivado', 'Arquivado'),
        ('promovido', 'Promovido'),
        ('transferido', 'Transferido'),
        ('mantido', 'Mantido'),
        ('concluido', 'Concluído'),
    ]

    nome_completo = models.CharField(max_length=255)
    # Campos legados mantidos em sincronia com a Matricula ativa (transição segura)
    turma = models.CharField(max_length=50)
    serie = models.CharField(max_length=50)
    foto = models.ImageField(upload_to='fotos_alunos/', null=True, blank=True)
    qr_code = models.ImageField(upload_to='qr_codes_alunos/', null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='ativo',
        verbose_name='Status',
    )
    arquivado_em = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Data de Arquivamento',
    )

    objects = AlunoAtivoManager()
    todos_registros = models.Manager()

    ano_letivo = models.PositiveIntegerField(
        default=2026,
        verbose_name='Ano Letivo',
    )
    atualizado_em = models.DateTimeField(auto_now=True)

    escola = models.ForeignKey(
        'autentica.Escola', on_delete=models.PROTECT, related_name='alunos'
    )
    professor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name='alunos_cadastrados',
        null=True,
        blank=True,
    )

    @property
    def matricula_atual(self):
        return (
            self.matriculas.select_related('turma', 'ano_letivo')
            .filter(ano_letivo__ativo=True)
            .first()
            or self.matriculas.select_related('turma', 'ano_letivo').first()
        )

    @staticmethod
    def _calcular_proxima_serie(serie_atual: str) -> str:
        """Avança '2' -> '3' ou '2º Ano' -> '3º Ano' preservando sufixo."""
        texto = str(serie_atual or '').strip()
        if texto.isdigit():
            return str(int(texto) + 1)
        match = re.match(r'^(\d+)(.*)$', texto)
        if match:
            numero, sufixo = match.groups()
            return f'{int(numero) + 1}{sufixo}'
        return texto

    def _garantir_turma_e_matricula(self, ano_num: int, serie: str, nome_turma: str, situacao: str = 'cursando'):
        ciclo, _ = AnoLetivo.objects.get_or_create(
            ano=ano_num,
            defaults={'descricao': f'Ano Letivo {ano_num}'},
        )
        turma_obj, _ = Turma.objects.get_or_create(
            escola=self.escola,
            ano_letivo=ciclo,
            professor_titular=self.professor,
            serie=serie or '',
            nome=nome_turma or 'Única',
        )
        if self.professor:
            AtribuicaoDocente.objects.get_or_create(
                professor=self.professor,
                turma=turma_obj,
                defaults={'papel': 'titular', 'ativo': True},
            )
        matricula, _ = Matricula.objects.update_or_create(
            aluno=self,
            ano_letivo=ciclo,
            defaults={
                'turma': turma_obj,
                'situacao': situacao,
                'data_encerramento': None if situacao == 'cursando' else timezone.localdate(),
            },
        )
        return matricula

    @transaction.atomic
    def arquivar(self):
        self.status = 'arquivado'
        self.arquivado_em = timezone.now()
        self.save(update_fields=['status', 'arquivado_em', 'atualizado_em'])
        self.matriculas.filter(situacao='cursando').update(
            situacao='arquivado',
            data_encerramento=timezone.localdate(),
        )

    @transaction.atomic
    def ativar(self):
        self.status = 'ativo'
        self.arquivado_em = None
        self.save(update_fields=['status', 'arquivado_em', 'atualizado_em'])
        self._garantir_turma_e_matricula(
            ano_num=self.ano_letivo,
            serie=self.serie,
            nome_turma=self.turma,
            situacao='cursando',
        )

    @transaction.atomic
    def promover(self, nova_serie=None, nova_turma=None):
        """Encerra a matrícula do ciclo atual como promovida e abre nova matrícula no próximo ano."""
        ano_anterior = self.ano_letivo
        proximo_ano = ano_anterior + 1
        serie_destino = nova_serie if nova_serie else self._calcular_proxima_serie(self.serie)
        turma_destino = nova_turma if nova_turma else self.turma

        # 1. Garante e encerra o registro histórico do ciclo que está terminando
        mat_anterior = self._garantir_turma_e_matricula(
            ano_num=ano_anterior,
            serie=self.serie,
            nome_turma=self.turma,
            situacao='promovido',
        )
        mat_anterior.situacao = 'promovido'
        mat_anterior.data_encerramento = timezone.localdate()
        mat_anterior.save(update_fields=['situacao', 'data_encerramento'])

        # 2. Cria nova matrícula ativa no ciclo seguinte sem perder o histórico
        self._garantir_turma_e_matricula(
            ano_num=proximo_ano,
            serie=serie_destino,
            nome_turma=turma_destino,
            situacao='cursando',
        )

        # 3. Sincroniza campos legados para compatibilidade com views atuais
        self.status = 'promovido'
        self.ano_letivo = proximo_ano
        self.serie = serie_destino
        self.turma = turma_destino
        self.save()

    @transaction.atomic
    def manter(self, nova_turma=None):
        """Encerra a matrícula do ciclo atual como mantida e abre nova matrícula na mesma série."""
        ano_anterior = self.ano_letivo
        proximo_ano = ano_anterior + 1
        turma_destino = nova_turma if nova_turma else self.turma

        mat_anterior = self._garantir_turma_e_matricula(
            ano_num=ano_anterior,
            serie=self.serie,
            nome_turma=self.turma,
            situacao='mantido',
        )
        mat_anterior.situacao = 'mantido'
        mat_anterior.data_encerramento = timezone.localdate()
        mat_anterior.save(update_fields=['situacao', 'data_encerramento'])

        self._garantir_turma_e_matricula(
            ano_num=proximo_ano,
            serie=self.serie,
            nome_turma=turma_destino,
            situacao='cursando',
        )

        self.status = 'mantido'
        self.ano_letivo = proximo_ano
        self.turma = turma_destino
        self.save()

    def __str__(self):
        return self.nome_completo


class Matricula(models.Model):
    SITUACAO_CHOICES = [
        ('cursando', 'Cursando / Ativa'),
        ('promovido', 'Promovido'),
        ('mantido', 'Mantido / Retido'),
        ('transferido', 'Transferido'),
        ('arquivado', 'Arquivado'),
    ]

    aluno = models.ForeignKey(
        Aluno, on_delete=models.PROTECT, related_name='matriculas'
    )
    turma = models.ForeignKey(
        Turma, on_delete=models.PROTECT, related_name='matriculas'
    )
    ano_letivo = models.ForeignKey(
        AnoLetivo, on_delete=models.PROTECT, related_name='matriculas'
    )
    situacao = models.CharField(
        max_length=20, choices=SITUACAO_CHOICES, default='cursando'
    )
    data_matricula = models.DateField(default=timezone.localdate)
    data_encerramento = models.DateField(null=True, blank=True)
    observacao = models.TextField(blank=True)

    class Meta:
        ordering = ['-ano_letivo__ano', 'aluno__nome_completo']
        verbose_name = 'Matrícula'
        verbose_name_plural = 'Matrículas'
        constraints = [
            models.UniqueConstraint(
                fields=['aluno', 'ano_letivo'],
                name='uniq_aluno_matricula_por_ano',
            )
        ]

    def __str__(self):
        return f'{self.aluno.nome_completo} — {self.turma} [{self.get_situacao_display()}]'


class ResultadoLeitura(models.Model):
    aluno = models.ForeignKey(
        Aluno, on_delete=models.PROTECT, related_name='resultados'
    )
    matricula = models.ForeignKey(
        Matricula,
        on_delete=models.PROTECT,
        related_name='resultados_leitura',
        null=True,
        blank=True,
    )
    pontuacao_total = models.IntegerField(default=0)
    palavras_acertadas = models.IntegerField(default=0)
    palavras_ignoradas = models.IntegerField(default=0)

    # Métricas de Fluência
    tempo_segundos = models.IntegerField(default=60)
    ppm = models.IntegerField(default=0)
    precisao = models.FloatField(default=0.0)

    # Listas de palavras para o diagnóstico (Salvas em JSON)
    palavras_com_demora = models.JSONField(default=list)
    palavras_puladas = models.JSONField(default=list)
    palavras_erradas = models.JSONField(default=list)

    data_realizacao = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.matricula_id and self.aluno_id:
            self.matricula = self.aluno.matricula_atual

        if self.tempo_segundos > 0:
            self.ppm = int((self.palavras_acertadas / self.tempo_segundos) * 60)

        total_palavras = (
            self.palavras_acertadas
            + self.palavras_ignoradas
            + len(self.palavras_erradas)
        )
        if total_palavras > 0:
            self.precisao = round(
                (self.palavras_acertadas / total_palavras) * 100, 1
            )

        super().save(*args, **kwargs)

    def __str__(self):
        return f'Resultado: {self.aluno.nome_completo} ({self.pontuacao_total} pts)'