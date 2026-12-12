from sqlalchemy import inspect, text
from src.config.database import Base, engine
from src import models

# 既有部署增量补列（create_all 不会改已存在的表）。
_ADDED_COLUMNS = {
    'datasets': [
        ('origin', "VARCHAR(20) NOT NULL DEFAULT 'manual'"),
        ('intake_status', "VARCHAR(24) NOT NULL DEFAULT 'ready'"),
        ('handover_id', 'VARCHAR(120)'),
    ],
}


def _add_missing_columns():
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {col['name'] for col in inspector.get_columns(table)}
            for name, ddl in columns:
                if name not in present:
                    conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl}'))


def migrate():
    Base.metadata.create_all(engine)
    _add_missing_columns()


if __name__ == '__main__':
    migrate()
