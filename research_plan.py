"""Bounded search plans for independently established VINs."""
import json
import os

from analyzer import AnalyzerError
from local_ai import ask_local

MARKETS = {
    'PT': ('Portugal', 'matrícula leilão anúncio'),
    'FR': ('France', 'véhicule enchères annonce'),
    'DE': ('Germany', 'Fahrzeug Auktion Anzeige'),
    'BE': ('Belgium', 'véhicule enchères tweedehands'),
    'ES': ('Spain', 'vehículo subasta anuncio'),
    'IT': ('Italy', 'veicolo asta annuncio'),
    'NL': ('Netherlands', 'voertuig veiling advertentie'),
    'GB': ('United Kingdom', 'vehicle auction listing'),
}
PRIORITY = ('PT', 'FR', 'DE', 'BE', 'ES')


def plan(hints=()):
    """Only validated markets can reach the search request."""
    hints = list(dict.fromkeys(code for code in hints if code in MARKETS))
    options = list(dict.fromkeys(hints + list(PRIORITY)))
    if os.getenv('CARBOT_RESEARCH_OLLAMA') == '1':
        try:
            result = json.loads(ask_local(
                'Ordena todos os códigos de países por prioridade de pesquisa automóvel. '
                'Devolve apenas um array JSON com os códigos fornecidos. Dá prioridade aos indícios.',
                {'paises': options, 'indicios': hints},
            ))
            if (isinstance(result, list) and len(result) == len(options)
                    and all(isinstance(code, str) for code in result)
                    and set(result) == set(options)):
                options = hints + [code for code in result if code not in hints]
        except (AnalyzerError, ValueError):
            pass
    return options
