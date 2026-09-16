"""Imagen del informe quincenal, para que llegue vista en el chat.

Telegram muestra una foto directo en la conversacion; un PDF hay que abrirlo. Por
eso el informe sale como PNG y el texto va aparte en el mismo envio: la imagen se
lee de un vistazo, el texto es buscable y sirve tambien para WhatsApp, que por
CallMeBot no acepta adjuntos.

Se dibuja con Pillow, que ya era dependencia del proyecto por el OCR de la
tarjeta, asi que el informe no agrega ninguna libreria nueva.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont


# Paleta de la guia de visualizacion: rampa secuencial azul sobre superficie
# clara. Las barras van todas del mismo color a proposito. Pintar cada categoria
# de un tono distinto segun su tamaño codificaria dos veces lo mismo (el largo ya
# dice cuanto es) y gastaria el color, que es el unico canal libre que queda.
SURFACE = "#fcfcfb"
PLANE = "#f9f9f7"
BAR = "#256abf"
BAR_REFUND = "#006300"
INK = "#0b0b0b"
INK_SECONDARY = "#52514e"
INK_MUTED = "#898781"
GRIDLINE = "#e1e0d9"
BASELINE = "#c3c2b7"

FONT_DIR = Path("C:/Windows/Fonts")
FONT_REGULAR = "segoeui.ttf"
FONT_BOLD = "segoeuib.ttf"
FONT_SEMILIGHT = "segoeuisl.ttf"

# Se dibuja al doble y se reduce al final: los extremos redondeados de las barras
# quedan limpios sin tener que antialiasear a mano.
SCALE = 2

WIDTH = 1080
PADDING = 56
ROW_HEIGHT = 62
MOVEMENT_ROW_HEIGHT = 48
LABEL_WIDTH = 250
AMOUNT_WIDTH = 160
PERCENT_WIDTH = 96
GAP = 16
BAR_HEIGHT = 22
BAR_RADIUS = 4
MAX_IMAGE_CATEGORIES = 10
MAX_IMAGE_MOVEMENTS = 8


def _font(size: int, name: str = FONT_REGULAR) -> ImageFont.FreeTypeFont:
    """Fuente del sistema, con la de PIL como ultimo recurso.

    Si el informe corre en una maquina sin las Segoe no tiene que romper: pierde
    prolijidad tipografica, no el informe.
    """
    for candidate in (FONT_DIR / name, FONT_DIR / FONT_REGULAR):
        if candidate.exists():
            try:
                return ImageFont.truetype(str(candidate), size * SCALE)
            except OSError:
                continue
    return ImageFont.load_default(size * SCALE)


def _text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], value: str, font, fill, anchor="la") -> None:
    draw.text((xy[0] * SCALE, xy[1] * SCALE), value, font=font, fill=fill, anchor=anchor)


def _rounded(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], radius: int, fill) -> None:
    scaled = tuple(value * SCALE for value in box)
    if scaled[2] - scaled[0] < 1:
        return
    draw.rounded_rectangle(scaled, radius=radius * SCALE, fill=fill)


def _line(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], fill, width: int = 1) -> None:
    draw.line([value * SCALE for value in box], fill=fill, width=width * SCALE)


def _canvas_height(
    categories: Sequence[Any],
    movements: Sequence[Any],
    commitments: Sequence[Any] = (),
) -> int:
    """Alto con margen de sobra. La imagen se recorta al final a lo realmente
    dibujado, asi que pasarse no cuesta nada y quedarse corto corta el informe."""
    height = 420
    height += 46 + len(categories) * ROW_HEIGHT
    if movements:
        height += 70 + len(movements) * MOVEMENT_ROW_HEIGHT
    if commitments:
        height += 70 + len(commitments) * MOVEMENT_ROW_HEIGHT
    return height + 160


def _truncate(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    """Recorta con puntos suspensivos. Una etiqueta larga pisaba la barra."""
    limit = max_width * SCALE
    if font.getlength(text) <= limit:
        return text
    while text and font.getlength(f"{text}…") > limit:
        text = text[:-1]
    return f"{text.rstrip()}…"


def render_fortnight_image(
    *,
    currency: str,
    data: dict[str, Any],
    start: date,
    end: date,
    period_label: str,
    total_label: str,
    per_day_label: str,
    movement_count_label: str,
    delta_label: Optional[str],
    refund_label: Optional[str],
    decidable_label: Optional[str],
    commitment_title: Optional[str],
    commitment_rows: Sequence[tuple[str, str]],
    category_rows: Sequence[tuple[str, str, str, float]],
    movement_rows: Sequence[tuple[str, str, str, str]],
    output_path: Path,
) -> Path:
    """Dibuja el informe y devuelve la ruta del PNG.

    Recibe las filas ya formateadas por el notifier en vez de volver a calcular:
    la imagen y el mensaje de texto tienen que decir exactamente lo mismo.
    """
    categories = list(category_rows)[:MAX_IMAGE_CATEGORIES]
    movements = list(movement_rows)[:MAX_IMAGE_MOVEMENTS]
    height = _canvas_height(categories, movements, list(commitment_rows)[:MAX_IMAGE_MOVEMENTS])

    image = Image.new("RGB", (WIDTH * SCALE, height * SCALE), SURFACE)
    draw = ImageDraw.Draw(image)

    font_eyebrow = _font(20, FONT_BOLD)
    font_title = _font(38, FONT_BOLD)
    font_hero = _font(72, FONT_BOLD)
    font_body = _font(25)
    font_body_bold = _font(25, FONT_BOLD)
    font_small = _font(22, FONT_SEMILIGHT)
    font_section = _font(20, FONT_BOLD)

    content_width = WIDTH - PADDING * 2
    right_edge = WIDTH - PADDING
    cursor = PADDING

    # --- encabezado --------------------------------------------------------
    _text(draw, (PADDING, cursor), "INFORME QUINCENAL", font_eyebrow, INK_MUTED)
    cursor += 32
    _text(draw, (PADDING, cursor), period_label, font_title, INK)
    if currency != "UYU":
        _text(draw, (right_edge, cursor + 10), currency, font_body_bold, INK_MUTED, anchor="ra")
    cursor += 62

    _text(draw, (PADDING, cursor), total_label, font_hero, INK)
    cursor += 92

    subtitle = f"{movement_count_label} · {per_day_label}"
    _text(draw, (PADDING, cursor), subtitle, font_body, INK_SECONDARY)
    cursor += 34
    if delta_label:
        _text(draw, (PADDING, cursor), delta_label, font_body, INK_SECONDARY)
        cursor += 34
    if decidable_label:
        _text(draw, (PADDING, cursor), decidable_label, font_body, INK_SECONDARY)
        cursor += 34
    if refund_label:
        _text(draw, (PADDING, cursor), refund_label, font_small, INK_MUTED)
        cursor += 32

    cursor += 8
    _line(draw, (PADDING, cursor, right_edge, cursor), BASELINE)
    cursor += 34

    # --- categorias --------------------------------------------------------
    _text(draw, (PADDING, cursor), "CATEGORÍAS", font_section, INK_MUTED)
    cursor += 36

    bar_start = PADDING + LABEL_WIDTH + GAP
    bar_span = content_width - LABEL_WIDTH - GAP - AMOUNT_WIDTH - GAP - PERCENT_WIDTH
    widest = max((abs(share) for _, _, _, share in categories), default=0.0) or 1.0

    for label, amount_label, percent_label, share in categories:
        baseline = cursor + ROW_HEIGHT // 2
        _text(draw, (PADDING, baseline), _truncate(label, font_body, LABEL_WIDTH), font_body, INK, anchor="lm")

        # Se escala contra la categoria mas grande y no contra el 100%: si no, con
        # un alquiler que se lleva la mitad, todo el resto queda en una raya.
        filled = int(bar_span * min(1.0, abs(share) / widest))
        bar_top = baseline - BAR_HEIGHT // 2
        _rounded(draw, (bar_start, bar_top, bar_start + bar_span, bar_top + BAR_HEIGHT), BAR_RADIUS, GRIDLINE)
        if filled > 0:
            _rounded(
                draw,
                (bar_start, bar_top, bar_start + max(filled, BAR_RADIUS * 2), bar_top + BAR_HEIGHT),
                BAR_RADIUS,
                BAR_REFUND if share < 0 else BAR,
            )

        # El monto va fuera de la barra: adentro se recorta en las categorias
        # chicas, que son justamente las que hay que poder leer.
        _text(draw, (right_edge - PERCENT_WIDTH - GAP, baseline), amount_label, font_body_bold, INK, anchor="rm")
        _text(draw, (right_edge, baseline), percent_label, font_body, INK_SECONDARY, anchor="rm")
        cursor += ROW_HEIGHT

    # --- movimientos -------------------------------------------------------
    if movements:
        cursor += 10
        _line(draw, (PADDING, cursor, right_edge, cursor), GRIDLINE)
        cursor += 24
        _text(draw, (PADDING, cursor), "LOS MÁS PESADOS", font_section, INK_MUTED)
        cursor += 34
        description_width = right_edge - PERCENT_WIDTH - GAP - AMOUNT_WIDTH - GAP - (PADDING + 110)

        for day_label, description, amount_label, percent_label in movements:
            baseline = cursor + MOVEMENT_ROW_HEIGHT // 2
            _text(draw, (PADDING, baseline), day_label, font_small, INK_MUTED, anchor="lm")
            description = _truncate(description, font_body, description_width)
            _text(draw, (PADDING + 110, baseline), description, font_body, INK, anchor="lm")
            _text(
                draw,
                (right_edge - PERCENT_WIDTH - GAP, baseline),
                amount_label,
                font_body_bold,
                INK,
                anchor="rm",
            )
            _text(draw, (right_edge, baseline), percent_label, font_body, INK_SECONDARY, anchor="rm")
            cursor += MOVEMENT_ROW_HEIGHT

    # --- cuotas comprometidas ----------------------------------------------
    if commitment_title:
        cursor += 10
        _line(draw, (PADDING, cursor, right_edge, cursor), GRIDLINE)
        cursor += 24
        _text(draw, (PADDING, cursor), commitment_title, font_section, INK_MUTED)
        cursor += 34
        for label, detail in list(commitment_rows)[:MAX_IMAGE_MOVEMENTS]:
            baseline = cursor + MOVEMENT_ROW_HEIGHT // 2
            _text(
                draw,
                (PADDING, baseline),
                _truncate(label, font_body, LABEL_WIDTH + 200),
                font_body,
                INK,
                anchor="lm",
            )
            _text(draw, (right_edge, baseline), detail, font_body_bold, INK, anchor="rm")
            cursor += MOVEMENT_ROW_HEIGHT

    # --- pie ---------------------------------------------------------------
    cursor += 18
    _line(draw, (PADDING, cursor, right_edge, cursor), GRIDLINE)
    cursor += 20
    footer = f"{start.isoformat()} al {end.isoformat()} · generado por gastos-app"
    _text(draw, (PADDING, cursor), footer, font_small, INK_MUTED)
    cursor += 30

    # Se recorta a lo dibujado en vez de confiar en el alto estimado: cualquier
    # desajuste entre la cuenta y el dibujo cortaba la ultima fila o dejaba el
    # pie encima del contenido.
    final_height = cursor + PADDING - 20
    image = image.crop((0, 0, WIDTH * SCALE, final_height * SCALE))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.resize((WIDTH, final_height), Image.LANCZOS).save(output_path, "PNG", optimize=True)
    return output_path
