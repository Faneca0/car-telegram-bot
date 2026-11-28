"""Offline acceptance comparison. Fill the private CSV from real documents and Telegram panels.
No network, no API credits, no identifiers printed. Run locally; don't commit a filled CSV.
"""
import csv, re, sys, unicodedata
from pathlib import Path

FIELDS=('vin','marca','modelo','cor','km')
GROUPS=('PT recente','PT antigo','Importado','Histórico conhecido')

def normalize(value,field):
    value=(value or '').strip()
    if not value: return None
    if field=='vin':
        v=value.upper()
        return v if re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}',v) else '!INVÁLIDO'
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

def main():
    if len(sys.argv)!=2: raise SystemExit('Uso: python validar_20.py VALIDACAO_20_privado.csv')
    with Path(sys.argv[1]).open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f,delimiter=';'))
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
