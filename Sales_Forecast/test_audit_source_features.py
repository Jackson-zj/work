from audit_source_features import extra_column_map, sum_nullable


def test_extra_month_columns_map_by_year_and_month():
    top = ['2024年退货数量', None, '2024年广告费用（本位币）', None, '2024年月仓储费用（本位币）']
    bottom = ['1月', '2月', '1月', '2月', '1月']
    mapped = extra_column_map(top, bottom)
    assert mapped['returns']['2024-01'] == 0
    assert mapped['returns']['2024-02'] == 1
    assert mapped['ads']['2024-02'] == 3
    assert mapped['storage']['2024-01'] == 4


def test_nullable_sum_does_not_turn_all_missing_into_zero():
    assert sum_nullable([None, None]) is None
    assert sum_nullable([0, None]) == 0
