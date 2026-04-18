# app/schemas/services.py
from typing import Optional, Any, Dict

from pydantic import BaseModel


class ServiceRead(BaseModel):
    id: int
    host_id: int
    type: str
    name: str
    systemd_unit: Optional[str]
    config_path: Optional[str]
    data_path: Optional[str]
    extra_metadata: Dict[str, Any] = {}

    class Config:
        from_attributes = True  # заменяет orm_mode в pydantic v2[web:67][web:70][web:73]

class ServiceUpdate(BaseModel):
    name: Optional[str] = None
    systemd_unit: Optional[str] = None
    config_path: Optional[str] = None
    data_path: Optional[str] = None
    extra_metadata: Optional[Dict[str, Any]] = None
