# alunos/urls.py
from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

app_name = 'alunos'

urlpatterns = [     
    path('lista/', views.lista_alunos, name='lista_alunos'),
    path('aluno/novo/', views.cadastrar_aluno, name='cadastrar_aluno'),
    path('aluno/<int:aluno_id>/carteirinha/', views.carteirinha, name='carteirinha'),
    path('salvar-resultado/', views.salvar_resultado, name='salvar_resultado'),
    path('api/ficha-aluno/<int:aluno_id>/', views.api_ficha_aluno, name='api_ficha_aluno'),
    path('aluno/<int:aluno_id>/alterar-status/', views.alterar_status_aluno, name='alterar_status_aluno'),
    path('todos/', views.todos_alunos, name='todos_alunos'),
]