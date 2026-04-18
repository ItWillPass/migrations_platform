from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.session import get_db_session
from app.db.models import Migration, MigrationStep, Service
from app.schemas.migrations import MigrationCreate, MigrationRead
from app.services_layer.nginx_workflow import (
    run_nginx_detect_step,
    run_nginx_prepare_step,
    run_nginx_validate_step,
    run_nginx_cutover_step,
)
from app.services_layer.postgres_workflow import (
    run_postgres_detect_step,
    run_postgres_prepare_primary_step,
    run_postgres_prepare_replica_step,
    run_postgres_basebackup_step,
    run_postgres_start_replication_step,
    run_postgres_validate_replica_step,
    run_postgres_cutover_step,
)
from app.services_layer.migration_cleanup import delete_migration_with_container

router = APIRouter(prefix="/migrations", tags=["migrations"])


@router.post("", response_model=MigrationRead, status_code=status.HTTP_201_CREATED)
async def create_migration(
    migration_in: MigrationCreate,
    db: AsyncSession = Depends(get_db_session),
):
    # Проверяем, что source service существует
    result = await db.execute(
        select(Service).where(Service.id == migration_in.service_id_source)
    )
    source = result.scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404, detail="Исходный сервис не найден")

    # Создаём заготовку миграции
    migration = Migration(
        type=migration_in.type,
        service_id_source=migration_in.service_id_source,
        service_id_target=migration_in.service_id_target,
        status="planned",
        description=migration_in.description,
    )
    db.add(migration)
    await db.flush()  # чтобы получить migration.id без коммита

    # nginx blue-green локальный
    if migration_in.type == "nginx_blue_green_local":
        if source.type != "nginx":
            raise HTTPException(
                status_code=400,
                detail="nginx_blue_green_local может быть создан только для nginx service",
            )

        steps = [
            ("detect", 1),
            ("prepare", 2),
            ("validate", 3),
            ("cutover", 4),
            ("cleanup", 5),
        ]
        for name, order in steps:
            step = MigrationStep(
                migration_id=migration.id,
                name=name,
                step_order=order,
                status="pending",
            )
            db.add(step)

    # Postgres replication
    elif migration_in.type == "postgres_replication":
        if source.type != "postgres":
            raise HTTPException(
                status_code=400,
                detail="postgres_replication может быть создан только для postgres service",
            )

        steps = [
            ("detect", 1),
            ("prepare_primary", 2),
            ("prepare_replica", 3),
            ("basebackup", 4),
            ("start_replication", 5),
            ("validate_replica", 6),
            ("cutover", 7),
            ("cleanup", 8),
        ]
        for name, order in steps:
            step = MigrationStep(
                migration_id=migration.id,
                name=name,
                step_order=order,
                status="pending",
            )
            db.add(step)

    else:
        raise HTTPException(status_code=400, detail="Неподдерживаемый тип миграции")

    await db.commit()

    # Перечитываем миграцию с предзагруженными steps
    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration.id)
    )
    migration = result.scalar_one()
    return migration


@router.get("", response_model=List[MigrationRead])
async def list_migrations(
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .order_by(Migration.id)
    )
    migrations = result.scalars().unique().all()
    return migrations


@router.get("/{migration_id}", response_model=MigrationRead)
async def get_migration(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration


@router.post("/{migration_id}/run_detect", status_code=status.HTTP_202_ACCEPTED)
async def run_detect(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    # Определяем тип миграции
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type == "nginx_blue_green_local":
        await run_nginx_detect_step(db, migration_id)
    elif migration.type == "postgres_replication":
        await run_postgres_detect_step(db, migration_id)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый тип миграции для обнаружения: {migration.type}",
        )

    # Перечитываем миграцию с предзагруженными steps
    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration


@router.post("/{migration_id}/run_prepare", status_code=status.HTTP_202_ACCEPTED)
async def run_prepare(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type == "nginx_blue_green_local":
        await run_nginx_prepare_step(db, migration_id)
    elif migration.type == "postgres_replication":
        await run_postgres_prepare_primary_step(db, migration_id)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый тип миграции для prepare: {migration.type}",
        )

    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration

@router.post("/{migration_id}/run_prepare_replica", status_code=status.HTTP_202_ACCEPTED)
async def run_prepare_replica(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type != "postgres_replication":
        raise HTTPException(
            status_code=400,
            detail=f"run_prepare_replica поддерживает только postgres_replication, получен из {migration.type}",
        )

    await run_postgres_prepare_replica_step(db, migration_id)

    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration

@router.post("/{migration_id}/run_basebackup", status_code=status.HTTP_202_ACCEPTED)
async def run_basebackup(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type != "postgres_replication":
        raise HTTPException(
            status_code=400,
            detail=f"run_basebackup поддерживает только postgres_replication, получен из {migration.type}",
        )

    await run_postgres_basebackup_step(db, migration_id)

    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration

@router.post("/{migration_id}/run_start_replication", status_code=status.HTTP_202_ACCEPTED)
async def run_start_replication(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Migration | None = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type != "postgres_replication":
        raise HTTPException(
            status_code=400,
            detail=f"run_start_replication поддерживает только postgres_replication, получен из {migration.type}",
        )

    await run_postgres_start_replication_step(db, migration_id)

    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration



@router.post("/{migration_id}/run_validate", status_code=status.HTTP_202_ACCEPTED)
async def run_validate(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type == "nginx_blue_green_local":
        # здесь оставь твой старый nginx-validate-шаг
        await run_nginx_validate_step(db, migration_id)
    elif migration.type == "postgres_replication":
        await run_postgres_validate_replica_step(db, migration_id)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый тип миграции для validate: {migration.type}",
        )

    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration


@router.post("/{migration_id}/run_cutover", status_code=status.HTTP_202_ACCEPTED)
async def run_cutover(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")

    if migration.type == "nginx_blue_green_local":
        await run_nginx_cutover_step(db, migration_id)
    elif migration.type == "postgres_replication":
        await run_postgres_cutover_step(db, migration_id)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый тип миграции для cutover: {migration.type}",
        )

    result = await db.execute(
        select(Migration)
        .options(selectinload(Migration.steps))
        .where(Migration.id == migration_id)
    )
    migration = result.scalar_one_or_none()
    if migration is None:
        raise HTTPException(status_code=404, detail="Миграция не найдена")
    return migration


@router.delete("/{migration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_migration(
    migration_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await delete_migration_with_container(db, migration_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Миграция не найдена",
        )
    return
