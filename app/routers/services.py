# app/routers/services.py
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db_session
from app.db.models import Service
from app.schemas.services import ServiceRead, ServiceUpdate
from app.services_layer.nginx_discover import discover_nginx_service
from app.services_layer.postgres_discover import discover_postgres_service

router = APIRouter(prefix="/services", tags=["services"])


@router.post(
    "/nginx/discover/{host_id}",
    response_model=ServiceRead,
    status_code=status.HTTP_201_CREATED,
)
async def discover_nginx(
    host_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    try:
        service = await discover_nginx_service(db, host_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return service

@router.get("", response_model=List[ServiceRead])
async def list_services(
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Service))
    services = result.scalars().all()
    return services

@router.patch("/{service_id}", response_model=ServiceRead)
async def update_service(
    service_id: int,
    service_in: ServiceUpdate,
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(Service).where(Service.id == service_id))
    service = result.scalar_one_or_none()
    if service is None:
        raise HTTPException(status_code=404, detail="Сервис не найден")

    data = service_in.model_dump(exclude_unset=True)
    extra = data.pop("extra_metadata", None)
    if extra is not None:
        base = service.extra_metadata or {}
        base.update(extra)
        service.extra_metadata = base
    for field, value in data.items():
        setattr(service, field, value)

    await db.commit()
    await db.refresh(service)
    return service

@router.post(
    "/postgres/discover/{host_id}",
    response_model=ServiceRead,
    status_code=status.HTTP_201_CREATED,
)
async def discover_postgres(
    host_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    try:
        service = await discover_postgres_service(db, host_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return service
