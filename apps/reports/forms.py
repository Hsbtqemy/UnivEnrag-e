from django import forms

from apps.actors.forms import ActorNameFormMixin
from apps.core.uploads import validate_document

BODY_HELP = (
    "Ce qui a été dit, décidé, ce qu'il reste à faire. Une ligne vide fait un paragraphe ; "
    "**gras** ; pour une liste, une ligne vide puis « - » en début de chaque ligne ; un lien : "
    "[texte](https://…). "
    "Évitez d'y nommer des personnes qui ne l'ont pas souhaité : le compte rendu peut un "
    "jour être publié."
)


class ReportForm(ActorNameFormMixin, forms.Form):
    body = forms.CharField(
        label="Texte",
        required=False,
        widget=forms.Textarea(attrs={"rows": 14}),
        help_text=BODY_HELP,
    )
    link = forms.URLField(
        label="Lien vers des notes ailleurs",
        required=False,
        max_length=500,
        assume_scheme="https",
        help_text="Facultatif : un pad, un dossier partagé…",
        widget=forms.URLInput(attrs={"placeholder": "https://"}),
    )
    attachment = forms.FileField(
        label="Fichier",
        required=False,
        help_text="Facultatif : PDF, Word (.doc, .docx) ou OpenDocument (.odt), 20 Mo au plus.",
        # Pas de ClearableFileInput : « Retirer le fichier actuel » est une case à part.
        widget=forms.FileInput(attrs={"accept": ".pdf,.doc,.docx,.odt"}),
    )
    remove_attachment = forms.BooleanField(label="Retirer le fichier actuel", required=False)
    name_hidden = forms.BooleanField(
        label="Ne pas afficher mon nom si le compte rendu devient public", required=False
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, has_attachment: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        # Le champ du nom en dernier, juste avant d'enregistrer, comme ailleurs.
        self.order_fields(
            ["body", "link", "attachment", "remove_attachment", "author_name", "name_hidden"]
        )
        if not has_attachment:
            del self.fields["remove_attachment"]

    def clean_attachment(self):
        upload = self.cleaned_data.get("attachment")
        if upload:
            validate_document(upload)
        return upload


class PublishForm(forms.Form):
    is_public = forms.BooleanField(label="Publier le texte sur la page publique", required=False)
    attachment_public = forms.BooleanField(
        label="Publier aussi le fichier et le lien", required=False
    )


class HideForm(forms.Form):
    reason = forms.CharField(
        label="Motif, affiché à la place du compte rendu", max_length=300, required=False
    )
