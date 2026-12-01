"""Offline acceptance comparison. Fill the private CSV from real documents and Telegram panels.
No network, no API credits, no identifiers printed. Run locally; don't commit a filled CSV.
"""
import argparse
import csv, os, re, unicodedata
from math import isfinite
from pathlib import Path

FIELDS=('vin','marca','modelo','cor','km','cilindrada')
GROUPS=('PT recente','PT antigo','Importado','Histórico conhecido')

def normalize(value,field):
    value=(value or '').strip()
    if not value: return None
    if field=='vin':
        v=value.upper()
        return v if re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}',v) else '!INVÁLIDO'
    if field == 'cilindrada':
        if value.casefold() in ('por confirmar no dua', 'não apurada', 'n/d'):
            return None
        match = re.fullmatch(r'([1-9][0-9]{0,4})(?:\s*cm[³3])?(?:\s*·\s*Documento associado)?', value, re.I)
        return int(match.group(1)) if match and int(match.group(1)) <= 30000 else '!INVÁLIDO'
    if field=='km':
        v=re.sub(r'[ .\u00a0]','',value)
        return int(v) if re.fullmatch(r'\d{1,7}',v) else '!INVÁLIDO'
    return ' '.join(unicodedata.normalize('NFKD',value).encode('ascii','ignore').decode().casefold().split())

def evaluate(rows):
    stats={f:{'referencia':0,'encontrado':0,'correto':0,'divergente':0} for f in FIELDS}
    groups={g:0 for g in GROUPS}; completed=0; seen=set(); invalid=0
    for row in rows:
        key=(row.get('id') or '').strip(); group=(row.get('grupo') or '').strip()
        if not key or key in seen or group not in groups: invalid+=1; continue
        seen.add(key)
        if (row.get('testado') or '').strip().casefold() not in ('sim','s','1'): continue
        completed+=1; groups[group]+=1
        for f in FIELDS:
            expected=normalize(row.get(f+'_referencia'),f); found=normalize(row.get(f+'_bot'),f)
            if expected=='!INVÁLIDO': invalid+=1; continue
            if expected is None: continue
            s=stats[f]; s['referencia']+=1
            if found is None: continue
            s['encontrado']+=1
            s['correto' if expected==found else 'divergente']+=1
    return completed,groups,stats,invalid

METRICS = (
    'fotos_associadas', 'fotos_apresentadas', 'leituras_km', 'registos_historicos',
    'contradicoes', 'tempo_segundos', 'creditos',
)
SOURCE = re.compile(r'[a-z0-9_]{1,40}')


def load(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as file:
        return list(csv.DictReader(file, delimiter=';'))


def paired(before, after):
    def index(rows):
        result = {}
        for row in rows:
            if (row.get('testado') or '').strip().casefold() not in ('sim', 's', '1'):
                continue
            key = (row.get('id') or '').strip()
            if not key or key in result or (row.get('autorizado') or '').lower().strip() != 'sim':
                raise ValueError('Amostra sem autorização explícita, com ID vazio ou repetido.')
            result[key] = row
        return result

    baseline, current = index(before), index(after)
    if len(baseline) < 20 or baseline.keys() != current.keys():
        raise ValueError('São necessários os mesmos 20 ou mais casos autorizados nas duas versões.')
    if not {'PT recente', 'PT antigo', 'Importado', 'Histórico conhecido'} <= {r.get('grupo') for r in current.values()}:
        raise ValueError('A amostra não inclui todos os grupos de referência.')
    if not any((r.get('eletrico') or '').lower().strip() == 'sim' for r in current.values()):
        raise ValueError('A amostra precisa de pelo menos um elétrico.')

    for key, previous in baseline.items():
        row = current[key]
        if previous.get('grupo') != row.get('grupo') or any(
            normalize(previous.get(f'{field}_referencia'), field) != normalize(row.get(f'{field}_referencia'), field)
            for field in FIELDS
        ):
            raise ValueError('Grupos e referências têm de coincidir entre versões.')

    columns = sorted({column for row in [*before, *after] for column in row
                      if isinstance(column, str) and column.startswith('erros_')
                      and SOURCE.fullmatch(column.removeprefix('erros_'))})
    summary = []
    for rows in (baseline.values(), current.values()):
        _, _, stats, invalid = evaluate(rows)
        if invalid:
            raise ValueError('A amostra contém grupos ou referências inválidas.')
        metrics = {}
        for column in (*METRICS, *columns):
            values = []
            for row in rows:
                raw = (row.get(column) or '').strip().replace(',', '.')
                if not raw:
                    continue
                if not re.fullmatch(r'\d+(?:\.\d+)?' if column == 'tempo_segundos' else r'\d+', raw):
                    raise ValueError('Métrica operacional inválida.')
                value = float(raw) if column == 'tempo_segundos' else int(raw)
                if not isfinite(value):
                    raise ValueError('Métrica operacional fora do intervalo.')
                values.append(value)
            metrics[column] = (len(values), sum(values) / len(values) if column == 'tempo_segundos' and values else sum(values))
            if column == 'tempo_segundos':
                rank = (95 * len(values) + 99) // 100
                metrics['tempo_p95_segundos'] = (len(values), sorted(values)[rank - 1] if values else 0)
        summary.append((stats, metrics))
    return len(current), summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', help='CSV privado da versão atual ou destino com --modelo')
    parser.add_argument('--anterior', help='CSV privado com os mesmos casos na versão anterior')
    parser.add_argument('--modelo', action='store_true', help='Cria um CSV vazio para os casos autorizados')
    args = parser.parse_args()
    if args.modelo:
        if args.anterior:
            parser.error('--modelo não pode ser usado com --anterior')
        columns = ['id', 'grupo', 'testado', 'autorizado', 'eletrico']
        columns += [f'{field}_{suffix}' for field in FIELDS for suffix in ('referencia', 'bot')]
        columns += list(METRICS)
        path = Path(args.csv)
        if not path.name.endswith('_privado.csv'):
            parser.error('O nome do modelo deve terminar em _privado.csv')
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            parser.error('O ficheiro já existe.')
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as file:
            writer = csv.DictWriter(file, columns, delimiter=';')
            writer.writeheader()
            for number in range(20):
                writer.writerow({'id': f'caso-{number+1:02d}', 'grupo': GROUPS[number // 5]})
        return
    rows = load(args.csv)
    if args.anterior:
        try:
            count, summary = paired(load(args.anterior), rows)
        except ValueError as error:
            raise SystemExit(str(error)) from None
        print(f'Casos autorizados emparelhados: {count}')
        for version, (stats, metrics) in zip(('Anterior', 'Atual'), summary):
            print(version)
            for field, values in stats.items():
                reference, found, correct = (values[key] for key in ('referencia', 'encontrado', 'correto'))
                coverage = f'{found/reference:.1%}' if reference else 'indisponível'
                accuracy = f'{correct/found:.1%}' if found else 'indisponível'
                print(f'  {field}: cobertura {coverage} · precisão {accuracy}')
            for label, (n, value) in metrics.items():
                print(f'  {label}: {value:g} ({n}/{count} casos)' if n else f'  {label}: indisponível')
            print()
        return
    n,groups,stats,invalid=evaluate(rows)
    print(f'Veículos testados: {n}/20 · entradas inválidas: {invalid}')
    for g,num in groups.items(): print(f'{g}: {num}/5')
    for f,s in stats.items():
        precision=f"{100*s['correto']/s['encontrado']:.1f}%" if s['encontrado'] else 'não calculável'
        coverage=f"{100*s['encontrado']/s['referencia']:.1f}%" if s['referencia'] else 'não calculável'
        print(f"{f}: referência={s['referencia']} obtidos={s['encontrado']} corretos={s['correto']} divergentes={s['divergente']} · cobertura={coverage} · precisão={precision}")
    if n!=20 or any(k!=5 for k in groups.values()) or invalid: print('Amostra incompleta ou inválida; não permite conclusão de aceitação.')
    elif stats['vin']['referencia']!=20 or stats['vin']['correto']!=20: print('Critério VIN 20/20 não satisfeito.')
    else: print('Critério VIN desta amostra satisfeito. Não certifica histórico completo nem precisão fora da amostra.')

if __name__=='__main__': main()
