"""Adding student accounts from the dashboard: bad input is refused, a new student can pay at once."""
import pytest

from src import agent, students


def test_add_student_and_pay_with_it():
    out = students.add_student({"handle": "sam_t", "name": "Sam T.", "age": 14, "balance_aed": 300})
    assert out["student"]["handle"] == "@sam_t"
    r = agent.submit_custom({"sender": "@sam_t", "recipient": "@maya_r", "amount_aed": 150, "message": "for the class trip"})
    assert r["case"]["state"] == "PENDING_GUARDIAN"          # 14 years old -> guardian rule applies


@pytest.mark.parametrize("payload,word", [
    ({"handle": "@x", "age": 15}, "Handle"),                     # too short
    ({"handle": "@Bad Name!", "age": 15}, "Handle"),             # spaces / symbols
    ({"handle": "@new_kid", "age": 7}, "Age"),                   # out of range
    ({"handle": "@new_kid", "age": "old"}, "Age"),
    ({"handle": "@new_kid", "age": 15, "balance_aed": -5}, "balance"),
    ({"handle": "@aisha_s", "age": 15}, "already exists"),       # existing student
    ({"handle": "@campus_canteen", "age": 15}, "already exists"),  # a vendor's handle can't be taken
])
def test_bad_student_input_is_refused(payload, word):
    out = students.add_student(payload)
    assert "error" in out and word in out["error"]
