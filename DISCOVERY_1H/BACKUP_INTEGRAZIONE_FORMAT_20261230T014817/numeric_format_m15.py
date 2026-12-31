from decimal import Decimal, InvalidOperation, localcontext


def format_number(value):
    """
    Formattazione numerica italiana:
    - massimo tre decimali;
    - quarta cifra 7, 8 o 9: incrementa la terza;
    - quarta cifra 0-6: tronca;
    - non modifica il valore originale.
    """

    if value is None:
        return "—"

    if isinstance(value, bool):
        raise TypeError("Valore booleano non ammesso")

    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"Valore numerico non valido: {value!r}")

    if not number.is_finite():
        return str(number)

    with localcontext() as ctx:
        ctx.prec = max(50, len(number.as_tuple().digits) + 20)

        negative = number < 0
        absolute = abs(number)

        # Terza cifra decimale: troncamento iniziale
        thousandths = int(absolute * 1000)

        # Quarta cifra decimale
        fourth_digit = int(absolute * 10000) % 10

        # Regola speciale concordata
        if fourth_digit >= 7:
            thousandths += 1

        integer_part = thousandths // 1000
        decimal_part = thousandths % 1000

        integer_text = f"{integer_part:,}".replace(",", ".")
        result = f"{integer_text},{decimal_part:03d}"

        if negative and thousandths != 0:
            result = "-" + result

        return result


if __name__ == "__main__":
    examples = [
        "12.3456",
        "12.3457",
        "12.3458",
        "12.3459",
        "12.9997",
        "1234567.8916",
        "-12.3457",
        "0.0007",
    ]

    for item in examples:
        print(f"{item} -> {format_number(item)}")
