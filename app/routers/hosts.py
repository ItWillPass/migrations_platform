from typing import List

from fastapi import APIRouter, Depends, HTTPException, status, Path
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db_session
from app.db.models import Host, Service, Migration, MigrationStep
from app.schemas.hosts import HostCreate, HostRead, HostUpdate

router = APIRouter(prefix="/hosts", tags=["hosts"])


@router.post("", response_model=HostRead, status_code=status.HTTP_201_CREATED)
async def create_host(
    host_in: HostCreate,
    db: AsyncSession = Depends(get_db_session),
):
    host = Host(
        name=host_in.name,
        address=host_in.address,
        ssh_port=host_in.ssh_port,
        ssh_user=host_in.ssh_user,
        ssh_auth_type=host_in.ssh_auth_type,
        ssh_password=host_in.ssh_password,
        ssh_key_path=host_in.ssh_key_path,
        role=host_in.role,
    )
    db.add(host)
    await db.commit()
    await db.refresh(host)
    return host


@router.get("", response_model=List[HostRead])
async def list_hosts(
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Host))
    hosts = result.scalars().all()
    return hosts


@router.get("/{host_id}", response_model=HostRead)
async def get_host(
    host_id: int = Path(...),
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Host).where(Host.id == host_id))
    host = result.scalar_one_or_none()
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")
    return host


@router.patch("/{host_id}", response_model=HostRead)
async def update_host(
    host_id: int,
    host_in: HostUpdate,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Host).where(Host.id == host_id))
    host = result.scalar_one_or_none()
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")

    data = host_in.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(host, field, value)

    await db.commit()
    await db.refresh(host)
    return host


@router.delete("/{host_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_host(
    host_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    # 1. Ищем сам хост
    result = await db.execute(select(Host).where(Host.id == host_id))
    host = result.scalar_one_or_none()
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")

    # 2. Находим сервисы на этом хосте
    svc_result = await db.execute(select(Service).where(Service.host_id == host_id))
    services = svc_result.scalars().all()
    service_ids = [s.id for s in services]

    if service_ids:
        # 3. Находим миграции по этим сервисам
        mig_result = await db.execute(
            select(Migration).where(Migration.service_id_source.in_(service_ids))
        )
        migrations = mig_result.scalars().all()
        migration_ids = [m.id for m in migrations]

        if migration_ids:
            # 3.1. Удаляем шаги миграций
            await db.execute(
                MigrationStep.__table__.delete().where(
                    MigrationStep.migration_id.in_(migration_ids)
                )
            )
            # 3.2. Удаляем сами миграции
            await db.execute(
                Migration.__table__.delete().where(
                    Migration.id.in_(migration_ids)
                )
            )

        # 4. Удаляем сервисы
        await db.execute(
            Service.__table__.delete().where(Service.id.in_(service_ids))
        )

    # 5. Удаляем хост
    await db.delete(host)
    await db.commit()
    return
