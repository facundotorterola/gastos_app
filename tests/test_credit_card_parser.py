from gastos_app.parsers.credit_card_pdf import CreditCardPdfParser


def test_expand_amounts_maps_equal_values_to_usd():
    assert CreditCardPdfParser._expand_amounts([20.0, 20.0]) == [("USD", 20.0)]


def test_expand_amounts_maps_distinct_values_to_both_currencies():
    assert CreditCardPdfParser._expand_amounts([223.52, 1.52]) == [("UYU", 223.52), ("USD", 1.52)]
