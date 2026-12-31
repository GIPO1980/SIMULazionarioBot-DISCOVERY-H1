from decimal import Decimal, InvalidOperation, localcontext


def format_number_with_status(value):
    """
    Formattazione numerica SIMULazionario H1.

    Massimo tre decimali.
    Quarta cifra 0-6: troncamento.
    Quarta cifra 7-9: incremento della terza cifra.
    Virgola decimale italiana.
    Punto per separare le migliaia.
    Zeri finali eliminati.

    Restituisce (testo, arrotondato_verso_l'alto).
    """

    if value is None:
        return "—", False

    if isinstance(value, bool):
        raise TypeError("Valore booleano non ammesso")

    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"Valore numerico non valido: {value!r}")

    if not number.is_finite():
        return str(number), False

    with localcontext() as ctx:
        ctx.prec = max(50, len(number.as_tuple().digits) + 30)

        negative = number < 0
        absolute = abs(number)

        # Conserviamo la regola originale: si lavora sul valore assoluto.
        thousandths = int(absolute * Decimal("1000"))
        fourth_digit = int(absolute * Decimal("10000")) % 10

        rounded_up = fourth_digit >= 7

        if rounded_up:
            thousandths += 1

        integer_part, decimal_part = divmod(thousandths, 1000)

        integer_text = f"{integer_part:,}".replace(",", ".")

        if decimal_part:
            decimal_text = f"{decimal_part:03d}".rstrip("0")
            result = f"{integer_text},{decimal_text}"
        else:
            result = integer_text

        if negative and thousandths != 0:
            result = "-" + result

        return result, rounded_up


def format_number(value):
    """Mantiene l'interfaccia originale: restituisce soltanto il testo."""
    return format_number_with_status(value)[0]


def format_number_html(value, color=None):
    """
    Formato per ReportLab Paragraph.
    Il corsivo segnala soltanto l'incremento effettivo.
    Il colore è facoltativo e riguarda il testo numerico.
    """
    from xml.sax.saxutils import escape

    text, rounded_up = format_number_with_status(value)
    content = escape(text)

    if rounded_up:
        content = f"<i>{content}</i>"

    if color:
        content = f'<font color="{escape(str(color))}">{content}</font>'

    return content
