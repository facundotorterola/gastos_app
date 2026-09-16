# Gastos App

Aplicacion Python para importar movimientos bancarios y de tarjeta, normalizarlos a JSON y visualizarlos en una web simple con Streamlit.

## Funcionalidades

- Parsing de cuenta bancaria UYU en `.xls`
- Parser preparado para cuenta bancaria USD
- Parsing de tarjeta en `.pdf` con OCR fallback
- Clasificacion automatica con reglas iniciales y reglas aprendidas
- Export a JSON de datos crudos, normalizados y analisis
- Web simple para resumen, filtros y correccion manual de categorias

## Estructura

- `src/gastos_app/`: paquete principal
- `data/statements/`: estados de cuenta organizados por mes
- `data/raw/`: extraccion cruda por archivo
- `data/normalized/transactions.json`: transacciones consolidadas
- `data/analysis/report.json`: resumen analitico
- `data/config/category_rules.json`: memoria de clasificacion
- `app.py`: interfaz Streamlit

## Instalacion

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Importar archivos

```bash
gastos-import \
  --uyu-xls /ruta/cuenta_pesos.xls \
  --uyu-xls /ruta/cuenta_pesos_otro_mes.xls \
  --usd-xls /ruta/cuenta_dolares.xls \
  --card-pdf /ruta/tarjeta.pdf
```

Podes repetir cada flag para importar varios meses del mismo origen.

En la web, cada campo acepta multiples rutas, una por linea.

Opcionalmente:

```bash
gastos-import --card-pdf /ruta/tarjeta_mes1.pdf --card-pdf /ruta/tarjeta_mes2.pdf
```

## Importacion por carpeta mensual

Tambien podes guardar los archivos asi:

```text
data/statements/
  2026-01/
    cuenta_uyu.xls
    cuenta_usd.xls
    tarjeta.pdf
  2026-02/
    cuenta_uyu.xls
    cuenta_usd.xls
    tarjeta.pdf
```

La deteccion automatica reconoce especialmente estos nombres:

- `cuenta_uyu.xls`
- `cuenta_usd.xls`
- `tarjeta.pdf`

Tambien acepta nombres que incluyan `uyu`, `usd`, `peso`, `dolar`, `3753969`, `3753950`.

Desde terminal:

```bash
./.venv/bin/python -m gastos_app.cli --statements-dir data/statements
```

Para procesar solo algunos meses:

```bash
./.venv/bin/python -m gastos_app.cli \
  --statements-dir data/statements \
  --month 2026-01 \
  --month 2026-02
```

En la web, podes usar la seccion `Procesar carpeta mensual` del sidebar.

## Abrir la web

```bash
streamlit run app.py
```

## Tarjeta de credito automatica

El pago de la tarjeta es casi un cuarto del gasto y esta excluido del total (si
no, se contaria dos veces: una el pago y otra los consumos). El problema es que
sin los consumos ese cuarto quedaba invisible. Ahora el scraper los trae solo,
despues de capturar los movimientos de la cuenta:

```text
volver a la home (/trx/)
  -> #tarjetasCredito
  -> #verMasTarjetaCredito
  -> #headingOne          (abre el panel "ver todas")
  -> click por JS en a#movimientosActuales
  -> captura el JSON de .../movimientos_actuales/00000000
```

Queda en `src/notifier/data/tarjeta-YYYY-MM-DD.json` y los informes lo suman
solo. Para saltearlo: `gastos-scrape-itau --no-card`.

### Los cuatro detalles que no son obvios

Esta ruta no se adivina; salio de un diagnostico. Si alguna vez deja de andar,
esto es lo que hay que recordar:

1. **Hay que volver a la home primero.** Cuando se capturan los movimientos de la
   cuenta el navegador queda dentro del estado de cuenta, y ahi `#tarjetasCredito`
   no existe. Se vuelve por URL, que es deterministico y la sesion vive en las
   cookies.
2. **`btnFuncionMovimientosActuales` es una clase, no un id.** Y de los dos
   elementos que la tienen, el visible ("ver movimientos") no dispara nada.
3. **El link util llega inerte.** `a#movimientosActuales` existe en el HTML sin
   `onclick` ni `data-action`: los recibe recien cuando el panel "ver todas"
   (`#headingOne`) se recarga por AJAX. Sin abrir ese panel, el click no hace nada
   y el modal nunca abre.
4. **Ese link nunca es visible**, asi que un click de Playwright falla por mas que
   el elemento este listo. Se dispara por JS (`element.click()`), que ignora la
   visibilidad.

Lo que se guarda es el **JSON del endpoint**, no la tabla del modal: trae la
fecha desarmada, la moneda y las cuotas en campos propios. El parseo de la tabla
`#tbl_movimientos_actuales` quedo como respaldo por si el JSON no aparece.

### Como se interpreta

La navegacion vive en `scrapper.py` y la interpretacion en `card_movements.py`,
separadas a proposito: la primera necesita navegador y credenciales, la segunda
es una funcion pura que se testea con payloads y tablas de ejemplo. Cuando Itaú
cambie algo, el ajuste va en `card_movements` y se verifica sin volver a entrar
al banco. Los snapshots guardan el payload crudo, asi que un arreglo en el parser
se aplica tambien a lo ya bajado.

Dos cosas que hay que tener presentes del resumen de la tarjeta:

- **El signo esta al revés.** Un consumo figura en positivo y los credidos en
  negativo; en el resto de la app un gasto es negativo.
- **`RECIBO DE PAGO` es el pago de la tarjeta**, el mismo que en la cuenta se ve
  como `DEB. VARIOS VISA-ILINK`. Va a `card_payment`, que esta excluido del
  gasto: asi no se cuenta dos veces ni descuenta de ninguna categoria. Y tampoco
  cuenta como ingreso, aunque en el resumen sea un credito.
- **`REDUC. IVA LEY 17934`** es la devolucion de IVA, el mismo concepto que
  `REDIVA` en la cuenta pero con otro nombre.

**Nada se lee por posicion.** Las columnas se reconocen por su contenido: una
fecha parece una fecha, un importe parece un importe, una cuota parece `3/4`. Asi
una columna nueva o reordenada no rompe el parseo. Detalles que ya estan
resueltos:

- **`42.109` son cuarenta y dos mil, `120.50` son ciento veinte con cincuenta.**
  Con un solo punto y sin coma el formato es ambiguo; lo decide la cantidad de
  digitos que siguen (tres = separador de miles).
- Las filas de encabezado, de `TOTAL` y las vacias se descartan.
- Una fila de seccion `Movimientos en dólares` cambia la moneda de las que
  siguen, y una columna de moneda explicita le gana a la seccion.
- Los consumos van negativos y los credidos (devoluciones, pagos) positivos.
- **Las filas crudas se guardan en el JSON** junto con los movimientos, asi que
  si el parseo sale mal se puede rehacer sin volver a scrapear.
- Cada corrida baja el ciclo entero, asi que los movimientos se **deduplican por
  id**: dos corridas el mismo dia no duplican el gasto.

Si algo de la tarjeta falla, la corrida sigue y deja un `aviso:` en el log. Los
movimientos de la cuenta ya estan capturados a esa altura y perderlos por un
problema en la tarjeta seria cambiar un hueco por otro mas grande.

## Fijo vs decidible, ritmo y cuotas

Tres cosas que contestan la misma pregunta: de todo lo que se gasto, sobre
cuanto se podia decidir algo. Un total que dice "gastaste 93.000" mezcla el
alquiler, que este mes no se movia, con el delivery, que si.

### Fijo vs decidible

El informe quincenal separa los dos. **No alcanza con clasificar por categoria**:
`hogar` junta el debito automatico de UTE con una compra en la ferreteria, y solo
el primero es inevitable. Por eso se mira la categoria (`FIXED_CATEGORIES`) y
tambien el comercio (`FIXED_KEYWORDS`, los debitos automaticos).

Hoy la division real es 70% fijo / 30% decidible: el numero grande del informe
casi no dependia de decisiones.

### Cuotas ya comprometidas

Una compra en 6 cuotas aparece de a una por mes, asi que ningun informe mostraba
cuanto de los meses que vienen ya estaba vendido. Ahora se proyecta desde las
cuotas que trae el resumen de la tarjeta (`3/6`, `6/12`).

Dos cuidados que estan resueltos:

- **Un mismo plan aparece en varios snapshots** con la cuota avanzando (5/6 un
  mes, 6/6 el siguiente). Se agrupa por plan y gana la cuota mas alta vista; sin
  eso el compromiso se contaria una vez por snapshot.
- **El compromiso no depende del periodo del informe.** Se miran todos los planes
  vigentes, no solo los que tocaron esa quincena.

### Aviso de ritmo

Es lo unico del mensaje diario que mira la quincena **en curso** y no un periodo
cerrado: sirve para llegar antes, no para enterarse despues.

```text
⚠️ RITMO · día 5 de 16 (16 al 31 de agosto)
• Supermercado $2.273 de $6.000 · 21% arriba del ritmo · termina en $7.272
```

Lo que importa es el **ritmo**, no el total: haber usado el 60% del presupuesto
de delivery no dice nada hasta saber si se va por el dia 5 o por el 14. `pace` es
cuanto mas rapido se gasta que el reparto parejo del periodo.

El aviso sale solo cuando hay algo que avisar, y filtra por dos cosas a la vez
(`PACE_ALERT_RATIO` y `PACE_ALERT_MIN_AMOUNT`): ir al doble de ritmo en una
categoria de $200 no es una noticia, y un aviso que salta por cualquier cosa se
deja de leer.

Los presupuestos por quincena se editan en `data/config/budgets.json`, sin tocar
codigo. Los valores iniciales salen del historial redondeado: son una linea base
para empezar a medir, no una meta.

## Notas

- Itaú muestra a veces un modal promocional despues del login
  (`#tarjetas-pendientes-entrega`, "Seguir mis tarjetas"). No bloquea por estar
  encima: bloquea por su `.modal-backdrop` a pantalla completa, con
  `data-backdrop="static"`. El sintoma es que `#cajasDeAhorro` figura visible pero
  el click se queda reintentando hasta agotar el timeout.
  Tres cosas a tener en cuenta si hay que volver a tocarlo:
  - **El `:visible` de los selectores no es opcional.** La home tiene cuatro
    `.modal-content` en el DOM y casi todos ocultos, asi que un locator sin filtrar
    resuelve a uno oculto y el modal real pasa desapercibido.
  - **El `onclick` esta en el `span`, no en el `button.close`** que lo contiene, asi
    que el span va primero en `PROMO_MODAL_CLOSE_SELECTORS`.
  - **No agregar un `[data-dismiss=modal]` generico**: el link "No volver a mostrar"
    tambien lo tiene y desactiva el banner en la cuenta para siempre.

  El scraper lo chequea justo antes de cada click (gratis: `:visible` no espera),
  registra un `locator handler` de Playwright por si aparece en medio de una accion,
  reintenta una vez si el click fallo y habia modal, y como ultimo recurso manda
  `Escape`. Verifica despues de cada click que el modal efectivamente se fue, porque
  la falla tipica no es que el click de error sino que no dispare nada.
  Para diagnosticar de nuevo, el script `diag_modal.py` que quedo en el scratchpad
  de la sesion loguea y lista todos los overlays por frame con su visibilidad.
- El parser del PDF intenta primero extraer texto; si no encuentra suficiente, renderiza paginas y usa OCR.
- Las transacciones ambiguas quedan marcadas con `needs_review=true` para corregirlas desde la web.
- Las correcciones se guardan en `data/config/category_rules.json` y se reutilizan en futuras corridas.

## Como se clasifica un movimiento

`data/config/category_rules.json` tiene cuatro secciones, y se prueban en este orden:

1. `exact`: descripcion completa normalizada -> categoria. Gana siempre.
2. `accounts`: cuenta de la contraparte de un traspaso -> categoria.
3. `patterns`: descripcion sin numeros de terminal, comprobante ni cuota.
4. `contains`: keyword -> categoria.

Cuando el movimiento viene de Itaú se prueban varias lecturas de la misma
operacion: la descripcion sola y la descripcion mas el `descripcionAdicional`
(que en los traspasos trae la contraparte, `"Carolina Quevedo - Otro"`). Las
reglas `exact` y `accounts` se buscan sobre todas las lecturas antes de que
cualquier keyword pueda matchear.

### Reglas por cuenta

Un traspaso se lee igual todos los meses salvo por el numero de cuenta, asi que
la regla util es sobre la cuenta y no sobre la descripcion:

```json
"accounts": {
  "a:8545113": "mascotas",
  "de:2993577": "ingreso",
  "1648806": "ahorros_inversiones"
}
```

El prefijo `a:` / `de:` ata la regla al sentido del movimiento; sin prefijo
aplica en las dos direcciones. Corregir un traspaso desde la web escribe la
regla por cuenta ademas de la regla exacta.

### Reglas generalizadas

Itaú antepone el numero de caja al comercio (`COMPRA 1704 (CPATU)`,
`COMPRA 1252 (CPATU)`) y numera las cuotas (`FARMACIA SAN ROQUE 3/ 4`). Una
regla `exact` aprendida sobre eso solo puede volver a matchear ese mismo
movimiento: al mes siguiente la misma tienda vuelve a caer en `otros`.

Al corregir una compra desde la web se guarda ademas la version sin numeros en
`patterns`, que cubre las demas cajas y las cuotas que faltan. Las reglas
`exact` ya aprendidas se derivan solas al cargar el archivo.

Dos casos donde generalizar seria peor y por eso no se hace:

- **Mesa de cambio y traspasos**: ahi el numero es la identidad (el comprobante
  de la operacion, la cuenta de la contraparte). Sin el numero, siete reglas
  distintas se convertirian en una sola.
- **Dos reglas exactas que generalizan al mismo texto con categorias
  distintas**: no se deriva ninguna. Cae en `otros` y lo corrige una persona.

### Devoluciones de IVA y reversos

`REDIVA`, `DEV.IVA`, `DEVOLUCION` y `CRE.VARIOS` entran a la cuenta como credito
pero no son ingreso: son plata que ya se gasto y volvio. Se marcan con
`transfer_group="refund"`, heredan la categoria del comercio que las origino y
**descuentan** de esa categoria en vez de sumar a ingresos. Las que no se pueden
atribuir a ningun comercio van a `devoluciones`.

El resumen diario las muestra en su propia linea (`↩️ Devoluciones ... ya
descontadas`) para que el total de gastos no parezca salido de la nada. Una
categoria puede quedar negativa si la devolucion llega en otro periodo que el
gasto; ahi la linea sale con signo.

### Comercios que no se aprenden

En un marketplace o una pasarela el nombre del comercio no dice nada de que se
compro: un mes son tuppers y el otro un regalo. Aprender una regla ahi acierta
una vez y miente todas las demas, y encima en silencio.

Esos comercios estan en `NEVER_LEARN_KEYWORDS` (`config.py`) y quedan en `otros`
a proposito, para que caigan en la cola de revision cada vez. Corregir uno desde
la web **no escribe una regla**: guarda la correccion en `transactions`, atada al
id de esa compra, asi la eleccion no se derrama sobre las que vienen.

```json
"transactions": { "a1b2c3d4e5f6a7b8": "hogar" }
```

### Keywords: donde matchean

Un keyword de `contains` tiene que arrancar donde arranca una palabra, pero
puede seguir con cualquier cosa. Eso es a proposito: Itaú recorta la razon
social y le pega el numero de comprobante (`CAMBIOSTOLD37008144`,
`REDIVA 19210FROG`), asi que el final tiene que quedar libre. El arranque no:
sin ese borde, `spa` matcheaba adentro de `tra`**`spa`**`so` y todos los
traspasos salian como belleza.

Cuando matchea mas de un keyword **gana el mas largo**, por ser el mas
especifico: `visa-ilink` le gana a `ilink`, `iva paquete` a `paquete`,
`veterinaria` a `vet`. Si ademas miden lo mismo desempata `CATEGORY_PRIORITY`
(`config.py`), que va de lo concreto a lo generico y deja los cajones de banco
al final.

Antes ganaba el que estuviera mas arriba en el diccionario, y eso dejaba
categorias enteras inalcanzables: todo lo veterinario caia en `salud` porque
`vet` estaba en las dos listas, y `psicologo` solo se alcanzaba por regla
exacta. **Un keyword no puede estar en dos categorias**: si esta, una de las dos
nunca lo ve.

### Cambio de moneda vs transferencia

Itaú saca por la mesa de cambio dos cosas distintas y les pone el mismo nombre:
el cambio de moneda y las transferencias que salen por ahi. En el extracto se
leen igual (`DEB. CAMBIOSTOLD37008144`), no hay contraparte ni concepto, y lo
unico que las separa es el monto. Arriba del umbral es cambio de moneda; abajo,
transferencia bancaria. Los umbrales estan en `CURRENCY_EXCHANGE_MIN_AMOUNT`
(`config.py`): 10.000 UYU y 250 USD.

El arbitraje toca unicamente los movimientos de la mesa de cambio. Un traspaso
de $60.000 a una persona sigue siendo una transferencia, y una regla `exact` o
`accounts` sobre un `CAMBIOSTOLD` puntual le gana al umbral.

## Notificaciones por WhatsApp y Telegram

El resumen diario ya se puede generar con:

```bash
gastos-notify-preview
```

### Informe quincenal

El **1 y el 16** sale un informe de la quincena ya cerrada: el 16 cubre del 1 al
15, y el 1 cubre del 16 al fin del mes anterior. Va como **imagen + texto**: la
imagen se ve directo en el chat de Telegram sin abrir nada, y el texto abajo
sirve para buscar, reenviar y para WhatsApp, que por CallMeBot no acepta
adjuntos.

Trae las categorias ordenadas de mayor a menor con su monto y su porcentaje del
total, los diez movimientos mas pesados con su porcentaje, la comparacion contra
la quincena anterior, y aparte los internos (pago de tarjeta, traspasos propios)
que no cuentan como gasto.

```bash
gastos-notify-preview --today 2026-08-16 --force-fortnight --only fortnight
gastos-notify-send --channel telegram --force-fortnight --only fortnight --dry-run
```

**Por que quincenas naturales y no cada 14 dias corridos.** Itaú solo devuelve el
mes en curso, y una quincena natural nunca cruza de mes: siempre alcanza con el
snapshot de un solo mes y el total no puede salir corto en silencio. Un periodo
de 14 dias corridos cruza de mes seguido y depende de tener los dos snapshots.
De paso las fechas son siempre las mismas, asi que las quincenas se comparan
entre si.

La imagen se dibuja con Pillow, que ya era dependencia por el OCR de la tarjeta,
asi que el informe no agrega ninguna libreria. Las barras van todas del mismo
color a proposito: el largo ya codifica cuanto es cada categoria, y pintar cada
una de un tono distinto seria decir dos veces lo mismo. Si la imagen fallara, el
informe de texto sale igual y queda un `aviso:` en el log.

Los PNG quedan en `data/reports/` y no se versionan.

### Que se manda cada dia

- **Todos los dias**: el resumen del ultimo dia con movimientos (totales, categorias
  y los movimientos mas pesados).
- **Solo los lunes**: al resumen diario se le agrega el bloque de la semana
  lunes-domingo ya cerrada, y ademas sale un **segundo mensaje** con el desglose de
  supermercado y delivery y cuanto le toca poner a la pareja.
- **El 1 y el 16**: el informe quincenal, como imagen mas texto.

La corrida diaria ya lo incluye: no hay que programar nada aparte. Si el informe
quincenal o el compartido fallan, queda un `aviso:` en el log y la corrida
termina en cero igual, porque reintentar duplicaria el diario que ya salio.

El mensaje compartido esta pensado para reenviarlo tal cual. Divide a la mitad por
defecto; para cambiar la proporcion, en `.env`:

```bash
GASTOS_SHARED_SPLIT=40   # tambien acepta 0.4
```

Para probar cualquiera de los dos sin esperar al lunes:

```bash
gastos-notify-preview --today 2026-08-10               # los dos mensajes
gastos-notify-preview --force-weekly --only shared     # solo el de la pareja
```

El resumen semanal se arma leyendo un snapshot por cada mes que toca la semana,
porque Itaú solo devuelve el mes en curso. Si falta el snapshot de alguno de esos
meses, los dos mensajes lo avisan en vez de reportar un total corto en silencio.

Para enviarlo por mensajeria, ahora tenes:

```bash
gastos-notify-send --channel whatsapp --channel telegram
```

Si queres hacer todo en un solo paso, incluyendo el scraping previo de Itaú:

```bash
gastos-daily-run --channel whatsapp --channel telegram
```

### Configuracion por `.env`

El comando lee variables desde `.env` en la raiz del proyecto.

Ejemplo:

```bash
CALLMEBOT_PHONE=+59800112233
CALLMEBOT_APIKEY=tu_apikey
TELEGRAM_BOT_TOKEN=123456:ABCDEF
TELEGRAM_CHAT_ID=123456789
```

### WhatsApp con CallMeBot

Es la opcion gratuita para uso personal.

1. Agrega el contacto de CallMeBot: `+34 644 66 32 62`
2. Envia por WhatsApp: `I allow callmebot to send me messages`
3. El bot te responde con tu `APIKEY`
4. Guarda `CALLMEBOT_PHONE` y `CALLMEBOT_APIKEY` en `.env`

Despues podes probar sin enviar:

```bash
gastos-notify-send --channel whatsapp --dry-run
```

Y enviar de verdad:

```bash
gastos-notify-send --channel whatsapp
```

### Telegram con Bot API

1. Crea un bot con `@BotFather`
2. Copia el token en `TELEGRAM_BOT_TOKEN`
3. Escribile un mensaje a tu bot
4. Obtene tu chat id
5. Guarda `TELEGRAM_CHAT_ID` en `.env`

Prueba:

```bash
gastos-notify-send --channel telegram --dry-run
gastos-notify-send --channel telegram
```

### Ambos canales juntos

```bash
gastos-notify-send --channel whatsapp --channel telegram --print-message
```

### Elegir que mensaje sale

Los lunes salen dos mensajes. Para acotarlo:

```bash
gastos-notify-send --channel telegram --only daily     # sin el de la pareja
gastos-notify-send --channel telegram --only shared    # solo el de la pareja
gastos-daily-run   --channel telegram --no-shared      # corrida diaria sin el compartido
```

Si el resumen diario sale bien y despues falla el compartido, la corrida termina en
cero y deja un `aviso:` en el log: reintentar todo duplicaria el diario que ya llego.

### Programarlo todos los dias

El scraper y el envio tambien leen credenciales y tokens desde `.env`. Asegurate de tener, ademas:

```bash
ITAU_DOCUMENTO=12345678
ITAU_PASSWORD=tu_clave
ITAU_ACCOUNT_HREF=/inst/tu/ruta/opcional
```

Primero proba la corrida completa sin enviar:

```bash
gastos-daily-run --channel whatsapp --channel telegram --dry-run --print-message
```

Ejemplo de cron para correrlo cada dia a las `12:00`:

```cron
0 12 * * * cd /Users/tu_usuario/ruta/gastos_app && ./.venv/bin/gastos-daily-run --channel whatsapp --channel telegram >> /tmp/gastos_daily_run.log 2>&1
```
