from labelproof.tablescore import score_table

T = [["Drug", "Low", "High"], ["A", "5", "10"], ["B", "2.5", "20"], ["C", "1", "40"]]


def test_perfect():
    assert score_table(T, 1, [T]) == {"cell_f1": 1.0, "association": 1.0, "row_integrity": 1.0}


def test_swapped_columns_keep_cells_but_lose_meaning():
    bad = [T[0]] + [[r[0], r[2], r[1]] for r in T[1:]]
    s = score_table(T, 1, [bad])
    assert s["cell_f1"] == 1.0 and s["association"] == 0.0 and s["row_integrity"] == 0.0


def test_lost_row_shows():
    s = score_table(T, 1, [T[:-1]])
    assert s["association"] == s["row_integrity"] == 2 / 3 and s["cell_f1"] < 1


def test_shuffled_values_score_low():
    bad = [T[0], ["A", "2.5", "40"], ["B", "1", "10"], ["C", "5", "20"]]
    assert score_table(T, 1, [bad])["association"] == 0.0


def test_no_table_scores_zero():
    assert score_table(T, 1, []) == {"cell_f1": 0.0, "association": 0.0, "row_integrity": 0.0}


def test_decimal_point_is_never_ignored():
    bad = [T[0], T[1], ["B", "25", "20"], T[3]]
    assert score_table(T, 1, [bad])["association"] == 5 / 6


def test_vertically_merged_value_counts_once():
    truth = [["G", "Sub", "P"], ["Age", "Young", "0.04"], ["Age", "Old", "0.04"], ["M", "M0", "0.02"]]
    got = [["G", "Sub", "P"], ["Age", "Young", "0.04"], ["", "Old", ""], ["M", "M0", "0.02"]]
    assert score_table(truth, 1, [got])["association"] == 1.0
