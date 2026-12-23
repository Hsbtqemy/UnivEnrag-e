"""Page publique (CDC §7) : présentation, actualités, contact. Aucun code d'accès."""

from itertools import groupby

from django.conf import settings
from django.contrib import messages
from django.contrib.syndication.views import Feed
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from apps.accounts.capabilities import require_capability
from apps.agenda import ical
from apps.core import ratelimit
from apps.core.access import public_view
from apps.core.markdown import render as render_markdown
from apps.core.models import SiteSettings
from apps.ideas.models import Idea
from apps.presences import services as presences_services
from apps.reports.models import EventReport

from . import services, stats
from .forms import ContactForm, NewsForm, PresentationForm
from .models import NewsPost

NEWS_PER_PAGE = 12
# Accueil public : l'affiche, puis trois rendez-vous ; sinon, les trois derniers passés.
HOME_UPCOMING = 3
HOME_PAST = 3


@require_safe
@public_view
def home(request):
    """Le visiteur voit d'abord ce qui se passe : le prochain rendez-vous en affiche, puis les
    suivants. Quand rien n'est annoncé, les derniers rendez-vous passés montrent que le
    collectif est actif (décision du porteur du projet, 23/12/2026)."""
    now = timezone.now()
    upcoming = ical.public_events().filter(end__gte=now)
    shown = list(upcoming[: HOME_UPCOMING + 1])
    past = []
    if not shown:
        past = list(ical.public_events().filter(end__lt=now).order_by("-start")[:HOME_PAST])
        # Lien vers le compte rendu seulement s'il est publié (CLAUDE.md PUB-1).
        reported = set(
            EventReport.objects.public()
            .filter(event__in=[event.pk for event in past])
            .values_list("event_id", flat=True)
        )
        for event in past:
            event.has_public_report = event.pk in reported
    return render(
        request,
        "public/home.html",
        {
            "next_event": shown[0] if shown else None,
            "following": shown[1:],
            "upcoming_count": upcoming.count() if shown else 0,
            "past_events": past,
            "news": NewsPost.objects.public()[:1],
            "permanences": presences_services.public_permanences(),
            "ideas": Idea.objects.public()
            .filter(status__in=[Idea.Status.NEW, Idea.Status.PREPARING, Idea.Status.PLANNED])
            .order_by("-created_at")[:3],
        },
    )


@require_safe
@public_view
def news_list(request):
    """La plus récente « à la une », puis les autres en cartes, rangées par mois."""
    page = Paginator(NewsPost.objects.public(), NEWS_PER_PAGE).get_page(request.GET.get("page"))
    posts = list(page.object_list)
    featured = posts.pop(0) if page.number == 1 and posts else None
    months = [
        (month, list(items))
        for month, items in groupby(
            posts, key=lambda post: timezone.localtime(post.published_at).date().replace(day=1)
        )
    ]
    return render(
        request,
        "public/news_list.html",
        {"page": page, "featured": featured, "months": months},
    )


@require_safe
@public_view
def news_detail(request, slug):
    post = get_object_or_404(NewsPost.objects.public(), slug=slug)
    others = NewsPost.objects.public()
    return render(
        request,
        "public/news_detail.html",
        {
            "post": post,
            "newer": others.filter(published_at__gt=post.published_at)
            .order_by("published_at")
            .first(),
            "older": others.filter(published_at__lt=post.published_at).first(),
        },
    )


class NewsFeed(Feed):
    """Flux RSS des actualités : on s'abonne au lieu de recevoir des e-mails (CDC §7)."""

    description = "Les actualités du collectif."

    def title(self):
        return f"Actualités — {SiteSettings.get().collective_name}"

    def link(self):
        return reverse("public:news_list")

    def items(self):
        return NewsPost.objects.public()[:20]

    def item_title(self, item):
        return item.title

    def item_description(self, item):
        return item.summary or render_markdown(item.body)

    def item_link(self, item):
        return reverse("public:news_detail", args=[item.slug])

    def item_pubdate(self, item):
        return item.published_at


_news_feed = NewsFeed()


@public_view
def news_feed(request):
    return _news_feed(request)


@public_view
def contact(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        limit, window = settings.CONTACT_RATE_LIMIT
        if not ratelimit.hit(request, "contact", limit, window):
            return render(request, "429.html", status=429)
        if not form.is_spam():  # un robot ne doit pas apprendre ce qui l'a trahi
            data = form.cleaned_data
            services.submit_contact(name=data["name"], email=data["email"], message=data["message"])
        messages.success(request, "Merci, votre message est bien arrivé.")
        return redirect("public:contact")
    return render(request, "public/contact.html", {"form": form})


@require_safe
# DÉCISION (à confirmer) : les statistiques vont avec le droit « Page publique ».
@require_capability("manage_public")
def statistics(request):
    """Pages vues, comptées sans rien retenir des personnes (décision 28)."""
    period = request.GET.get("periode", stats.DEFAULT_PERIOD)
    if period not in stats.PERIODS:
        period = stats.DEFAULT_PERIOD
    context = stats.summary(period, timezone.localdate())
    context["period"] = period
    context["periods"] = [(key, label) for key, (_, label) in stats.PERIODS.items()]
    return render(request, "gestion/statistics.html", context)


@require_capability("manage_public")
def presentation(request):
    """Le texte de présentation de la page publique, avec un aperçu avant d'enregistrer."""
    site = SiteSettings.get()
    form = PresentationForm(request.POST or None, initial={"presentation": site.presentation})
    preview = None
    if request.method == "POST" and form.is_valid():
        text = form.cleaned_data["presentation"]
        if "apercu" in request.POST:
            preview = text
        else:
            services.set_presentation(text, user=request.user)
            messages.success(request, "Présentation enregistrée.")
            return redirect("public:presentation")
    return render(request, "public/presentation_form.html", {"form": form, "preview": preview})


# --- Actualités, côté gestion : sans passer par l'administration Django -----------------


@require_capability("manage_public")
def news_manage(request):
    now = timezone.now()
    posts = NewsPost.objects.order_by("-published_at")
    return render(request, "public/news_manage.html", {"posts": posts, "now": now})


def _news_form_page(request, post=None):
    initial = NewsForm.initial_from(post) if post else None
    form = NewsForm(request.POST or None, initial=initial)
    preview = None
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if "apercu" in request.POST:
            preview = data
        elif post is None:
            post = services.create_news(user=request.user, **data)
            messages.success(request, _news_saved_message(post))
            return redirect("public:news_manage")
        else:
            services.update_news(post, user=request.user, **data)
            messages.success(request, _news_saved_message(post))
            return redirect("public:news_manage")
    return render(
        request, "public/news_form.html", {"form": form, "post": post, "preview": preview}
    )


def _news_saved_message(post) -> str:
    if not post.is_published:
        return f"« {post.title} » est enregistrée comme brouillon."
    if post.published_at > timezone.now():
        when = timezone.localtime(post.published_at)
        return f"« {post.title} » paraîtra le {when:%d/%m/%Y à %H:%M}."
    return f"« {post.title} » est publiée."


@require_capability("manage_public")
def news_new(request):
    return _news_form_page(request)


@require_capability("manage_public")
def news_edit(request, pk):
    return _news_form_page(request, get_object_or_404(NewsPost, pk=pk))


@require_capability("manage_public")
@require_POST
def news_publish(request, pk):
    post = get_object_or_404(NewsPost, pk=pk)
    published = request.POST.get("publier") == "1"
    services.set_news_published(post, user=request.user, published=published)
    messages.success(request, _news_saved_message(post))
    return redirect("public:news_manage")
