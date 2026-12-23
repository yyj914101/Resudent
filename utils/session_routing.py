import os

from flask import session

from models import db, User


def active_session_landing():
    user_id = session.get('user_id')
    if not user_id:
        return None

    user = db.session.get(User, user_id)
    if not user or not getattr(user, 'is_active', False):
        session.clear()
        return None

    if (
        os.environ.get('SHUCUN_DISABLE_PASSWORD_CHANGE') != '1'
        and getattr(user, 'must_change_password', False)
    ):
        return 'auth.change_password'
    return 'dashboard.index'
