from io import BytesIO
from django.core.files import File
from django.db import models
from django.db.models import Avg, Max
from django.utils import timezone
import qrcode
from django.contrib.auth.models import User

from autentica.models import Escola

class AlunoAtivoManager(models.Manager):
    """Retorna por padrão apenas alunos que NÃO estão arquivados."""
    def get_queryset(self):
        return super().get_queryset().exclude(status='arquivado')
    
NIVEIS_ENSINO = [
    ('EF1', 'Ensino Fundamental I'),
    ('EF2', 'Ensino Fundamental II'),
    ('EM', 'Ensino Médio'),
]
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
   turma = models.CharField(max_length=50)
   serie = models.CharField(max_length=50)
   foto = models.ImageField(upload_to='fotos_alunos/', null=True, blank=True)
   qr_code = models.ImageField(upload_to='qr_codes_alunos/', null=True, blank=True)
   status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='ativo',
        verbose_name='Status'
    )
   arquivado_em = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Data de Arquivamento'
    )
   objects = AlunoAtivoManager()
   # Manager secundário: enxerga absolutamente todos (inclusive arquivados)
   todos_registros = models.Manager()

   ano_letivo = models.PositiveIntegerField(
        default=2026,
        verbose_name='Ano Letivo'
    )
   atualizado_em = models.DateTimeField(auto_now=True)

   def arquivar(self):
        self.status = 'arquivado'
        self.save(update_fields=['status', 'atualizado_em'])
        
   def ativar(self):
        self.status = 'ativo'
        self.save(update_fields=['status', 'atualizado_em'])

   def promover(self, nova_serie=None, nova_turma=None):
        """Promove o aluno para o próximo ano letivo e avança a série."""
        self.status = 'promovido'
        self.ano_letivo += 1
        if nova_serie:
            self.serie = nova_serie
        elif str(self.serie).isdigit():
            # Se a série for numérica (ex: '2'), avança automaticamente para '3'
            self.serie = str(int(self.serie) + 1)
        if nova_turma:
            self.turma = nova_turma
        self.save()

   def manter(self, nova_turma=None):
        """Mantém o aluno na mesma série no próximo ano letivo (reprovado)."""
        self.status = 'mantido'
        self.ano_letivo += 1
        if nova_turma:
            self.turma = nova_turma
        self.save()
   
   # Chaves Estrangeiras
   escola = models.ForeignKey(
      'autentica.Escola', on_delete=models.CASCADE, related_name='alunos'
   )
   professor = models.ForeignKey(
      User,
      on_delete=models.CASCADE,
      related_name='alunos_cadastrados',
      null=True,
      blank=True,
  )

   def __str__(self):
    return self.nome_completo

class ResultadoLeitura(models.Model):
  aluno = models.ForeignKey(
      Aluno, on_delete=models.CASCADE, related_name='resultados'
  )
  pontuacao_total = models.IntegerField(default=0)
  palavras_acertadas = models.IntegerField(default=0)
  palavras_ignoradas = models.IntegerField(default=0)

  # Métricas de Fluência
  tempo_segundos = models.IntegerField(
      default=60
  )  # Tempo total que levou na leitura
  ppm = models.IntegerField(default=0)  # Palavras por Minuto
  precisao = models.FloatField(default=0.0)  # Porcentagem de acerto

  # Listas de palavras para o diagnóstico (Salvas em JSON)
  palavras_com_demora = models.JSONField(
      default=list
  )  # ex: ["SUBSTANTIVO", "PARALELEPIPEDO"]
  palavras_puladas = models.JSONField(default=list)  # ex: ["ENTRETANTO"]
  palavras_erradas = models.JSONField(default=list)  # ex: ["PISCINA"]

  data_realizacao = models.DateTimeField(auto_now_add=True)

  def save(self, *args, **kwargs):
    # Cálculo do PPM: (Palavras lidas / Tempo em seg) * 60
    if self.tempo_segundos > 0:
      self.ppm = int((self.palavras_acertadas / self.tempo_segundos) * 60)

    # Cálculo da Precisão: (Acertos / Total de palavras) * 100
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
    return f"Resultado: {self.aluno.nome_completo} ({self.pontuacao_total} pts)"

#Aluno e Status
