import os

from .models import User

DEFAULT_DOMAIN = os.environ.get("DEFAULT_DOMAIN", "example.com")


def normalize_email(email):
    return email.strip().lower()


def create_user(name, email):
    """Create a user record."""
    user = User(name=name, email=normalize_email(email))
    return user


def get_user(uid):
    return User(id=uid, name="", email="")
