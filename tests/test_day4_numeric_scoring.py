"""Independent positive/negative tests for numeric-only fact labels."""
import pytest
from src.evaluation.metrics import answer_score

@pytest.mark.parametrize('answer,fact,score', [
    ('최소 7mm', '7', 1), ('최대 0.45mm', '0.45', 1),
    ('길이는 0.80cm입니다', '0.8', 1), ('무게 150gsm', '150', 1),
    ('전력량 12Wh', '12', 1), ('최대 2,400dpi', '2400', 1),
    ('27mm', '7', 0), ('7.5mm', '7', 0), ('-7mm', '7', 0),
    ('11.8kg', '1.8', 0), ('0.451mm', '0.45', 0),
    ('DCP-T730DW', '730', 0), ('X7mm', '7', 0),
    ('7unknown', '7', 0), ('7mm2', '7', 0), ('7e3', '7', 0),
    ('[MAN-EXAMPLE#p7#01]', '7', 0), ('1,700mm', '700', 0),
    ('7cm', '7mm', 0), ('11.8 kg', '1.8 kg', 0),
    ('0.9mm', '0.09', 0), ('7.', '7', 1),
    ('문서에 7장', '7', 1), ('7 mm', '7', 1),
    ('3–87매', '87', 1), ('3-87매', '87', 1), ('3 - 87매', '87', 1),
    ('-87매', '87', 0), ('-9--3mm', '3', 0), ('-9--3mm', '-3', 1),
    ('X3-87DW', '87', 0), ('3-87mm', '8', 0),
])
def test_bare_numeric_label(answer,fact,score):
    assert answer_score(answer,[fact])==score
