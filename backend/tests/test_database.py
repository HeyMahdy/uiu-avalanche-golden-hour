"""A database from an earlier version must go on working, with its records."""

from sqlalchemy import text

from app.db import create_tables


async def test_new_optional_columns_are_added_to_an_existing_table(sessions):
    engine = sessions.kw["bind"]
    async with engine.begin() as connection:
        await connection.execute(text("ALTER TABLE freezes DROP COLUMN renewed_at"))

    await create_tables(engine)
    await create_tables(engine)

    async with engine.connect() as connection:
        assert (await connection.execute(text("SELECT renewed_at FROM freezes"))).all() == []
