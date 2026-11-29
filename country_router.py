"""Sources for European public vehicle listings."""
DOMAINS_BY_COUNTRY = {
    "PT": ("standvirtual.com", "olx.pt", "custojusto.pt", "piscapisca.pt"),
    "FR": ("leboncoin.fr", "lacentrale.fr", "autoscout24.fr"),
    "DE": ("mobile.de", "autoscout24.de"),
    "BE": ("gocar.be", "2dehands.be", "2ememain.be", "autoscout24.be"),
    "ES": ("coches.net", "milanuncios.com", "autoscout24.es"),
    "NL": ("autoscout24.nl",),
    "IT": ("autoscout24.it",),
}


def european_domains():
    return {domain: "Anúncio" for domains in DOMAINS_BY_COUNTRY.values() for domain in domains}
