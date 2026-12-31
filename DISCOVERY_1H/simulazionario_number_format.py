"""
Formattatore numerico centrale SIMULAzionario.

Regola:
- massimo 3 decimali;
- quarta cifra 7, 8 o 9: incrementa la terza;
- quarta cifra 0-6: tronca;
- virgola decimale italiana.

Non modifica mai i valori originali utilizzati nei calcoli.
"""

from decimal import Decimal, InvalidOperation, ROUND_DOWN


def _to_decimal(value):
    if isinstance(value, bool):
        raise TypeError("I valori booleani non sono numeri formattabili")

    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError("Valore numerico vuoto")

        # Accetta anche valori già scritti in formato italiano.
        if "," in raw and "." in raw:
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", ".")

        try:
            number = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError(f"Valore numerico non valido: {value}") from exc
    else:
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"Valore numerico non valido: {value}") from exc

    if not number.is_finite():
        raise ValueError("Non sono ammessi valori NaN o infiniti")

    return number


def format_number(value, decimals=3, thousands=True):
    """
    Formatta un numero secondo la regola SIMULAzionario.

    decimals: numero di decimali visualizzati, da 0 a 3.
    thousands: separatore italiano delle migliaia.
    """
    if not isinstance(decimals, int) or isinstance(decimals, bool):
        raise TypeError("decimals deve essere un numero intero")

    if not 0 <= decimals <= 3:
        raise ValueError("decimals deve essere compreso tra 0 e 3")

    number = _to_decimal(value)
    negative = number < 0
    magnitude = abs(number)

    unit = Decimal(1).scaleb(-decimals)

    # Troncamento della parte eccedente.
    truncated = magnitude.quantize(unit, rounding=ROUND_DOWN)

    # Individua la cifra immediatamente successiva ai decimali richiesti.
    next_digit = int(
        ((magnitude - truncated) / unit * 10)
        .to_integral_value(rounding=ROUND_DOWN)
    )

    # Regola speciale: incremento soltanto con cifra 7, 8 o 9.
    if next_digit >= 7:
        truncated += unit

    if negative and truncated != 0:
        truncated = -truncated

    raw = f"{abs(truncated):,.{decimals}f}"

    if thousands:
        raw = raw.replace(",", "_").replace(".", ",").replace("_", ".")
    else:
        raw = raw.replace(",", "").replace(".", ",")

    return ("-" if truncated < 0 else "") + raw


def format_price(value):
    """Formato standard per prezzi e quotazioni."""
    return format_number(value, decimals=3)


def format_percent(value):
    """Formato standard per percentuali."""
    return format_number(value, decimals=3) + "%"


def format_value(value, decimals=3):
    """Alias generale per la formattazione dei valori numerici."""
    return format_number(value, decimals=decimals)


__all__ = [
    "format_number",
    "format_price",
    "format_percent",
    "format_value",
]
