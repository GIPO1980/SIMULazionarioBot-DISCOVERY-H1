from decimal import Decimal, InvalidOperation, ROUND_DOWN

def format_number_with_status(value):
    """
    Formattazione SIMULazionario:
    - massimo tre decimali;
    - quarta cifra 0-6: troncamento;
    - quarta cifra 7-9: incremento della terza cifra;
    - virgola italiana;
    - eliminazione degli zeri finali.
    Restituisce (testo, arrotondato_verso_alto).
    """
    if value is None:
        return "non disponibile", False

    try:
        if isinstance(value, float):
            import math
            if not math.isfinite(value):
                return "non disponibile", False

        d = Decimal(str(value))

        if not d.is_finite():
            return "non disponibile", False

        rounded_up = False
        scaled = d * Decimal("1000")

        truncated = scaled.to_integral_value(rounding=ROUND_DOWN)
        remainder = abs(scaled - truncated)

        # La quarta cifra decimale è almeno 7.
        if remainder >= Decimal("0.7"):
            if d >= 0:
                truncated += 1
            else:
                truncated -= 1
            rounded_up = True

        result = Decimal(truncated) / Decimal("1000")
        text = format(result, "f")

        if "." in text:
            text = text.rstrip("0").rstrip(".")

        if text in ("-0", ""):
            text = "0"

        return text.replace(".", ","), rounded_up

    except (InvalidOperation, ValueError, TypeError):
        return "non disponibile", False


def format_number(value):
    """API compatibile: restituisce soltanto il numero formattato."""
    return format_number_with_status(value)[0]


def format_number_html(value, color=None):
    """
    Formatta un numero per ReportLab Paragraph.
    Il corsivo viene applicato esclusivamente se c'è incremento.
    """
    from xml.sax.saxutils import escape

    text, rounded_up = format_number_with_status(value)
    content = escape(text)

    if rounded_up:
        content = f"<i>{content}</i>"

    if color:
        content = f'<font color="{escape(str(color))}">{content}</font>'

    return content
