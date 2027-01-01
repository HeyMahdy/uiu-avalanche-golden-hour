"""A database from an earlier version must go on working, with its records."""

import pytest
from sqlalchemy import text

from app.config import Settings
from app.db import create_tables


async def test_new_optional_columns_are_added_to_an_existing_table(sessions):
    engine = sessions.kw["bind"]
    async with engine.begin() as connection:
        await connection.execute(text("ALTER TABLE freezes DROP COLUMN renewed_at"))

    await create_tables(engine)
    await create_tables(engine)

    async with engine.connect() as connection:
        assert (await connection.execute(text("SELECT renewed_at FROM freezes"))).all() == []


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_the_address_of_a_hosting_provider_works_as_it_is(scheme):
    address = f"{scheme}://user:pw@db.example:5432/name?sslmode=require&application_name=x"
    settings = Settings(city_url="http://city", city_key="key", database_url=address)
    wanted = "postgresql+asyncpg://user:pw@db.example:5432/name?ssl=require&application_name=x"
    assert settings.async_database_url == wanted
