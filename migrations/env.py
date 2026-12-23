from alembic import context

from twiggy import models  # noqa: F401
from twiggy.db import Base, engine, settings

if context.is_offline_mode():
    context.configure(url=settings.sqlalchemy_url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
