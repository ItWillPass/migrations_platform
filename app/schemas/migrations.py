from typing import Optional, List
from datetime import datetime

from pydantic import BaseModel


class MigrationBase(BaseModel):
    type: str
    service_id_source: int
    service_id_target: Optional[int] = None
    description: Optional[str] = None


class MigrationCreate(MigrationBase):
    pass


class MigrationStepRead(BaseModel):
    id: int
    name: str
    step_order: int
    status: str
    log: Optional[str]
    started_at: Optional[datetime]
    finished_at: Optional[datetime]

    class Config:
        from_attributes = True


class MigrationRead(BaseModel):
    id: int
    type: str
    service_id_source: int
    service_id_target: Optional[int]
    status: str
    description: Optional[str]
    created_at: datetime
    updated_at: datetime
    steps: List[MigrationStepRead] = []

    class Config:
        from_attributes = True
