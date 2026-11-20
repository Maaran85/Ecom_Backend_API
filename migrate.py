"""
Create missing tables and add missing columns for the SQLAlchemy models.

IMPORTANT:
- The database connection comes from core.database, which should load the
  database settings from the application's .env/configuration.
- This script only adds missing tables and missing columns. It does not alter
  existing column types, constraints, indexes, or remove columns.
- Review and back up the production database before running this script.
- Adding a NOT NULL column without a server default is refused when the table
  already contains rows, to avoid breaking existing data.
"""

import asyncio

from sqlalchemy import inspect, text
from sqlalchemy.schema import CreateColumn

from core.database import engine, Base
import models  # noqa: F401 - register all models with Base.metadata


def quote_identifier(conn, identifier: str) -> str:
    """Quote a database identifier using the active dialect."""
    return conn.dialect.identifier_preparer.quote(identifier)


def get_existing_tables(sync_conn):
    return set(inspect(sync_conn).get_table_names())


def add_missing_columns(sync_conn):
    inspector = inspect(sync_conn)
    existing_tables = set(inspector.get_table_names())
    dialect = sync_conn.dialect

    for table in Base.metadata.sorted_tables:
        # New tables are created by create_all below; no need to inspect columns.
        if table.name not in existing_tables:
            continue

        schema = table.schema
        existing_columns = {
            column["name"]
            for column in inspector.get_columns(table.name, schema=schema)
        }

        for column in table.columns:
            if column.name in existing_columns:
                continue

            # Adding a NOT NULL column to a populated table without a server
            # default will fail. Stop and require an explicit data/backfill plan.
            if not column.nullable and column.server_default is None:
                qualified_table = (
                    f"{quote_identifier(sync_conn, schema)}."
                    if schema
                    else ""
                ) + quote_identifier(sync_conn, table.name)

                row_count = sync_conn.execute(
                    text(f"SELECT COUNT(*) FROM {qualified_table}")
                ).scalar_one()

                if row_count > 0:
                    raise RuntimeError(
                        f"Refusing to add NOT NULL column "
                        f"'{table.name}.{column.name}' to a populated table "
                        "without a server default. Add a default or backfill "
                        "existing rows explicitly, then rerun."
                    )

            qualified_table = (
                f"{quote_identifier(sync_conn, schema)}."
                if schema
                else ""
            ) + quote_identifier(sync_conn, table.name)

            # Compile the column definition for the current database dialect.
            column_sql = str(
                CreateColumn(column).compile(dialect=dialect)
            )
            statement = (
                f"ALTER TABLE {qualified_table} "
                f"ADD COLUMN {column_sql}"
            )

            print(f"Adding column: {table.name}.{column.name}")
            sync_conn.execute(text(statement))

            # Refresh inspector metadata so subsequent checks see the new column.
            inspector.clear_cache()


async def create_and_update_schema():
    print("Starting schema sync...")
    print(f"Target database: {engine.url.database}")

    try:
        async with engine.begin() as conn:
            # First create any entirely missing tables.
            await conn.run_sync(Base.metadata.create_all)

            # Then add columns missing from tables that already existed.
            await conn.run_sync(add_missing_columns)

        print("Schema sync completed successfully.")
        print("Created missing tables and added eligible missing columns.")
    except Exception as exc:
        print(f"Schema sync failed: {exc}")
        raise
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(create_and_update_schema())
