import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from tests.helpers import make_settings

API_ROOT = Path(__file__).resolve().parents[2]


async def _current_revision(settings: Settings) -> str | None:
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT version_num FROM alembic_version"))
            version: str | None = result.scalar_one_or_none()
            return version
    finally:
        await engine.dispose()


# Обычный (не async) тест: env.py Alembic сам запускает asyncio.run, а внутри
# работающего event loop это невозможно.
def test_upgrade_downgrade_upgrade(tmp_path: Path) -> None:
    with PostgresContainer(
        "postgres:16.6-alpine", username="forsunki", password="test-pg", dbname="forsunki"
    ) as pg:
        settings = make_settings(
            tmp_path,
            postgres_host=pg.get_container_host_ip(),
            postgres_port=int(pg.get_exposed_port(5432)),
        )
        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.attributes["settings"] = settings

        # Ожидаемая версия берётся из самих скриптов миграций: тест не нужно править при каждой новой миграции.
        head = ScriptDirectory.from_config(cfg).get_current_head()
        command.upgrade(cfg, "head")
        assert asyncio.run(_current_revision(settings)) == head
        # Модели и миграции не расходятся: autogenerate не находит отличий.
        command.check(cfg)

        command.downgrade(cfg, "base")
        # После отката до base таблица версий остаётся, но пустая.
        assert asyncio.run(_current_revision(settings)) is None

        command.upgrade(cfg, "head")  # повторное применение после отката
        assert asyncio.run(_current_revision(settings)) == head


async def _run(
    settings: Settings, sql: str, params: dict[str, object] | None = None
) -> list[tuple[object, ...]]:
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return [tuple(row) for row in result] if result.returns_rows else []
    finally:
        await engine.dispose()


def test_existing_image_keys_move_to_injector_images_and_back(tmp_path: Path) -> None:
    """Миграция 0014: image_key каждого товара становится изображением с позицией 0, откат возвращает главное."""
    with PostgresContainer(
        "postgres:16.6-alpine", username="forsunki", password="test-pg", dbname="forsunki"
    ) as pg:
        settings = make_settings(
            tmp_path,
            postgres_host=pg.get_container_host_ip(),
            postgres_port=int(pg.get_exposed_port(5432)),
        )
        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.attributes["settings"] = settings

        command.upgrade(cfg, "0013")
        # asyncpg выполняет за раз одну команду: вставки разнесены.
        asyncio.run(
            _run(
                settings, "INSERT INTO manufacturers (id, name, slug) VALUES (1, 'Bosch', 'bosch')"
            )
        )
        insert = (
            "INSERT INTO injectors (id, oem_number, oem_normalized, title, description, manufacturer_id, "
            "type, condition, price_kopecks, stock, image_key, is_active) "
            "VALUES (:id, :oem, :norm, :title, '', 1, 'common_rail', 'new', 100, 1, :key, true)"
        )
        for params in (
            {
                "id": 1,
                "oem": "0 445 110 181",
                "norm": "0445110181",
                "title": "С картинкой",
                "key": "injectors/1/old.png",
            },
            {
                "id": 2,
                "oem": "0 445 110 182",
                "norm": "0445110182",
                "title": "Без картинки",
                "key": None,
            },
        ):
            asyncio.run(_run(settings, insert, params))

        command.upgrade(cfg, "0014")
        rows = asyncio.run(
            _run(
                settings, "SELECT injector_id, image_key, position FROM injector_images ORDER BY id"
            )
        )
        assert rows == [(1, "injectors/1/old.png", 0)]  # у товара без картинки строки нет
        columns = asyncio.run(
            _run(
                settings,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'injectors' AND column_name = 'image_key'",
            )
        )
        assert columns == []  # колонка удалена: единственный источник правды это injector_images

        # Добавим второе изображение: при откате в колонку попадёт главное (с наименьшей позицией).
        asyncio.run(
            _run(
                settings,
                "INSERT INTO injector_images (injector_id, image_key, position) "
                "VALUES (1, 'injectors/1/second.png', 1)",
            )
        )
        command.downgrade(cfg, "0013")
        restored = asyncio.run(_run(settings, "SELECT id, image_key FROM injectors ORDER BY id"))
        assert restored == [(1, "injectors/1/old.png"), (2, None)]


def test_types_and_actuators_move_to_dictionaries_and_back(tmp_path: Path) -> None:
    """Миграция 0021: enum типа и привода становятся справочниками, данные товаров переносятся и откатываются."""
    with PostgresContainer(
        "postgres:16.6-alpine", username="forsunki", password="test-pg", dbname="forsunki"
    ) as pg:
        settings = make_settings(
            tmp_path,
            postgres_host=pg.get_container_host_ip(),
            postgres_port=int(pg.get_exposed_port(5432)),
        )
        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.attributes["settings"] = settings

        command.upgrade(cfg, "0020")
        asyncio.run(
            _run(
                settings, "INSERT INTO manufacturers (id, name, slug) VALUES (1, 'Bosch', 'bosch')"
            )
        )
        insert = (
            "INSERT INTO injectors (id, oem_number, oem_normalized, title, description, "
            "manufacturer_id, type, condition, price_kopecks, stock, actuator, is_active) "
            "VALUES (:id, :oem, :oem, 'T', '', 1, CAST(:type AS injector_type), 'new', 100, 1, "
            "CAST(:actuator AS injector_actuator), true)"
        )
        asyncio.run(
            _run(
                settings,
                insert,
                {"id": 1, "oem": "A1", "type": "common_rail", "actuator": "piezo"},
            )
        )
        asyncio.run(
            _run(
                settings,
                insert,
                {"id": 2, "oem": "A2", "type": "pump_injector", "actuator": None},
            )
        )

        command.upgrade(cfg, "0021")
        rows = asyncio.run(
            _run(
                settings,
                "SELECT i.id, t.slug, a.slug FROM injectors i "
                "JOIN injector_types t ON t.id = i.type_id "
                "LEFT JOIN injector_actuators a ON a.id = i.actuator_id ORDER BY i.id",
            )
        )
        assert rows == [(1, "common_rail", "piezo"), (2, "pump_injector", None)]
        old_columns = asyncio.run(
            _run(
                settings,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'injectors' AND column_name IN ('type', 'actuator')",
            )
        )
        assert old_columns == []  # прежние колонки с enum удалены

        # Администратор добавил значения вне исходного набора: при откате тип заменяется, привод очищается.
        asyncio.run(
            _run(
                settings,
                "INSERT INTO injector_types (name, slug, position) VALUES ('Свой', 'own', 9)",
            )
        )
        asyncio.run(
            _run(
                settings,
                "INSERT INTO injector_actuators (name, slug, position) VALUES ('Свой', 'own', 9)",
            )
        )
        asyncio.run(
            _run(
                settings,
                "UPDATE injectors SET type_id = (SELECT id FROM injector_types WHERE slug = 'own'), "
                "actuator_id = (SELECT id FROM injector_actuators WHERE slug = 'own') WHERE id = 1",
            )
        )
        command.downgrade(cfg, "0020")
        restored = asyncio.run(
            _run(settings, "SELECT id, type::text, actuator::text FROM injectors ORDER BY id")
        )
        assert restored == [(1, "common_rail", None), (2, "pump_injector", None)]


def test_product_classes_migration_moves_data_and_blocks_unsafe_downgrade(tmp_path: Path) -> None:
    """Миграция 0022: всё существующее переходит в класс «Форсунки»; откат невозможен при нескольких классах."""
    with PostgresContainer(
        "postgres:16.6-alpine", username="forsunki", password="test-pg", dbname="forsunki"
    ) as pg:
        settings = make_settings(
            tmp_path,
            postgres_host=pg.get_container_host_ip(),
            postgres_port=int(pg.get_exposed_port(5432)),
        )
        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.attributes["settings"] = settings

        command.upgrade(cfg, "0021")
        asyncio.run(
            _run(
                settings, "INSERT INTO manufacturers (id, name, slug) VALUES (1, 'Bosch', 'bosch')"
            )
        )
        asyncio.run(
            _run(
                settings,
                "INSERT INTO injectors (id, oem_number, oem_normalized, title, description, "
                "manufacturer_id, type_id, condition, price_kopecks, stock, is_active) "
                "VALUES (1, 'A1', 'A1', 'T', '', 1, 1, 'new', 100, 1, true)",
            )
        )

        command.upgrade(cfg, "0022")
        classes = asyncio.run(_run(settings, "SELECT id, name, slug FROM product_classes"))
        assert classes == [(1, "Форсунки", "injectors")]
        owners = asyncio.run(
            _run(
                settings,
                "SELECT (SELECT class_id FROM injectors WHERE id = 1), "
                "(SELECT count(*) FROM injector_types WHERE class_id = 1), "
                "(SELECT count(*) FROM injector_actuators WHERE class_id = 1), "
                "(SELECT count(*) FROM class_manufacturers WHERE class_id = 1 AND manufacturer_id = 1)",
            )
        )
        assert owners == [(1, 2, 2, 1)]

        # Название типа теперь уникально в пределах класса: во втором классе можно такое же.
        asyncio.run(
            _run(
                settings,
                "INSERT INTO product_classes (name, slug, position) VALUES ('ТНВД', 'tnvd', 1)",
            )
        )
        asyncio.run(
            _run(
                settings,
                "INSERT INTO injector_types (class_id, name, slug, position) "
                "VALUES (2, 'Common Rail', 'common_rail', 0)",
            )
        )
        with pytest.raises(RuntimeError, match="больше одного класса"):
            command.downgrade(cfg, "0021")

        asyncio.run(_run(settings, "DELETE FROM injector_types WHERE class_id = 2"))
        asyncio.run(_run(settings, "DELETE FROM product_classes WHERE id = 2"))
        command.downgrade(cfg, "0021")
        columns = asyncio.run(
            _run(
                settings,
                "SELECT table_name FROM information_schema.columns "
                "WHERE column_name = 'class_id' AND table_name IN ('injectors', 'injector_types')",
            )
        )
        assert columns == []


def test_analogs_migration_keeps_products_and_enforces_pair_order(tmp_path: Path) -> None:
    """Миграция 0023: товары сохраняются как оригиналы, пара хранится один раз (меньший id первым)."""
    with PostgresContainer(
        "postgres:16.6-alpine", username="forsunki", password="test-pg", dbname="forsunki"
    ) as pg:
        settings = make_settings(
            tmp_path,
            postgres_host=pg.get_container_host_ip(),
            postgres_port=int(pg.get_exposed_port(5432)),
        )
        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.attributes["settings"] = settings

        command.upgrade(cfg, "0022")
        asyncio.run(
            _run(
                settings, "INSERT INTO manufacturers (id, name, slug) VALUES (1, 'Bosch', 'bosch')"
            )
        )
        insert = (
            "INSERT INTO injectors (id, oem_number, oem_normalized, title, description, "
            "manufacturer_id, class_id, type_id, condition, price_kopecks, stock, is_active) "
            "VALUES (:id, :oem, :oem, 'T', '', 1, 1, 1, 'new', 100, 1, true)"
        )
        asyncio.run(_run(settings, insert, {"id": 1, "oem": "A1"}))
        asyncio.run(_run(settings, insert, {"id": 2, "oem": "A2"}))

        command.upgrade(cfg, "0023")
        flags = asyncio.run(_run(settings, "SELECT id, is_analog FROM injectors ORDER BY id"))
        assert flags == [(1, False), (2, False)]  # существующие товары остаются оригиналами

        asyncio.run(_run(settings, "INSERT INTO injector_analogs VALUES (1, 2)"))
        with pytest.raises(Exception, match="analog_pair_ordered"):
            asyncio.run(_run(settings, "INSERT INTO injector_analogs VALUES (2, 1)"))

        command.downgrade(cfg, "0022")
        tables = asyncio.run(
            _run(
                settings,
                "SELECT table_name FROM information_schema.tables WHERE table_name = 'injector_analogs'",
            )
        )
        assert tables == []
