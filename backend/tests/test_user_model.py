from sqlalchemy import CheckConstraint, UniqueConstraint

from app.models import Base, User


def test_user_model_registered() -> None:
    assert User.__tablename__ == "users"
    assert "users" in Base.metadata.tables


def test_user_columns() -> None:
    columns = User.__table__.columns

    expected = {
        "id",
        "username",
        "password_hash",
        "role",
        "is_active",
        "created_at",
        "updated_at",
    }

    assert set(columns.keys()) == expected
    assert columns["id"].primary_key
    assert not columns["password_hash"].nullable


def test_user_constraints() -> None:
    constraints = User.__table__.constraints

    assert any(
        isinstance(constraint, UniqueConstraint)
        and {column.name for column in constraint.columns} == {"username"}
        for constraint in constraints
    )

    checks = [
        str(constraint.sqltext)
        for constraint in constraints
        if isinstance(constraint, CheckConstraint)
    ]

    assert any("role IN" in check for check in checks)
    assert any("lower(username)" in check for check in checks)
