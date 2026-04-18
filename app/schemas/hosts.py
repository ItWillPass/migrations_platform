from typing import Optional
from pydantic import BaseModel, Field, IPvAnyAddress


class HostBase(BaseModel):
    name: str = Field(..., min_length=1)
    address: str
    ssh_port: int = 22
    ssh_user: str
    ssh_auth_type: str
    role: str


class HostCreate(HostBase):
    ssh_password: Optional[str] = None
    ssh_key_path: Optional[str] = None

class HostUpdate(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    ssh_port: Optional[int] = None
    ssh_user: Optional[str] = None
    ssh_auth_type: Optional[str] = None
    ssh_password: Optional[str] = None
    ssh_key_path: Optional[str] = None
    role: Optional[str] = None

class HostRead(HostBase):
    id: int

    class Config:
        orm_mode = True
