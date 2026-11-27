from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from beacon import config

# A connection pool: keeps a few connections open and reuses them.
# pool_pre_ping tests a connection before use, so a database restart doesn't
# leave the app holding dead connections.
engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)
