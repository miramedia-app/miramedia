"""OAuth account ORM metadata invariants."""

from __future__ import annotations

import uuid

from sqlalchemy import UniqueConstraint
from sqlalchemy.orm import Session, make_transient_to_detached

# The mapper registry needs the related models before it can build a user.
import miramedia.movies.models
import miramedia.shows.models  # noqa: F401
from miramedia.auth.db import OAuthAccount, User

_UNIQUE_INDEX_NAME = "uq_oauth_account_oauth_name_account_id"
_USER_ID_INDEX_NAME = "ix_oauth_account_user_id"


def test_oauth_account_declares_named_provider_account_unique_index() -> None:
    table = OAuthAccount.__table__
    unique_indexes = [ix for ix in table.indexes if ix.unique]
    composite_unique = [
        ix
        for ix in unique_indexes
        if [column.name for column in ix.columns] == ["oauth_name", "account_id"]
    ]

    assert len(composite_unique) == 1
    index = composite_unique[0]
    assert index.name == _UNIQUE_INDEX_NAME
    assert [column.name for column in index.columns] == ["oauth_name", "account_id"]

    user_id_indexes = [
        ix
        for ix in table.indexes
        if not ix.unique and [column.name for column in ix.columns] == ["user_id"]
    ]
    assert len(user_id_indexes) == 1
    user_index = user_id_indexes[0]
    assert user_index.name == _USER_ID_INDEX_NAME

    assert not any(
        isinstance(constraint, UniqueConstraint)
        and [column.name for column in constraint.columns]
        == ["oauth_name", "account_id"]
        for constraint in table.constraints
    )


def test_deleting_a_user_deletes_its_provider_accounts() -> None:
    user_id = uuid.uuid4()
    account = OAuthAccount(id=uuid.uuid4(), user_id=user_id)
    user = User(id=user_id, oauth_accounts=[account])
    make_transient_to_detached(user)
    make_transient_to_detached(account)

    with Session() as session:
        session.add(user)
        session.delete(user)

        # An account that is not deleted here gets user_id = NULL at the flush.
        assert set(session.deleted) == {user, account}
