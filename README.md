# NFC Tag Master — rotulado de módulos de riego

App Android para **rotular masivamente etiquetas NTAG21x** de los módulos de
riego de Ingenio Magdalena: graba el código del módulo en cada etiqueta y la
protege con contraseña, en ráfaga y sin tocar la pantalla entre una y otra.

No es una PWA con Web NFC. Es un **APK con plugin nativo**, y esa distinción es
todo el proyecto: Web NFC solo escribe NDEF y no puede fijar la contraseña de la
etiqueta. Escribir en los registros CFG0/CFG1 de una NTAG exige comandos crudos
sobre `NfcA`, que solo existen en Android nativo.

## Qué hace

| Pestaña | Para qué |
|---|---|
| Modo ráfaga | Borra etiquetas una tras otra, sin pulsar nada entre ellas |
| Protección | Pone contraseña (PWD/PACK) y protege desde AUTH0 |
| Inspección | Lee tipo, UID, memoria y estado de protección |
| **Rotulado por módulo** | El trabajo real: graba `CODIGO-001`…`CODIGO-NNN` en orden |
| Historial | Registro local de todo lo hecho |

### Rotulado

Cuántas etiquetas lleva un módulo depende de su tipo de riego, y el tipo va
dentro del propio código (`OOC-MNA-001`, `OOC-ASP-001`):

| Tipo | Etiquetas por juego | Juegos |
|---|---|---|
| Mini y midi aspersión (MNA, MDA) | ramales + 4 | 2 |
| Carrete (CAR) | **ramales**, sin las 4 de repuesto | 2 |
| Aspersión (ASP) | **6 fijas** | 1 |
| Avance frontal (AVF) y pivote central (PVC) | **2 fijas** | 1 |

El carrete se recorre ramal por ramal como la mini aspersión y también se graba
dos veces, pero sus juegos son **pares exactos**: un rótulo por ramal y ninguno
de repuesto. Es el único tipo que se separa de MNA solo en el extra, y por eso
tiene que estar escrito en la tabla de reglas en vez de caer en el valor por
defecto, que le sumaría cuatro.

En los tipos de cantidad fija los ramales **no entran en la cuenta**: un ASP
lleva sus seis etiquetas tenga dos ramales u ocho, y un pivote sus dos. Por eso
la regla no es solo un extra que se suma, sino un tercer valor
(`etiquetasFijas`) que cuando está puesto sustituye la cuenta por ramales en vez
de ampliarla. Eso es también lo que permite que entren **todos** los módulos de
avance frontal y pivote que existen en Oracle, incluidos los que nadie terminó
de llenar: sin ramales no se quedan sin rotular.

Un módulo cuenta como cumplido cuando terminaron **todos sus juegos**: los dos
en mini y midi aspersión, el único en los demás. La pantalla lo dice antes de
empezar —«3 ramales + 4, dos juegos» o «2 etiquetas fijas, un solo juego»—
porque de ahí sale cuántas etiquetas hay que tener en la mano.

Al acabar la pasada 1 de un módulo de dos juegos la app **se detiene y no
continúa sola**. El operador tiene en la mano la etiqueta recién grabada,
todavía pegada al teléfono, y la pasada 2 empieza por el 001: seguir de largo la
regrabaría.

La regla viaja en el maestro (`pasadas`, `etiquetasExtra`, `etiquetasFijas`),
así que se corrige sin reinstalar el APK; si el maestro no la trae —el que va
dentro del APK es anterior a la aspersión— la app la deduce del tipo del código.
Nunca al revés: un ASP con la regla de MNA mandaría a grabar el doble de
etiquetas, y un pivote, seis veces las suyas.

El avance se comparte entre teléfonos (ver abajo) y se puede exportar a CSV.

## Cómo está armado

```
index.html app.js styles.css   la app
nfc-bridge.js                  puente al plugin nativo
config.js sync.js              configuración y sincronización
sw.js                          service worker (solo en la versión navegador)
modulos.json                   maestro de módulos que viaja en el APK
plugin-nfc/                    plugin Capacitor con el código Java del NFC
api/                           backend en Vercel (registro compartido)
tools/                         Oracle -> modulos.json, y reportes
tests/                         pruebas que corren en la CI
```

El APK lo compila **GitHub Actions** en cada push: descárgalo del artefacto
`NFC-Tag-Master-Release.apk` de la última ejecución.

### Registro compartido

Varios teléfonos rotulan a la vez, así que el avance vive en un **log
append-only** en Postgres (Neon) detrás de funciones en Vercel. Nunca se
actualiza ni se borra una fila: lo que ve la app es una *proyección* del log.

Esa decisión es la que hace que dos teléfonos que trabajaron sin señal converjan
al mismo resultado sin importar en qué orden sincronicen, y que cualquier
destrozo sea reversible mirando `recibido_en`.

Sin señal la app funciona igual y encola lo grabado. Ver
[api/README.md](api/README.md) y [sync.js](sync.js).

### El maestro de módulos

`cargarModulos()` intenta tres fuentes en orden: **servidor**, **copia
guardada**, **copia dentro del APK**. Por eso se puede corregir el número de
ramales de un módulo sin reinstalar la app en cada teléfono, y aun así se puede
rotular sin señal. La pantalla dice siempre de cuál de las tres salió.

El maestro sale de la capa oficial de módulos, `SDEUSR.MAESTRO_MODULOS_RIEGO_V2`
(desde el 2026-12-07; antes, `SDEUSR.MAESTRO_MODULOS_RIEGO`):

```bash
python tools/actualizar-maestro.py --solo-ver   # enseña lo que entra y no toca nada
python tools/actualizar-maestro.py              # enseña lo que entra y pregunta
```

**Solo agrega.** Lo que ya está en el maestro está rotulado y entregado, y se
queda tal cual aunque V2 diga otra cosa (V2 renumeró y partió módulos). Un código
de V2 entra solo si nunca estuvo: ni en el maestro actual, ni en ninguna versión
anterior de `modulos.json`, ni con eventos en el registro compartido. Esto último
evita que un código reutilizado aparezca con avance que nadie grabó, y por eso el
script no escribe nada si no puede consultar el registro. Los módulos que entran
llevan `"capa": "V2"`.

Un MNA, MDA o CAR que V2 trae sin ramales entra con **16 ramales de arranque** y
`"ramalesDeArranque": true`, para poder comenzar a grabarlo. Es un supuesto, no
un dato de la capa: si el módulo tiene otro número se corrige a mano en
`modulos.json`, porque el script ya no lo toca una vez que está en el maestro.

No hay tarea programada porque GitHub Actions no alcanza la IP interna de
Oracle: esto se corre desde dentro de la red. El `git push` sí dispara Vercel y
la recompilación del APK, que es lo único que necesita estar en la nube.

Cuántas etiquetas lleva cada tipo de riego lo dice
[tools/reglas_rotulado.py](tools/reglas_rotulado.py), y de ahí lo leen tanto el
generador del maestro como los reportes de Excel. Es la misma regla que aplica
`app.js`: en dos sitios porque son dos lenguajes, no dos criterios.

## Seguridad de las etiquetas

- Contraseñas de exactamente 4 caracteres se escriben tal cual. Cualquier otra
  longitud usa los primeros 4 bytes de `SHA-256("NFC_SALT_2026::" + clave)`.
- **`CFGLCK` y `AUTHLIM` se dejan siempre en 0.** Son irreversibles: `CFGLCK`
  congela la configuración para siempre y `AUTHLIM` puede dejar la etiqueta
  inservible tras unos intentos fallidos.

## Pruebas

```bash
npm test                          # las tres suites de JS, como en la CI
python tools/prueba_normalizar.py # unificación de nombres (no corre en la CI)
```

- `tests/rotulado.test.mjs` — la regla de cada tipo de riego, doble pasada,
  migración del avance, identificadores
- `tests/backend.test.mjs` — validación y proyección del log
- `tests/sync.test.mjs` — que **cliente y servidor fusionen igual**; si se
  separan, un teléfono muestra una cosa y la base otra
- `tests/maestro.test.mjs` — los tres niveles de carga del maestro

Las pruebas de JS no reimplementan nada: extraen las funciones reales de
`app.js`, así que renombrar una también las rompe.

## Este repositorio es público

No se versionan: archivos `.xlsx` (llevan nombres y códigos de personal),
`tools/*.local.json` (conexión a Oracle y correcciones de nombres), ni ninguna
llave. `config.js` se sube con la llave **vacía** y la CI la rellena desde el
secreto `NFC_APP_KEY`.

Sobre esa llave, sin adornos: acaba dentro del APK y un `unzip` la revela. Es un
filtro contra curiosos, no un secreto. Lo que protege el histórico es que la
base solo crezca y que borrar exija `NFC_ADMIN_KEY`, que nunca sale de Vercel.
