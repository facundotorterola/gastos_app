from __future__ import annotations

from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
NORMALIZED_DIR = DATA_DIR / "normalized"
ANALYSIS_DIR = DATA_DIR / "analysis"
CONFIG_DIR = DATA_DIR / "config"
STATEMENTS_DIR = DATA_DIR / "statements"
DEFAULT_RULES_PATH = CONFIG_DIR / "category_rules.json"
BUDGETS_PATH = CONFIG_DIR / "budgets.json"

# Gasto que en el mes ya estaba decidido: no se puede mover sin cambiar algo de
# fondo. Separarlo del resto es lo que hace que el total signifique algo, porque
# el 67% del gasto entra por aca y no admite decisiones este mes.
FIXED_CATEGORIES = {
    "alquiler",
    "impuestos",
    "suscripciones",
    "servicios",
    # 2.000 cada dos semanas en las 10 quincenas del historico, sin faltar una.
    "psicologo",
    # El contador, 3.116 por mes.
    "servicios_profesionales",
}

# Y los debitos automaticos, que caen en categorias mixtas. `hogar` junta el
# debito de UTE con una compra en la ferreteria: por categoria sola no alcanza.
FIXED_KEYWORDS = (
    "ute",
    "antel",
    "mapfre",
    "acsa",
    "bps",
    "cjppu",
    "riogas",
    "deb.aut",
    "debito automatic",
    "entrenate",
)

# Presupuesto por categoria y por quincena. Los valores iniciales salen del
# historial, redondeados: son una linea base para empezar a medir, no una meta.
# Se editan en `data/config/budgets.json` sin tocar codigo.
# Solo se presupuesta lo que pasa en casi todas las quincenas. Un gasto
# esporadico (ropa, regalos, viajes) no tiene ritmo que medir: el presupuesto
# queda en cero y cualquier compra dispara un aviso, o queda inflado y no avisa
# nunca. Y un gasto mensual (alquiler, impuestos) cae en una quincena o en la
# otra segun el dia, asi que por quincena tampoco se puede medir.
#
# Los valores son la mediana de 10 quincenas reales mas 25%: avisan cuando el
# gasto se sale del patron propio, no en cada quincena normal.
DEFAULT_BUDGETS = {
    "delivery": 10200.0,
    "supermercado": 9300.0,
    "salidas_a_comer": 3000.0,
    "transporte": 600.0,
}

# Cuando avisar que una categoria va rapido. 1,15 es 15% arriba del ritmo parejo
# del periodo; por debajo de eso el aviso seria ruido.
PACE_ALERT_RATIO = 1.15

# Y un piso en plata: ir al doble de ritmo en una categoria de $200 no es una
# noticia. Un aviso que salta por cualquier cosa se deja de leer.
PACE_ALERT_MIN_AMOUNT = 500.0

# Itaú rutea por la mesa de cambio dos cosas distintas y les pone el mismo
# nombre: el cambio de moneda propiamente dicho y las transferencias que salen
# por ahi. En el extracto se leen igual ("DEB. CAMBIOSTOLD37008144"), no hay
# contraparte ni concepto, y lo unico que las separa es el monto.
CURRENCY_DESK_KEYWORDS = (
    "cambiosop",
    "cambiostold",
    "cambiostolc",
    "cambiosst",
    # Operacion rechazada: la plata vuelve. Entra aca para que el reverso caiga
    # en la misma categoria que el movimiento que anula.
    "cambiosrech",
)

# A que categoria va cada codigo de la mesa de cambio segun el monto:
# (arriba del umbral, abajo del umbral).
#
# `cambiosst` grande es el giro mensual al Banco Hipotecario para la compra de la
# casa: son ~40.000 por mes que NO son gasto de consumo, son plata que se
# convierte en un activo. Contarlos como gasto inflaba el total en un 26% y
# hacia parecer decidible lo que en realidad es el ahorro mas importante.
CURRENCY_DESK_RESOLUTION = {
    "cambiosop": ("cambio_de_monedas", "transferencias_bancarias"),
    "cambiostold": ("cambio_de_monedas", "transferencias_bancarias"),
    "cambiostolc": ("cambio_de_monedas", "transferencias_bancarias"),
    "cambiosrech": ("cambio_de_monedas", "transferencias_bancarias"),
    "cambiosst": ("ahorros_inversiones", "transferencias_bancarias"),
}

# Plata que sale de la cuenta pero no se consume: se convierte en un activo. No
# suma al gasto, pero tampoco se esconde: va en su propia linea del informe.
SAVINGS_CATEGORIES = {"ahorros_inversiones"}

# Arriba de este monto lo tratamos como cambio de moneda; abajo, como
# transferencia bancaria. Los valores por moneda son del mismo orden: 10k UYU.
DEFAULT_CURRENCY_EXCHANGE_MIN_AMOUNT = 10_000.0
CURRENCY_EXCHANGE_MIN_AMOUNT = {
    "UYU": 10_000.0,
    "USD": 250.0,
}

# Devoluciones de IVA y reversos de compra. Entran a la cuenta como credito,
# pero no son ingreso: son plata que ya se gasto y volvio, asi que descuentan
# del gasto de la categoria que las origino.
# `cre. cambiosrech` es una transferencia rechazada: sin esto el gasto original
# quedaba contado y encima el reverso sumaba como ingreso, errando dos veces.
REFUND_KEYWORDS = (
    "rediva",
    "dev.iva",
    "dev. iva",
    "devolucion",
    "devolución",
    "cre.varios",
    "cre. cambiosrech",
    "cre.cambiosrech",
    # Mismo concepto que REDIVA pero como lo nombra el resumen de la tarjeta.
    "reduc. iva",
    "reduc.iva",
)

# Keywords que vivian en dos categorias a la vez. El desempate por prioridad ya
# los resuelve bien, pero se sacan del archivo guardado igual: un keyword
# repetido se lee como si las dos categorias lo miraran, y no es asi.
RELOCATED_KEYWORDS = {
    "salud": ("punto vet", "vet", "mapfre"),
    "servicios_profesionales": ("psicologa", "psicólogo", "psicologo"),
    "suscripciones": ("playstation",),
}

# Comercios donde el nombre no dice nada de que se compro: marketplaces y
# pasarelas donde un mes son tuppers y el otro un regalo. Corregir uno de estos
# NO escribe una regla, porque la regla acertaria una vez y mentiria todas las
# demas. Quedan en `otros` a proposito, van a la cola de revision, y la
# correccion se guarda para esa compra sola.
NEVER_LEARN_KEYWORDS = (
    "compraloahor",
    "mercadolibre",
    "merpago*mercadolibre",
    "compralo ahora",
)

DEFAULT_CATEGORY_RULES = {
    "exact": {},
    # Correccion de una compra puntual, por id de transaccion. Es lo que permite
    # categorizar compra por compra en los comercios de NEVER_LEARN_KEYWORDS sin
    # que la eleccion se derrame sobre las que vienen.
    "transactions": {},
    # Cuenta de la contraparte de un traspaso -> categoria. La clave puede ser
    # el numero solo (aplica en las dos direcciones) o `a:<numero>` / `de:<numero>`
    # para atar la regla al sentido del movimiento.
    "accounts": {
        "a:8545113": "mascotas",
        # Plata que manda otra persona. Va atada al sentido: si algun dia sale
        # plata hacia esa cuenta es un gasto y no tiene por que ser un ingreso.
        # 2.000 cada dos semanas: es el psicologo. La regla exacta que habia
        # dependia del `descripcionAdicional`, que el extracto en texto no trae,
        # asi que 34.000 en cinco meses caian en transferencias_bancarias.
        "a:1368010": "psicologo",
        "de:3083748": "ingreso",
        "de:2993577": "ingreso",
        # 3753950 es la cuenta propia en dolares (ver `infer_statement_kind`).
        # Traer plata de ahi no es un ingreso nuevo, es la misma plata cambiando
        # de cuenta: va sin direccion porque en los dos sentidos es interna.
        "3753950": "transfer",
        "3753969": "transfer",
    },
    # Monto exacto -> categoria, SOLO para los movimientos de la mesa de cambio,
    # donde el banco no dice a quien se le pago y el comprobante cambia siempre.
    # Un pago recurrente de monto fijo se identifica por el monto: el contador
    # cobra 3.116 todos los meses y es lo unico estable que queda.
    #
    # Se limita a la mesa de cambio a proposito: una compra de 3.116 en el
    # supermercado no puede volverse el contador.
    "amounts": {
        # El contador, todos los meses.
        "3116.00": "servicios_profesionales",
        # La persona que viene a limpiar la casa.
        "1800.00": "hogar",
    },
    # Descripcion sin los numeros de terminal, comprobante ni cuota. Es lo que
    # hace que corregir una compra sirva para las demas sucursales del mismo
    # comercio y para las cuotas siguientes.
    "patterns": {},
    "contains": {
        "supermercado": [
            "mercadito",
            "disco",
            "frog",
            "kinko",
            "tata",
            "tienda inglesa",
            "la huerta",
            "mercantino",
            "el trebol",
            "verde vida",
            "mercado tiki",
            "mini almacen",
            "puesto ",
        ],
        "salidas_a_comer": [
            "burger king",
            "mc donald",
            "mcdonald",
            "cafe",
            "heladeria",
            "308 (cpatu)",
            "rest ",
            "restaurant",
            "feliciano",
            "beerbros",
            "patria be",
            "dulce sofia",
            "byluli",
            "croissant",
            "molienda",
            "croabas",
            "la espiga",
            "masa",
            "olivo",
        ],
        "delivery": [
            "pedidosya",
            "pedidosy",
            "pizza",
            "lokotas",
        ],
        "transporte": [
            "taxi",
            "ubr",
            "uber",
            "stm",
        ],
        "cambio_de_monedas": [
            "cambiosop",
            "cambiostold",
            "cambiostolc",
            "cambio de moneda",
            "cambio de monedas",
        ],
        "alquiler": [
            "acsaal",
            "acsa",
        ],
        # Un traspaso saliente es plata que se va a un tercero: cuenta como gasto.
        # Va antes que `transfer`, que queda para los movimientos entre cuentas
        # propias y no se suma al total del dia.
        "transferencias_bancarias": [
            "cambiosst",
            "cambiosrech",
            "traspaso a",
        ],
        "ahorros_inversiones": [
            "plazo fijo",
            "inversion",
            "inversión",
            "broker",
            "fondo",
            "etf",
            "acciones",
            "ahorro",
        ],
        "regalos": [
            "gift",
            "regalo",
            "floreria",
            "austera",
            "mosca hnos",
        ],
        "viajes": [
            "hotel",
            "despegar",
            "pasaje",
            "turil",
            "buque bus",
            "buquebus",
        ],
        "vacaciones": [
            "booking",
            "airbnb",
        ],
        "ocio": [
            "playstation",
            "cine",
            "bohemia",
            "futbol",
            "salida",
            "padel",
            "redtickets",
            "tickant",
            "lumepic",
            "recrea",
        ],
        "ropa": [
            "new balance",
            "lemon",
            "tiendamia",
            "decathlon",
            "pimenton",
            "daniel cassin",
            "lolita",
            "lenceria",
            "sisi",
            "ropa",
            "sho",
        ],
        "belleza": [
            "peluqueria",
            "bath & body works",
            "spa",
            "perfume",
        ],
        "servicios": [
            "paquete",
            "seguro",
        ],
        "comisiones_bancarias": [
            "comision",
            "cambioscom",
        ],
        # Los keywords de psicologo estaban duplicados aca y, como esta categoria
        # se evaluaba antes, `psicologo` solo se alcanzaba por regla exacta.
        "servicios_profesionales": [
            "contador",
            "abogado",
            "estudio",
        ],
        "psicologo": [
            "psicologa",
            "psicólogo",
            "psicologo",
            "terapia",
        ],
        "hogar": [
            "flores",
            "hurban",
            "antel",
            "ute",
            "riogas",
            "todolandia",
            "ferretotal",
            "ferreteria",
            "mapfre",
        ],
        "salud": [
            "entrenate",
            "farmashop",
            "farmacia",
            "san roque",
        ],
        # `vet` vivia tambien en salud, y como salud se evaluaba antes, ningun
        # gasto veterinario llegaba nunca a mascotas.
        "mascotas": [
            "punto vet",
            "puntovet",
            "mundocanino",
            "veterinaria",
            "vet",
            "mascota",
            "petshop",
            "pet shop",
        ],
        "impuestos": [
            "bps",
            "cjppu",
            "iva paquete",
        ],
        "retiro_efectivo": [
            "retiro",
            "cajero",
            "bred",
        ],
        # `playstation` estaba tambien en ocio, que ganaba: se deja donde estaba
        # funcionando para no mover una categorizacion que ya venia bien.
        "suscripciones": [
            "asociaci",
            "openai",
            "chatgpt",
            "google one",
            "hbomax",
            "hbo max",
            "preply",
        ],
        "transfer": [
            "traspaso",
            "ilink",
        ],
        # `recibo de pago` es como el resumen de la tarjeta nombra el pago que
        # ya se vio salir de la cuenta como `visa-ilink`. Tiene que quedar en
        # card_payment: es excluido del gasto, asi que no se cuenta dos veces ni
        # descuenta de ninguna categoria.
        "card_payment": [
            "visa-ilink",
            "recibo de pago",
            "pagos",
            "pago tarjeta",
            "tarjeta",
        ],
        "ingreso": [
            "salario",
            "sueldo",
            "credito",
            "cre.",
            "cre ",
            "deposito",
        ],
    },
}

# Cuando mas de un keyword matchea el mismo movimiento gana el mas largo, por
# ser el mas especifico ("visa-ilink" sobre "ilink", "iva paquete" sobre
# "paquete"). Esta lista desempata cuando ademas miden lo mismo: va de lo
# concreto a lo generico, y los cajones de banco quedan ultimos porque casi
# cualquier movimiento pasa por alguno.
CATEGORY_PRIORITY = [
    "supermercado",
    "delivery",
    "salidas_a_comer",
    "transporte",
    "mascotas",
    "psicologo",
    "salud",
    "belleza",
    "ropa",
    "hogar",
    "ocio",
    "vacaciones",
    "viajes",
    "regalos",
    "alquiler",
    "impuestos",
    "suscripciones",
    "servicios_profesionales",
    "servicios",
    "ahorros_inversiones",
    "comisiones_bancarias",
    "retiro_efectivo",
    "devoluciones",
    "cambio_de_monedas",
    "transferencias_bancarias",
    "card_payment",
    "transfer",
    "ingreso",
    "otros",
]

KNOWN_CATEGORIES = [
    "supermercado",
    "salidas_a_comer",
    "delivery",
    "transporte",
    "cambio_de_monedas",
    "alquiler",
    "transferencias_bancarias",
    "ahorros_inversiones",
    "regalos",
    "viajes",
    "vacaciones",
    "ocio",
    "ropa",
    "belleza",
    "servicios",
    "comisiones_bancarias",
    "servicios_profesionales",
    "psicologo",
    "salud",
    "hogar",
    "mascotas",
    "suscripciones",
    "impuestos",
    "retiro_efectivo",
    "devoluciones",
    "transfer",
    "card_payment",
    "ingreso",
    "otros",
]


def ensure_data_dirs() -> None:
    for path in (RAW_DIR, NORMALIZED_DIR, ANALYSIS_DIR, CONFIG_DIR, STATEMENTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
