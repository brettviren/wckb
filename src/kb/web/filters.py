"""Template filters of kb web: item IDs in text made links, search excerpts marked, dates and sizes."""

import re

from markupsafe import Markup, escape

from ..ids import KIND

#: An item ID in running text: a kind's prefix and ten Crockford base32 characters (persons: per-NAME too).
_ID = re.compile(r"(?<![\w-])((?:" + "|".join(sorted(KIND, key=len, reverse=True))
                 + r")-(?:[0-9abcdefghjkmnpqrstvwxyz]{10}|(?<=per-)[a-z][a-z0-9-]*[a-z0-9]))(?![\w-])")


def link_ids(text) -> Markup:
    """TEXT, escaped, with each item ID in it a link to the item's page."""
    from flask import url_for
    return Markup(_ID.sub(lambda m: f'<a class="ref" href="{url_for("pages.item", ident=m[1])}">{m[1]}</a>',
                          str(escape(text or ""))))


def snip(text) -> Markup:
    """A search excerpt with the matched words (kb marks them [like this]) highlighted."""
    s = str(escape(" ".join((text or "").split())))
    return Markup(re.sub(r"\[([^\[\]]*)\]", r"<mark>\1</mark>", s))


def install(app) -> None:
    from ..render import size, when
    app.jinja_env.filters.update(link_ids=link_ids, snip=snip, when=when, size=size)
