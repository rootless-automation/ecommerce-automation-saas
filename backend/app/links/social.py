"""Social links (CONTEXT.md): links to WhatsApp, YouTube, Facebook, Messenger, Instagram,
TikTok and Telegram, and email addresses, taken out of every post (with @mentions, which
the pipeline knows by where they sit). The list is fixed; a host is added here."""

from urllib.parse import urlsplit

from app.links.telegram import is_telegram_link

# Each host, and any subdomain of it (chat.whatsapp.com, m.youtube.com, vm.tiktok.com, …).
_SOCIAL_HOSTS = frozenset(
    {
        # WhatsApp
        "wa.me",
        "whatsapp.com",
        # YouTube
        "youtube.com",
        "youtu.be",
        # Facebook
        "facebook.com",
        "fb.com",
        "fb.watch",
        "fb.me",
        # Messenger
        "m.me",
        "messenger.com",
        # Instagram
        "instagram.com",
        "instagr.am",
        "ig.me",
        # TikTok
        "tiktok.com",
    }
)

# Facebook's wrapper for links leading off Facebook: where it leads decides, so it is
# followed like a shortener.
_NOT_SOCIAL_HOSTS = frozenset({"l.facebook.com", "lm.facebook.com"})


def is_email_link(url: str) -> bool:
    """A `mailto:` link."""
    return url.lower().startswith("mailto:")


def is_social_link(url: str) -> bool:
    """`url` must have a scheme (Telegram marks "youtu.be/…" as a URL too: add one first).
    A URL that can't be parsed is not one."""
    if is_email_link(url) or is_telegram_link(url):
        return True
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if host in _NOT_SOCIAL_HOSTS:
        return False
    return any(host == social or host.endswith("." + social) for social in _SOCIAL_HOSTS)
