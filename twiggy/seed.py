import json
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from .db import Session
from .models import Dish, Restaurant

DATASET = Path(__file__).resolve().parents[1] / "dataset"


def seed():
    with Session.begin() as db:
        for name, model in (("restaurants", Restaurant), ("dishes", Dish)):
            rows = json.loads((DATASET / f"{name}.json").read_text(encoding="utf-8"))
            for start in range(0, len(rows), 250):
                statement = insert(model).values(rows[start : start + 250])
                db.execute(
                    statement.on_conflict_do_update(
                        index_elements=[model.id],
                        set_={
                            column.name: statement.excluded[column.name]
                            for column in model.__table__.columns
                            if column.name != "id"
                        },
                    )
                )
            print(f"Seeded {len(rows)} {name}")


if __name__ == "__main__":
    seed()
