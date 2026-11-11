from evaluate import role_gate_pass


CASE = {"expected_role_family": "backend_engineer", "allowed_role_families": ["backend_engineer", "software_engineer"]}


def test_related_role_is_valid_when_profile_and_labels_allow_it():
    assert role_gate_pass(CASE, {"role_families": ["backend_engineer", "software_engineer"]},
        [{"role_families": ["backend_engineer"]}, {"role_families": ["software_engineer"]}, {"role_families": ["generic"]}])


def test_unrelated_role_is_rejected_even_if_profile_contains_it():
    assert not role_gate_pass(CASE, {"role_families": ["backend_engineer", "nurse"]}, [{"role_families": ["nurse"]}])


def test_core_role_must_still_be_in_profile():
    assert not role_gate_pass(CASE, {"role_families": ["software_engineer"]}, [{"role_families": ["software_engineer"]}])


def test_question_must_pass_the_actual_profile_gate():
    assert not role_gate_pass(CASE, {"role_families": ["backend_engineer"]}, [{"role_families": ["software_engineer"]}])
