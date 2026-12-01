"""Private, read-only views over evidence already included in the independent dossier."""
from itertools import islice


COMPARABLES = {
    'Ficha técnica documental': ('Potência (kW)', 'Combustível documental'),
    'Cruzamento da quilometragem': ('Última leitura documental', 'Última data documental com divergência'),
    'Compra com intervenção orçamentada': ('Aquisição estimada', 'Subtotal com a intervenção orçamentada'),
    'Avaliação de compra': ('Cobertura', 'Preço pedido'),
    'Combustível e carregamento': ('L · custo anual', 'kWh · custo anual'),
    'Custos de propriedade · projeção': ('1 ano', '3 anos', '5 anos'),
    'Bateria · SoH documental': ('SoH medido',),
}
WORKSHOP = (
    'Verificações dirigidas · danos declarados',
    'Verificações antes da compra · mecânica',
    'Avaliação de compra · motociclo',
    'Manutenção preventiva',
)


def comparison_facts(blocks):
    return {f'{title} · {label}': value for block in blocks
            if (title := block['title']) in COMPARABLES
            for label, value in block['rows'] if label in COMPARABLES[title]}


def comparison_text(reports):
    fields = dict.fromkeys(field for _, facts in reports for field in facts)
    rows = ['Comparação de dossiês · fontes independentes']
    for field in fields:
        rows.append(f'{field}\n' + '\n'.join(
            f'{identifier} · {facts.get(field, "Por apurar")}' for identifier, facts in reports
        ))
    if not fields:
        rows.append('Sem indicadores comparáveis nas consultas guardadas.')
    return '\n\n'.join(rows)


def workshop_blocks(blocks):
    return [{'title': title, 'rows': list(islice(block['rows'], 4)), 'note': block['note']}
            for title in WORKSHOP for block in blocks if block['title'] == title and block['rows']]
