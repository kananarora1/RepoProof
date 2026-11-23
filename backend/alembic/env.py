from sqlalchemy import create_engine, pool

from alembic import context
from app.core.config import Settings
from app.db.models import Base

target_metadata = Base.metadata
url = Settings().database_url.get_secret_value()
version_schema = context.config.attributes.get("version_table_schema")

if context.is_offline_mode():
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        version_table_schema=version_schema,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=version_schema,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()
