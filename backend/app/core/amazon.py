import re
from urllib.parse import urlsplit


DEFAULT_URL = "https://www.amazon.in"
AMAZON_DOMAINS = ("amazon.in", "amazon.com")


def is_amazon_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        hostname = url.hostname or ""
        return (
            url.scheme in {"http", "https"}
            and url.username is None
            and url.port in {None, 80, 443}
            and re.fullmatch(r"[a-z0-9.-]+", hostname) is not None
            and any(hostname == domain or hostname.endswith(f".{domain}") for domain in AMAZON_DOMAINS)
        )
    except ValueError:
        return False


def resolve_target(prompt: str, base_url: str | None) -> str:
    links = re.findall(r"""\b(?:https?://|www\.)[^\s,;<>"']+""", prompt, re.I)
    urls = [url if "://" in url else f"https://{url}" for url in links]
    if any(not is_amazon_url(url) for url in urls) or (base_url and not is_amazon_url(base_url)):
        raise ValueError("Use an Amazon URL for this test.")

    navigation = re.match(r"^(?:(?:go|navigate) to|visit|open|search on)\s+(.+)", prompt, re.I)
    if navigation and not urls:
        destination = navigation[1]
        store = re.match(r"(?:the\s+)?amazon(\.com|\.in)?\b(?!\.)", destination, re.I)
        page_action = re.match(
            r"open\s+(?:(?:the|a|an)\s+)?"
            r"(?:(?:first|second|third|\d+(?:st|nd|rd|th))\s+)?"
            r"(?:products?|cart|results?|catalog|storefront|checkout)\b",
            prompt,
            re.I,
        )
        if not (store or page_action):
            raise ValueError("Only Amazon workflows are supported.")
        if not base_url and store and (store[1] or "").lower() == ".com":
            return "https://www.amazon.com"

    return base_url or (urls[0] if urls else DEFAULT_URL)
