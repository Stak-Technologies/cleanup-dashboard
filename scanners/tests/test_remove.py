import skillrun

GOLDEN = skillrun.Path(__file__).parent / "golden"


def test_remove_gated_review_table_gives_the_same_lines(tmp_path):
    assert skillrun.remove_gated(skillrun.SKILLS, tmp_path) == (GOLDEN / "remove-before.txt").read_text()
