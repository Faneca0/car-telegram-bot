"""Per-dossier diagnostics. No identifiers, raw responses or persistently stored metrics."""

ERRORS = frozenset(('unavailable', 'invalid_response', 'auth', 'unauthorized', 'rate', 'timeout', 'communication_error', 'missing_credentials'))


def credited(response):
    """Only count a numerical value explicitly reported by the provider."""
    usage = (response or {}).get('usage')
    value = usage.get('credits') if isinstance(usage, dict) else None
    return value if type(value) is int and value == 1 else None


def dossier_rows(elapsed, analysis, history, photos, *, plate_cached=False, vin_cached=False):
    sources = (
        ('Pesquisa PT', photos, plate_cached),
        ('Pesquisa VIN', history.get('vin_web') or {}, vin_cached),
        ('Inspeções DVSA', history.get('mot') or {}, vin_cached),
        ('Leilões', history.get('auction') or {}, vin_cached),
        ('Campanhas RappelConso', history.get('recalls') or {}, vin_cached),
        ('Descodificação NHTSA', history.get('vpic') or {}, vin_cached),
    )
    rows = [
        ('Tempo de elaboração e envio do painel', f'{elapsed:.2f} s'.replace('.', ',')),
        ('Datas com leituras de odómetro', str(analysis.get('coverage', {}).get('usable_dates', 0))),
    ]
    if photos and 'photos' in photos:
        rows.append(('Fotografias com coincidência por OCR', str(len(photos['photos']))))
    for key, label in (
        ('search_count', 'Operações de pesquisa pública PT'),
        ('candidate_count', 'Imagens candidatas selecionadas'),
        ('downloaded', 'Imagens transferidas'),
        ('checked', 'Imagens verificadas'),
        ('no_match', 'Imagens sem matrícula coincidente ou formato aceite'),
        ('failures', 'Falhas de imagem'),
    ):
        count = photos.get(key)
        if type(count) is int and count >= 0:
            rows.append((label, str(count)))
    errors = photos.get('errors')
    if isinstance(errors, dict):
        for reason, label in (
            ('mime', 'tipo de conteúdo'), ('size', 'tamanho'), ('TimeoutError', 'tempo de resposta'),
            ('UnidentifiedImageError', 'imagem ilegível'), ('OCRTimeout', 'tempo limite de OCR'),
            ('TesseractNotFoundError', 'Tesseract ausente'),
        ):
            count = errors.get(reason)
            if type(count) is int and count > 0:
                rows.append(('Falhas de imagem · ' + label, str(count)))
    attempts = []
    for label, result, cached in sources:
        if cached and result:
            rows.append((label, 'Resultados reutilizados nesta sessão'))
        elif result and label in ('Pesquisa PT', 'Pesquisa VIN'):
            attempts.extend(result.get('attempts', []))
        if result.get('status') in ERRORS and not cached:
            rows.append((label, 'Falha nesta consulta'))
        elif not cached and any(item.get('status') in ERRORS for item in result.get('attempts', [])):
            rows.append((label, 'A pesquisa devolveu resultados parciais ou falhou numa etapa'))
    if not vin_cached:
        for item in (history.get('vin_web') or {}).get('attempts', []):
            market, count = item.get('market'), item.get('matched')
            if isinstance(market, str) and len(market) == 2 and type(count) is int:
                rows.append((f'Pesquisa VIN · {market}', f'{count} correspondências nesta operação'))
    market_status = {
        'insufficient_vehicle_data': 'Faltam marca, modelo, ano, combustível ou quilometragem independentes',
        'insufficient_comparables': 'Amostra de anúncios insuficiente',
        'unavailable': 'Catálogo indisponível ou inválido',
        'stale': 'Catálogo desatualizado',
    }.get((history.get('european_market') or {}).get('status'))
    if market_status:
        rows.append(('Comparáveis europeus', market_status))
    confirmed = [item['credits'] for item in attempts if item.get('credits') == 1]
    unreported = sum(item.get('credits') is None for item in attempts if item.get('status') != 'disabled')
    if confirmed:
        rows.append(('Créditos Tavily comunicados nesta consulta', str(len(confirmed))))
    if unreported:
        rows.append(('Operações Tavily sem confirmação de créditos', str(unreported)))
    return rows
