from campus_link.constants import carrier_index, carrier_portal_id, carrier_suffix


def test_carrier_mapping() -> None:
    """服务类型应映射到门户所需的稳定编号。"""

    assert carrier_index(carrier="campus") == 0
    assert carrier_portal_id(carrier="campus") == "1"
    assert carrier_portal_id(carrier="telecom") == "2"
    assert carrier_portal_id(carrier="unicom") == "3"
    assert carrier_portal_id(carrier="other") == "4"
    assert carrier_index(carrier="unknown") == 0
    assert carrier_suffix(carrier="campus") == "@xyw"
    assert carrier_suffix(carrier="telecom") == "@dx"
    assert carrier_suffix(carrier="unicom") == "@lt"
    assert carrier_suffix(carrier="other") == ""
