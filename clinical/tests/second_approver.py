"""
Mandatory two-person approval (founder decision, aligned with D-05): the person who prepared a report cannot approve it.

Fixtures that used to drive a whole report through ONE all-roles staff account now have a SEPARATE person sign it. This
helper creates that person lazily, the first time a fixture needs to approve something, so tests that never approve see
no extra user. The person is granted Approver by the organisation's Administrator through the real `assign_role` (a grant to
somebody else, which AUTH-04 allows), never by a direct table write.
"""

from __future__ import annotations

PASSWORD = "correct horse battery staple"
BASIS = "Test fixture: the separate Approver who reviews and signs what the Interpreter prepared"


def second_approver(dao, org):
    """The organisation's separate Approver session (created on first use). `org` is the fixtures' `world[tag]` mapping."""
    session = org.get("approver")
    if session is None:
        org_id = org["org_id"]
        email = f"second-approver@{org_id}.example"
        user_id = dao.create_user(org_id, email, PASSWORD)
        dao.assign_role(org["staff"], user_id, "Approver", basis=BASIS)
        session = dao.login(email, org_id, PASSWORD)
        org["approver"] = session
    return session
