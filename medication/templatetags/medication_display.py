from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def trim_decimal(value):
    """Display the original decimal value without fractional trailing zeroes."""
    if isinstance(value, (int, Decimal)):
        text = format(value, "f") if isinstance(value, Decimal) else str(value)
        return text.rstrip("0").rstrip(".") if "." in text else text
    return value
