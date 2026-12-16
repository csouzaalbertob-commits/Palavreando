import logging

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render

from .forms import (
    AtualizarProfessorForm,
    CadastroProfessorForm,
    PerfilProfessorForm,
)
from .models import DRE, Escola, PerfilProfessor
from .services import montar_contexto_dashboard, resolver_ciclo_letivo

logger = logging.getLogger(__name__)

app_name = 'autentica'


@login_required
def editar_perfil_professor(request):
    perfil, _ = PerfilProfessor.objects.get_or_create(usuario=request.user)

    if request.method == 'POST':
        form = AtualizarProfessorForm(request.POST, instance=request.user)
        form_perfil = PerfilProfessorForm(
            request.POST, request.FILES, instance=perfil
        )

        if form.is_valid() and form_perfil.is_valid():
            form.save()
            form_perfil.save()
            messages.success(request, 'Seus dados foram atualizados com sucesso!')
            return redirect('autentica:editar_perfil')
    else:
        form = AtualizarProfessorForm(instance=request.user)
        form_perfil = PerfilProfessorForm(instance=perfil)

    return render(
        request,
        'autentica/atualiza_professor.html',
        {'form': form, 'form_perfil': form_perfil},
    )


@login_required
def dashboard(request):
    ciclo_selecionado, anos_disponiveis, somente_leitura = resolver_ciclo_letivo(request)
    context = montar_contexto_dashboard(request.user, ciclo_selecionado)
    context.update({
        'ciclo_selecionado': ciclo_selecionado,
        'anos_disponiveis': anos_disponiveis,
        'somente_leitura': somente_leitura,
    })
    return render(request, 'autentica/dashboard.html', context)


def buscar_dres_por_cidade(request):
    cidade_id = request.GET.get('cidade_id', '').strip()
    if not cidade_id.isdigit():
        return JsonResponse([], safe=False)

    dres = DRE.objects.filter(cidade_id=int(cidade_id)).values('id', 'nome')
    return JsonResponse(list(dres), safe=False)


def buscar_escolas_por_dre(request):
    dre_id = request.GET.get('dre_id', '').strip()
    if not dre_id.isdigit():
        return JsonResponse([], safe=False)

    escolas = Escola.objects.filter(dre_id=int(dre_id)).values('id', 'nome')
    return JsonResponse(list(escolas), safe=False)


def cadastro_professor(request):
    if request.user.is_authenticated:
        return redirect('autentica:dashboard')

    if request.method == 'POST':
        form = CadastroProfessorForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(
                request,
                f'Conta criada com sucesso! Bem-vindo, Prof.'
                f' {user.first_name or user.username}.',
            )
            return redirect('autentica:dashboard')
        else:
            messages.error(request, 'Por favor, corrija os erros apontados no formulário.')
    else:
        form = CadastroProfessorForm()

    return render(request, 'autentica/cadastro_professor.html', {'form': form})