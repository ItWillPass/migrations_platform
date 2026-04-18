# app/services_layer/migration_cleanup.py
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models import Migration, MigrationStep, Service, Host
from app.services_layer.ssh_executor import SSHExecutor
from app.services_layer.nginx_workflow import GREEN_CONTAINER_NAME_TEMPLATE

async def delete_migration_with_container(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    result = await db.execute(
        select(Service).where(Service.id == migration.service_id_source)
    )
    service: Optional[Service] = result.scalar_one_or_none()

    # если сервиса уже нет – просто удаляем шаги и миграцию
    if service is None:
        await db.execute(
            MigrationStep.__table__.delete().where(
                MigrationStep.migration_id == migration_id
            )
        )
        await db.execute(
            Migration.__table__.delete().where(
                Migration.id == migration_id
            )
        )
        await db.commit()
        return

    result = await db.execute(select(Host).where(Host.id == service.host_id))
    host: Optional[Host] = result.scalar_one_or_none()

    if host is not None:
        executor = SSHExecutor(host)

        if migration.type == "nginx_blue_green_local":
            green_name = GREEN_CONTAINER_NAME_TEMPLATE.format(
                migration_id=migration.id
            )
            prod_name = f"nginx-migrator-{migration.id}-prod"

            for name in (green_name, prod_name):
                cmd = f"sudo docker rm -f {name} 2>/dev/null || true"
                try:
                    executor.run(cmd)
                except Exception:
                    pass

            unit = service.systemd_unit or "nginx.service"
            try:
                enable_cmd = f"sudo systemctl enable {unit}"
                start_cmd = f"sudo systemctl start {unit}"
                executor.run(enable_cmd)
                executor.run(start_cmd)
            except Exception:
                pass

        elif migration.type == "postgres_replication":
            replica_container = f"pg-migrator-{migration.id}-replica"
            meta = service.extra_metadata or {}
            replica_dir = meta.get("replica_data_dir") or f"/var/lib/migrator/postgres/{migration.id}/data"

            cmd_rm = f"sudo docker rm -f {replica_container} 2>/dev/null || true"
            try:
                executor.run(cmd_rm)
            except Exception:
                pass

            cmd_clean = f"sudo find {replica_dir} -mindepth 1 -maxdepth 1 -exec rm -rf {{}} + 2>/dev/null || true"
            try:
                executor.run(cmd_clean)
            except Exception:
                pass

    # удалить шаги и миграцию в БД
    await db.execute(
        MigrationStep.__table__.delete().where(
            MigrationStep.migration_id == migration_id
        )
    )
    await db.execute(
        Migration.__table__.delete().where(
            Migration.id == migration_id
        )
    )
    await db.commit()
