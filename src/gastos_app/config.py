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

DEFAULT_CATEGORY_RULES = {
    "exact": {},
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
        "transferencias_bancarias": [
            "cambiosst",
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
        ],
        "viajes": [
            "hotel",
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
            "cambioscomi",
        ],
        "servicios_profesionales": [
            "contador",
            "psicologa",
            "psicólogo",
            "psicologo",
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
        ],
        "salud": [
            "mapfre",
            "entrenate",
            "punto vet",
            "vet",
        ],
        "mascotas": [
            "punto vet",
            "mundocanino",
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
        "suscripciones": [
            "asociaci",
            "openai",
            "chatgpt",
            "google one",
            "playstation",
            "preply",
        ],
        "transfer": [
            "traspaso",
            "ilink",
        ],
        "card_payment": [
            "visa-ilink",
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
    "transfer",
    "card_payment",
    "ingreso",
    "otros",
]


def ensure_data_dirs() -> None:
    for path in (RAW_DIR, NORMALIZED_DIR, ANALYSIS_DIR, CONFIG_DIR, STATEMENTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
