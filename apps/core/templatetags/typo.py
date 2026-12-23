"""Typographie française dans les gabarits."""

import re

from django import template

register = template.Library()

# Une espace devant « : ; ! ? » » ou après « « » devient insécable : en grandes capitales,
# le deux-points ne part plus seul en début de ligne. Le texte reste échappé normalement.
_BEFORE = re.compile(r" +(?=[:;!?»])")
_AFTER = re.compile(r"(?<=«) +")
NNBSP = "\u202f"


@register.filter
def insecables(value):
    text = str(value)
    return _AFTER.sub(NNBSP, _BEFORE.sub(NNBSP, text))
