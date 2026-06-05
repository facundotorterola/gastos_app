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

## Notas

- El parser del PDF intenta primero extraer texto; si no encuentra suficiente, renderiza paginas y usa OCR.
- Las transacciones ambiguas quedan marcadas con `needs_review=true` para corregirlas desde la web.
- Las correcciones se guardan en `data/config/category_rules.json` y se reutilizan en futuras corridas.

## Notificaciones por WhatsApp y Telegram

El resumen diario ya se puede generar con:

```bash
gastos-notify-preview
```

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
