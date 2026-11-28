"""Validate selections and price an order from the current database menu."""

from collections import Counter


class CheckoutError(ValueError):
    pass


def price_items(items, products, options):
    """Return immutable receipt fields and aggregate quantities by product."""
    quantities = Counter()
    lines = []
    for item in items:
        product = products.get(item.product_id)
        if not product:
            raise CheckoutError("A product in your cart is no longer available.")

        groups = set(product["groups"])
        if item.options.get("temperature") == 1:
            groups.discard("ice")
        if item.options.keys() != groups:
            raise CheckoutError(f"Review the customization options for {product['name']}.")

        unit_price = product["price_cents"]
        choices = []
        for code in product["groups"]:
            if code not in groups:
                continue
            group = options[code]
            chosen = item.options[code]
            numbers = chosen if group["multi"] else [chosen]
            if (
                not isinstance(numbers, list)
                or any(type(index) is not int or not 0 <= index < len(group["values"]) for index in numbers)
                or len(numbers) != len(set(numbers))
            ):
                raise CheckoutError(f"Invalid {group['label'].lower()} selection.")
            for index in numbers:
                label, surcharge = group["values"][index]
                choices.append((code, index, label, surcharge))
                unit_price += surcharge

        quantities[item.product_id] += item.quantity
        lines.append({
            "product_id": item.product_id, "name": product["name"], "quantity": item.quantity,
            "unit_price_cents": unit_price, "choices": choices,
        })

    return lines, quantities
