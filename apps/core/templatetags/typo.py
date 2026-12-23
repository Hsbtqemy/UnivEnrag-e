"""Typographie française dans les gabarits."""

import re

from django import template

register = template.Library()

# Une espace devant « : ; ! ? » » ou après « « » devient insécable : en grandes capitales,
# le deux-points ne part plus seul en début de ligne. Le texte reste échappé normalement.
_BEFORE = re.compile(r" +(?=[:;!?»])")
_AFTER = re.compile(r"(?<=«) +")
# Un dernier mot d'une ou deux lettres ne part pas seul à la ligne : « (Bât. A) ».
_SHORT_END = re.compile(r" +(?=\S{1,2}$)")
NNBSP = "\u202f"


@register.filter
def insecables(value):
    text = str(value)
    text = _AFTER.sub(NNBSP, _BEFORE.sub(NNBSP, text))
    return _SHORT_END.sub("\u00a0", text)
