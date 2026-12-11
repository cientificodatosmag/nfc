"""
Agrega a modulos.json los modulos de la capa V2 que nunca estuvieron en la app.

    python tools/actualizar-maestro.py              # muestra lo que entra y pregunta
    python tools/actualizar-maestro.py --solo-ver   # nunca escribe
    python tools/actualizar-maestro.py --si         # escribe sin preguntar
    python tools/actualizar-maestro.py --si --commit

La fuente es SDEUSR.MAESTRO_MODULOS_RIEGO_V2, la capa oficial de modulos desde
el 2026-11-24. Hasta el 2026-09-17 el maestro salia de
SDEUSR.MAESTRO_MODULOS_RIEGO.

Solo agrega
-----------
Lo que ya esta en el maestro esta rotulado y entregado, y se queda exactamente
como esta: no sale, no cambia de ramales ni de finca, diga V2 lo que diga. V2
renumero y partio modulos (Oriente Centro, Oro Blanco I, Polonia...), y si el
maestro siguiera a V2 en los que ya existen, las etiquetas pegadas en el campo
dejarian de cuadrar con lo que la app espera. Eso no se arregla con un git
revert. (Decision de Werner, 2026-12-07.)

Un codigo de V2 entra solo si NUNCA estuvo:
  - no esta en el modulos.json actual,
  - no estuvo en ninguna version anterior de modulos.json (historial de git), y
  - no tiene ningun evento en el registro compartido.

Las dos ultimas condiciones salen de casos reales. CES-MNA-083 fue de Morenas
Fernandez y sus 12 etiquetas quedaron huerfanas en el registro; V2 le da ese
codigo a un modulo de Oro Blanco I. Si entrara, la app lo pintaria con 12
etiquetas hechas sin haber grabado una. CES-PVC-009 saldria terminado por lo
mismo. Por eso consultar el registro es obligatorio: sin el no se sabe que
codigos arrastran etiquetas viejas, y el script corta sin escribir.

Un codigo nuevo de V2 puede caer en terreno que ya tiene etiquetas con otro
codigo, porque V2 renumero. Se crea igual: el 2026-12-07 se decidio rotular por
codigo de V2 y no por terreno.

Cada modulo que entra lleva `"capa": "V2"`, para distinguirlo de los que ya
estaban sin tener que ir al historial.

Que entra en la app
-------------------
Mini y midi aspersion (MNA, MDA), carrete (CAR), aspersion (ASP), avance
frontal (AVF) y pivote central (PVC). Lo de otro tipo -V2 trae GRA, SRI, BGR,
GTO y APO- el script lo descarta y dice cuantos y de que tipo, para que se sepa
que existen y que quedaron fuera a proposito.

Cada modulo se lleva su regla escrita
-------------------------------------
MNA y MDA: ramales + 4 etiquetas, grabadas dos veces sobre dos juegos.
CAR:       un rotulo por ramal, grabado dos veces. Sin las 4 de repuesto.
ASP:       6 etiquetas fijas, una sola pasada. Los ramales no entran.
AVF y PVC: 2 etiquetas fijas, una sola pasada. Tampoco entran.

Esa regla viaja en el JSON (`pasadas`, `etiquetasExtra`, `etiquetasFijas`) en
vez de vivir solo dentro de la app, por lo mismo que los ramales: se corrige sin
reinstalar el APK en cada telefono. La app tambien sabe deducirla del tipo que
lleva el codigo, asi que un maestro viejo sin esos campos no manda a grabar de
mas.

Que exige "actualizado"
-----------------------
NO_RAMALES no nulo y mayor que cero, SALVO en los tipos de cantidad fija. Un
ASP, AVF o PVC sin ramales entra con `ramales: 0` y su cantidad fija.

Un MNA, MDA o CAR que V2 trae sin ramales entra con RAMALES_DE_ARRANQUE (16)
y `"ramalesDeArranque": true`, para poder comenzar a grabarlo (decision de
Werner, 2026-12-11: el 2026-12-07 quedaron fuera 11 MNA asi). Los 16 son un
supuesto, no un dato de la capa: si el modulo tiene otro numero hay que
corregirlo a mano en modulos.json, porque una vez en el maestro el script ya no
lo toca aunque V2 le ponga ramales despues.

Las tablas de tools/codigos_asignados.py no se aplican aqui: van por OBJECTID
de la tabla vieja, que es la que siguen leyendo los reportes de Excel.
"""
import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import _config
from normalizar_nombres import (
    agrupar_por_parecido, clave, normalizar_finca, normalizar_responsable,
    normalizar_simple, pares_dudosos,
)
from reglas_rotulado import NOMBRES, REGLAS, tipo_modulo

RAIZ = Path(__file__).resolve().parent.parent
DESTINO = RAIZ / 'modulos.json'
TABLA = 'SDEUSR.MAESTRO_MODULOS_RIEGO_V2'
CAPA = 'V2'

REGLA_ACTUALIZADO = "M.NO_RAMALES IS NOT NULL AND M.NO_RAMALES > 0"

# Los tipos que llevan una cantidad fija de etiquetas no necesitan ramales para
# entrar: sus rotulos no salen de ahi. La lista se deduce de las reglas, asi que
# el dia que otro tipo pase a cantidad fija entra solo, sin tocar esta consulta.
TIPOS_SIN_RAMALES = sorted(t for t, (_, _, fijas) in REGLAS.items() if fijas is not None)
REGLA_CANTIDAD_FIJA = (
    "REGEXP_LIKE(M.CODIGO_MODULO, '^[A-Z]{3}-(" + '|'.join(TIPOS_SIN_RAMALES) + ")-[0-9]+$')"
)
REGLA_ENTRADA = f"(({REGLA_ACTUALIZADO}) OR ({REGLA_CANTIDAD_FIJA}))"

# Ramales con que entra un modulo que se cuenta por ramal (MNA, MDA, CAR) cuando
# V2 no le da ninguno. Sin esto no entraba y no se podia grabar; con un numero
# supuesto entra y se graba, y el campo `ramalesDeArranque` dice cuales son para
# corregirlos cuando se sepa el real. (Werner, 2026-12-11.)
RAMALES_DE_ARRANQUE = 16

# Los unicos que la app sabe rotular, con su (pasadas, extras, fijas). El
# codigo lleva el tipo de riego en el segundo bloque: ORC-MNA-001 es mini
# aspersion, ORC-ASP-001 es aspersion. La regla vive en reglas_rotulado.py, que
# es de donde la leen tambien los reportes.
TIPOS_APP = REGLAS

# Lo que queda fuera se graba con otro procedimiento, no con el de la app. Los
# nombres salen del mismo catalogo que usan los reportes.
TIPOS_FUERA = {t: n for t, n in NOMBRES.items() if t not in TIPOS_APP}

# Se traen TODAS las filas y la regla de entrada viaja como columna, en vez de
# filtrar en el WHERE: asi se puede decir cuales de los codigos nuevos se
# quedaron fuera por no tener ramales, y la regla sigue escrita en un solo
# sitio (el SQL), no en dos lenguajes.
QUERY = f"""
SELECT
    M.OBJECTID,
    M.CODIGO_MODULO,
    M.REGION,
    M.RESPONSABLE,
    M.FINCA,
    M.C_FINCA,
    M.NO_RAMALES,
    M.TIPO_RIEGO,
    M.FUENTE_AGUA,
    M.NO_HIDRANTES,
    M.AREA_MODULO,
    CASE WHEN {REGLA_ENTRADA} THEN 1 ELSE 0 END AS ENTRA
FROM
    {TABLA} M
ORDER BY
    M.CODIGO_MODULO
"""


# ------------------------------------------------------------------ Oracle

def leer_oracle():
    with _config.abrir_oracle() as con:
        cur = con.cursor()
        cur.execute(QUERY)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, fila)) for fila in cur]


def texto(valor):
    """
    Valor de Oracle -> texto para el JSON.

    Los NUMBER llegan como float o Decimal, asi que un str() directo convierte
    el codigo de finca 577 en "577.0". Parece cosmetico y no lo es: ese codigo
    se compara contra el del maestro anterior, y con el sufijo los 59 modulos
    que ya existian aparecian los 59 como "cambiados".
    """
    if valor is None:
        return ''
    if isinstance(valor, (int, float, Decimal)) and not isinstance(valor, bool):
        entero = int(valor)
        return str(entero) if valor == entero else str(valor)
    return normalizar_simple(str(valor))


def codigo_de(fila):
    return texto(fila['CODIGO_MODULO']).upper()


def fila_representante(repetidas):
    """
    De varias filas con el mismo codigo de modulo, cual manda.

    Gana la mas completa, y a igualdad la menor en orden alfabetico de todos sus
    campos. Lo importante no es cual gane sino que gane SIEMPRE la misma: una
    consulta a Oracle no garantiza el orden de las filas empatadas, asi que
    quedarse con la primera que llega hace que dos corridas seguidas produzcan
    archivos distintos y un commit que no cambia nada real.
    """
    def peso(fila):
        llenos = sum(1 for v in fila.values() if texto(v))
        return (-llenos, tuple(texto(fila[c]) for c in sorted(fila)))

    return sorted(repetidas, key=peso)[0]


def responsable_de(fila):
    """
    El responsable como lo escribe el maestro: sin mayusculas sostenidas.

    V2 trae algunos en mayusculas ("RENE ANTONIO AGUILAR GONZALEZ") y el
    maestro no tiene ninguno asi. El desplegable de la app los lista tal cual,
    asi que la misma forma de escribir evita que parezcan otra clase de dato y
    que "JUAN PABLO PORRES ESQUINA" y "Juan Pablo Porres Esquina" salgan como
    dos personas.
    """
    nombre = normalizar_responsable(texto(fila['RESPONSABLE']))
    if nombre and nombre == nombre.upper() and any(c.isalpha() for c in nombre):
        nombre = ' '.join(p.capitalize() for p in nombre.split())
    return nombre


def construir(filas, cfg):
    """
    Filas de Oracle -> modulos listos para el JSON, mas los avisos.

    Recibe solo las filas que van a entrar (tipo de la app, cumplen la regla y
    su codigo nunca estuvo), asi que lo que normaliza y avisa es solo de ellas.
    """
    avisos = []
    por_codigo = defaultdict(list)
    for fila in filas:
        por_codigo[codigo_de(fila)].append(fila)

    # El parecido se aplica SOLO a responsables. En fincas seria destructivo:
    # "Providencia I" y "Providencia II" se parecen muchisimo y son dos fincas
    # distintas. Ahi mandan las reglas deterministas de romanos y abreviaturas.
    crudos = [responsable_de(f) for filas_mod in por_codigo.values() for f in filas_mod]
    mapa_resp, informe = agrupar_por_parecido(
        crudos, cfg['fusiones_responsable'], cfg['nunca_fusionar'])
    dudosos = pares_dudosos(crudos, cfg['nunca_fusionar'])

    # Una sola grafia por clave para tipo de riego y fuente de agua: son
    # catalogos cortos y las variantes son solo de mayusculas. Se elige la
    # primera alfabeticamente, no la primera que aparezca: el orden de las filas
    # de Oracle no esta garantizado y eso haria que dos corridas seguidas
    # produjeran archivos distintos.
    variantes = {'TIPO_RIEGO': defaultdict(set), 'FUENTE_AGUA': defaultdict(set)}
    for filas_mod in por_codigo.values():
        for f in filas_mod:
            for campo in variantes:
                v = texto(f[campo])
                if v:
                    variantes[campo][clave(v)].add(v)
    canon_riego = {k: sorted(v)[0] for k, v in variantes['TIPO_RIEGO'].items()}
    canon_agua = {k: sorted(v)[0] for k, v in variantes['FUENTE_AGUA'].items()}

    modulos = []
    for codigo in sorted(por_codigo):
        repetidas = por_codigo[codigo]
        primera = fila_representante(repetidas)

        if len(repetidas) > 1 and not primera.get('ARRANQUE'):
            ramales_distintos = {int(r['NO_RAMALES'] or 0) for r in repetidas}
            difieren = sorted(c for c in primera
                              if len({texto(r[c]) for r in repetidas}) > 1)
            avisos.append({
                'codigo': codigo,
                'registros': len(repetidas),
                'columnasDistintas': difieren,
                'mismoNumeroDeRamales': len(ramales_distintos) == 1,
            })
            if len(ramales_distintos) > 1:
                print(f'  AVISO: {codigo} repetido CON ramales distintos '
                      f'{sorted(ramales_distintos)}; se usa {int(primera["NO_RAMALES"] or 0)}')

        responsable = responsable_de(primera)
        pasadas, extra, fijas = TIPOS_APP[tipo_modulo(codigo)]
        modulo = {
            'codigo': codigo,
            'region': texto(primera['REGION']),
            'responsable': mapa_resp.get(responsable, responsable),
            'finca': normalizar_finca(texto(primera['FINCA'])),
            'codigoFinca': texto(primera['C_FINCA']),
            'ramales': int(primera['NO_RAMALES'] or 0),
            'pasadas': pasadas,
            'etiquetasExtra': extra,
            'etiquetasFijas': fijas,
            'tipoRiego': canon_riego.get(clave(texto(primera['TIPO_RIEGO'])), ''),
            'fuenteAgua': canon_agua.get(clave(texto(primera['FUENTE_AGUA'])), ''),
            'duplicado': len(repetidas) > 1,
            'capa': CAPA,
        }
        if primera.get('ARRANQUE'):
            modulo['ramalesDeArranque'] = True
        modulos.append(modulo)

    return modulos, avisos, informe, dudosos


def igualar_grafias(nuevos, viejos):
    """
    Escribe region, finca y responsable de los nuevos como ya los escribe el
    maestro, cuando son la misma cosa salvo acentos, mayusculas o espacios.

    Los filtros de la app comparan texto: una finca escrita de dos formas se ve
    como dos fincas, y el operador que filtra por la suya no encuentra los
    modulos nuevos. Manda la grafia del maestro porque sus modulos no se tocan.
    """
    cambios = 0
    for campo in ('region', 'finca', 'responsable'):
        por_clave = defaultdict(Counter)
        for m in viejos:
            if m.get(campo):
                por_clave[clave(m[campo])][m[campo]] += 1
        # La mas usada; a igualdad, la primera alfabetica, para que dos
        # corridas den lo mismo.
        canon = {k: sorted(c.items(), key=lambda x: (-x[1], x[0]))[0][0]
                 for k, c in por_clave.items()}
        for m in nuevos:
            v = m.get(campo)
            if v and canon.get(clave(v), v) != v:
                m[campo] = canon[clave(v)]
                cambios += 1
    return cambios


# ------------------------------------------------- historial y registro

def codigos_en_historial():
    """
    {codigo: commit mas reciente en que estuvo} de todas las versiones de
    modulos.json que tiene git.

    Un codigo que estuvo y salio no es nuevo: algo se rotulo o se planeo con
    el, y si vuelve con otro modulo detras es otra cosa con el mismo nombre.
    """
    revs = subprocess.run(['git', 'log', '--format=%H', '--', 'modulos.json'],
                          cwd=RAIZ, capture_output=True, text=True, check=True).stdout.split()
    vistos = {}
    for rev in revs:   # de la mas nueva a la mas vieja
        salida = subprocess.run(['git', 'show', f'{rev}:modulos.json'], cwd=RAIZ,
                                capture_output=True, text=True, encoding='utf-8')
        if salida.returncode:
            continue
        try:
            datos = json.loads(salida.stdout)
        except ValueError:
            continue
        for m in datos.get('modulos', []):
            vistos.setdefault(str(m.get('codigo', '')).upper(), rev[:7])
    return vistos


def leer_eventos():
    """
    Todos los eventos del registro compartido, o (None, motivo).

    Aqui el registro no es opcional: es la unica forma de saber que codigos
    tienen etiquetas grabadas de antes, aunque nunca hayan estado en el maestro
    que guarda git.
    """
    llave = _config.llave_backend('NFC_APP_KEY', 'app')
    if not llave:
        return None, 'sin NFC_APP_KEY en el entorno ni en el llavero'

    base = ''
    cfg = RAIZ / 'config.js'
    if cfg.exists():
        for linea in cfg.read_text(encoding='utf-8').splitlines():
            if 'apiBase' in linea:
                base = linea.split("'")[1] if "'" in linea else ''
                break
    if not base:
        return None, 'no se encontro apiBase en config.js'

    eventos = []
    desde = 0
    try:
        while True:
            pet = urllib.request.Request(
                f'{base.rstrip("/")}/api/eventos?desde={desde}&limite=1000',
                headers={'x-app-key': llave})
            with urllib.request.urlopen(pet, timeout=20) as r:
                datos = json.loads(r.read().decode('utf-8'))
            eventos.extend(datos.get('eventos', []))
            if not datos.get('hayMas'):
                break
            siguiente = datos.get('siguienteCursor', desde)
            if siguiente == desde:
                return None, 'el registro devolvio el mismo cursor dos veces'
            desde = siguiente
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        return None, f'no se pudo consultar el registro: {e}'

    return eventos, None


def etiquetas_vigentes(eventos):
    """
    {modulo: etiquetas grabadas} con las mismas barreras de reinicio que el
    servidor: un modulo cuyo avance se reinicio no cuenta como rotulado.
    """
    barreras = defaultdict(dict)
    for e in eventos:
        if e.get('tipo') == 'reset':
            clv = e.get('pasada')
            previa = barreras[e['modulo']].get(clv)
            if not previa or e['fecha'] > previa:
                barreras[e['modulo']][clv] = e['fecha']

    cuenta = defaultdict(int)
    for e in eventos:
        if e.get('tipo') == 'reset':
            continue
        corte = barreras.get(e['modulo'], {}).get(e.get('pasada'))
        if corte and e['fecha'] <= corte:
            continue
        cuenta[e['modulo']] += 1
    return {m: n for m, n in cuenta.items() if n > 0}


# ---------------------------------------------------------------------- informe

def juego(m):
    """Lo que se graba en el modulo, escrito para una persona."""
    pasadas, extra, fijas = m['pasadas'], m['etiquetasExtra'], m['etiquetasFijas']
    if fijas is not None:
        return f'{fijas} fijas x{pasadas}'
    if extra:
        return f'{m["ramales"]}+{extra} x{pasadas}'
    return f'{m["ramales"]} x{pasadas}'


def fisicas(m):
    por_pasada = m['etiquetasFijas'] if m['etiquetasFijas'] is not None \
        else m['ramales'] + m['etiquetasExtra']
    return por_pasada * m['pasadas']


def lista_corta(codigos, n=8):
    codigos = sorted(codigos)
    return ', '.join(codigos[:n]) + (' ...' if len(codigos) > n else '')


def informar(viejos, nuevos, clases, informe, dudosos, igualados):
    print()
    print('=' * 70)
    print(f'  {len(viejos)} modulos -> {len(viejos) + len(nuevos)}   '
          f'(+{len(nuevos)} de {CAPA}, {sum(fisicas(m) for m in nuevos)} etiquetas fisicas)')
    print('=' * 70)

    print(f'\n  {len(clases["ya_estan"])} codigos de {CAPA} ya estan en el maestro: '
          f'se dejan como estan, diga {CAPA} lo que diga.')
    if clases['solo_maestro']:
        print(f'  {len(clases["solo_maestro"])} modulos del maestro no estan en {CAPA}: '
              f'se quedan. ({lista_corta(clases["solo_maestro"])})')

    if clases['estuvieron']:
        print(f'\n  {len(clases["estuvieron"])} codigo(s) de {CAPA} que YA ESTUVIERON y no se crean:')
        for codigo, motivo in sorted(clases['estuvieron'].items()):
            print(f'    {codigo}: {motivo}')

    if clases['sin_ramales']:
        print(f'\n  {len(clases["sin_ramales"])} codigo(s) nuevos sin ramales en {CAPA}: '
              f'entran con {RAMALES_DE_ARRANQUE} de arranque (ramalesDeArranque).')
        print(f'    {", ".join(sorted(clases["sin_ramales"]))}')

    if clases['otros_tipos']:
        cuantos = sum(len(v) for v in clases['otros_tipos'].values())
        print(f'\n  {cuantos} codigo(s) nuevos de otro tipo de riego, fuera de la app:')
        for tipo in sorted(clases['otros_tipos']):
            codigos = clases['otros_tipos'][tipo]
            print(f'    {tipo} ({TIPOS_FUERA.get(tipo, "?")}): {len(codigos)} '
                  f'-> {lista_corta(codigos, 6)}')

    if clases['sin_codigo']:
        print(f'\n  AVISO: {clases["sin_codigo"]} fila(s) de {CAPA} sin codigo de modulo')

    if informe:
        print(f'\nNOMBRES UNIFICADOS ({len(informe)})')
        for g in informe:
            otras = [v for v in g['variantes'] if v != g['elegido']]
            print(f'  {g["elegido"]}')
            for v in otras:
                print(f'      <- {v}   ({g["motivo"]})')

    if dudosos:
        print(f'\nPARECIDOS QUE NO SE FUSIONARON ({len(dudosos)}): decide tu')
        print('  Si son la misma persona, anadela a fusiones_responsable.')
        print('  Si son dos personas, anade el par a nunca_fusionar.')
        for a, b, r in dudosos:
            print(f'  {r}  {a}   /   {b}')

    if igualados:
        print(f'\n  {igualados} nombre(s) de region, finca o responsable escritos como '
              f'ya los escribe el maestro.')

    if nuevos:
        print(f'\nENTRAN ({len(nuevos)})')
        for m in nuevos:
            arranque = ' de arranque' if m.get('ramalesDeArranque') else ''
            print(f'  + {m["codigo"]}  {m["finca"]}  ramales {m["ramales"]}{arranque}  '
                  f'({juego(m)} etiquetas)  ({m["responsable"]})')
    else:
        print(f'\nSin codigos nuevos en {CAPA}. El maestro ya esta al dia.')


# ---------------------------------------------------------------------- main

def clasificar(filas, actuales, historial, eventos_por_modulo):
    """
    Reparte los codigos de V2 y devuelve (filas que entran, clases).

    Una fila entra si su tipo lo rotula la app, cumple la regla de entrada y su
    codigo nunca estuvo: ni en el maestro, ni en su historial, ni en el
    registro.
    """
    clases = {
        'ya_estan': set(), 'estuvieron': {}, 'sin_ramales': set(),
        'otros_tipos': defaultdict(set), 'sin_codigo': 0,
    }
    entran = []
    por_codigo = defaultdict(list)
    for fila in filas:
        codigo = codigo_de(fila)
        if not codigo:
            clases['sin_codigo'] += 1
            continue
        por_codigo[codigo].append(fila)

    for codigo, filas_cod in sorted(por_codigo.items()):
        if codigo in actuales:
            clases['ya_estan'].add(codigo)
            continue
        tipo = tipo_modulo(codigo)
        if tipo not in TIPOS_APP:
            clases['otros_tipos'][tipo or '(codigo raro)'].add(codigo)
            continue
        if codigo in historial or codigo in eventos_por_modulo:
            motivos = []
            if codigo in historial:
                motivos.append(f'estuvo en modulos.json (ultima vez en {historial[codigo]})')
            if codigo in eventos_por_modulo:
                motivos.append(f'{eventos_por_modulo[codigo]} evento(s) en el registro')
            clases['estuvieron'][codigo] = '; '.join(motivos)
            continue
        validas = [f for f in filas_cod if int(f['ENTRA'] or 0) == 1]
        if not validas:
            # Solo llegan aqui los que se cuentan por ramal: los de cantidad
            # fija cumplen siempre la regla de entrada.
            clases['sin_ramales'].add(codigo)
            validas = [dict(f, NO_RAMALES=RAMALES_DE_ARRANQUE, ARRANQUE=1)
                       for f in filas_cod]
        entran.extend(validas)

    clases['solo_maestro'] = sorted(set(actuales) - set(por_codigo))
    return entran, clases


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--solo-ver', action='store_true', help='muestra lo que entra y no escribe nada')
    ap.add_argument('--si', action='store_true', help='no preguntar antes de escribir')
    ap.add_argument('--commit', action='store_true', help='ademas hacer commit y push')
    args = ap.parse_args()

    cfg = _config.normalizaciones()

    viejo = json.loads(DESTINO.read_text(encoding='utf-8')) if DESTINO.exists() else {'modulos': []}
    viejos = viejo.get('modulos', [])
    actuales = {m['codigo'] for m in viejos}

    print(f'Consultando {TABLA}...')
    filas = leer_oracle()
    print(f'  {len(filas)} filas')

    print('Leyendo el historial de modulos.json...')
    historial = codigos_en_historial()
    print(f'  {len(historial)} codigos han estado alguna vez en el maestro')

    print('Consultando el registro compartido...')
    eventos, motivo = leer_eventos()
    if eventos is None:
        print(f'\nNo se pudo consultar el registro compartido ({motivo}).', file=sys.stderr)
        if 'NFC_APP_KEY' in motivo:
            print(_config.como_guardar_llave('NFC_APP_KEY', 'app'), file=sys.stderr)
        print('Sin el no se sabe que codigos tienen etiquetas grabadas de antes, '
              'y un codigo asi entraria con avance que nadie grabo. No se escribe nada.',
              file=sys.stderr)
        return 2
    eventos_por_modulo = Counter(str(e.get('modulo', '')).upper() for e in eventos)
    print(f'  {len(eventos)} eventos, {len(etiquetas_vigentes(eventos))} modulos con etiquetas')

    entran, clases = clasificar(filas, actuales, historial, eventos_por_modulo)
    nuevos, avisos, informe, dudosos = construir(entran, cfg)
    igualados = igualar_grafias(nuevos, viejos)

    informar(viejos, nuevos, clases, informe, dudosos, igualados)

    if args.solo_ver or not nuevos:
        return 0

    if not args.si:
        respuesta = input(f'\n¿Agregar estos {len(nuevos)} modulos a modulos.json? [s/N] ').strip().lower()
        if respuesta not in ('s', 'si', 'sí'):
            print('No se escribio nada.')
            return 1

    # Los de antes van tal cual, objeto por objeto: el orden por codigo es lo
    # unico que se toca, y no cambia ni un campo.
    modulos = sorted(viejos + nuevos, key=lambda m: m['codigo'])
    salida = {
        'generado': date.today().isoformat(),
        'fuente': (f'Oracle {TABLA} ({datetime.now(timezone.utc):%Y-%m-%dT%H:%MZ}); '
                   f'solo se agregan codigos que nunca estuvieron'),
        'regla': REGLA_ENTRADA,
        'avisos': avisos + [{
            'tipo': 'agregadosDeLaCapa',
            'capa': CAPA,
            'agregados': len(nuevos),
            'yaEstuvieron': sorted(clases['estuvieron']),
            'conRamalesDeArranque': {'ramales': RAMALES_DE_ARRANQUE,
                                     'codigos': sorted(clases['sin_ramales'])},
            'otroTipoDeRiego': {t: len(c) for t, c in sorted(clases['otros_tipos'].items())},
        }],
        'modulos': modulos,
    }
    DESTINO.write_text(json.dumps(salida, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'\nEscrito {DESTINO} con {len(modulos)} modulos ({len(nuevos)} nuevos).')

    if not args.commit:
        print('Revisa con "git diff modulos.json" y sube cuando quieras.')
        return 0

    # El push es lo que publica: redespliega Vercel (los telefonos toman el
    # maestro al abrir o al sincronizar a mano) y recompila el APK.
    mensaje = (f'Maestro desde {CAPA}: {len(nuevos)} modulos nuevos, {len(modulos)} en total\n\n'
               f'Fuente: {TABLA}. Los modulos que ya estaban no se tocan.\n'
               f'Regla: {REGLA_ENTRADA}\n')
    subprocess.run(['git', 'add', 'modulos.json'], cwd=RAIZ, check=True)
    subprocess.run(['git', 'commit', '-m', mensaje], cwd=RAIZ, check=True)
    subprocess.run(['git', 'push'], cwd=RAIZ, check=True)
    print('Subido. Vercel y el APK se reconstruyen solos.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
