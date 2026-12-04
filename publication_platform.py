"""Recognize external tender platforms from TenderNed metadata, without requests."""
from urllib.parse import urlsplit


def external_platform(item, detail):
    def value(key):
        return detail.get(key) if detail.get(key) is not None else item.get(key)

    def web_url(raw):
        if not isinstance(raw, str):
            return ""
        raw = raw.strip()
        try:
            parsed = urlsplit(raw)
            own_host = parsed.hostname and (parsed.hostname.lower() == "tenderned.nl" or parsed.hostname.lower().endswith(".tenderned.nl"))
            if parsed.scheme.lower() in {"http", "https"} and parsed.hostname and not own_host and not parsed.username and not parsed.password:
                return raw
        except ValueError:
            pass
        return ""

    sender = web_url(value("urlTsenderWebsite"))
    system = web_url(value("urlDigitaalSysteem"))
    name = value("urlTsenderNaam")
    name = name.strip() if isinstance(name, str) else ""
    if name.casefold() == "tenderned":
        name = ""
    imported = value("isGeimporteerd") is True
    hosts = [urlsplit(url).hostname.lower() for url in (sender, system) if url]
    mercell = name.casefold() == "mercell" or any(
        host == domain or host.endswith("." + domain)
        for host in hosts for domain in ("mercell.com", "mercell.nl"))
    if not (imported or name or sender or system):
        return None
    return {"platform": "Mercell" if mercell else name or "Onbekend extern platform",
            "is_imported": imported, "url": system or sender,
            "sender_url": sender, "digital_system_url": system}
