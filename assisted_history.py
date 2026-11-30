"""Official portals requiring a direct, user-led vehicle lookup."""
from eu_market import normalized
from portugal_history import IMT

PORTALS = {
    'PT': (
        ('IMT · Matrículas canceladas', 'https://www.imt-ip.pt/matriculas-canceladas/',
         'Consulta manual pela matrícula portuguesa. Confirma o âmbito do resultado no IMT.'),
        ('IMT · Certidão de inspeções', IMT, 'Pedido de certidão no portal oficial.'),
        ('IRN · Certidão do registo automóvel',
         'https://justica.gov.pt/Servicos/Pedir-e-consultar-certidao-permanente-automovel',
         'Pedido pago ou consulta com código válido. Abrange encargos em vigor e pedidos pendentes.'),
    ),
    'FR': (
        ('França · HistoVec', 'https://www.service-public.gouv.fr/particuliers/vosdroits/R52957',
         'O titular gera e partilha o relatório administrativo.'),),
    'ES': (
        ('Espanha · Relatórios DGT',
         'https://www.dgt.es/nuestros-servicios/tu-vehiculo/tus-vehiculos/informe-de-un-vehiculo/',
         'Relatório reduzido gratuito. A DGT gere a identificação e as taxas dos restantes relatórios.'),),
    'IT': (
        ('Itália · Histórico de inspeções',
         'https://ilportaledellautomobilista.it/web/portale-automobilista/verifica-revisioni-effettuate-ms',
         'Consulta manual com matrícula italiana.'),),
}
COUNTRIES = {'portugal': 'PT', 'franca': 'FR', 'espanha': 'ES', 'italia': 'IT'}


def checks(kind, document_rows):
    document = dict(document_rows)
    markets = {'PT'} if kind == 'PLATE' else set()
    for label in ('País de proveniência', 'País da primeira matrícula'):
        market = COUNTRIES.get(normalized(document.get(label)))
        if market:
            markets.add(market)
    return [entry for market, entries in PORTALS.items() if market in markets for entry in entries]
