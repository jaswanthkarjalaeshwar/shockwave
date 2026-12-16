from services.core.users import create_user, normalize_email


def test_create_user_normalizes_email():
    user = create_user("Ada", " ADA@EXAMPLE.COM ")
    assert user.email == "ada@example.com"


def test_normalize_email():
    assert normalize_email(" A@B.C ") == "a@b.c"
