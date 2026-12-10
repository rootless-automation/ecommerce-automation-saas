"""Social links (CONTEXT.md): links to WhatsApp and YouTube, taken out of every post. The
list is fixed; a host is added here."""

from urllib.parse import urlsplit

# Each host, and any subdomain of it (chat.whatsapp.com, m.youtube.com, …).
_SOCIAL_HOSTS = frozenset({"wa.me", "whatsapp.com", "youtube.com", "youtu.be"})


def is_social_link(url: str) -> bool:
    """`url` must have a scheme (Telegram marks "youtu.be/…" as a URL too: add one first).
    A URL that can't be parsed is not one."""
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == social or host.endswith("." + social) for social in _SOCIAL_HOSTS)
