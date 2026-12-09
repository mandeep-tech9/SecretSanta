from pydantic import BaseModel, EmailStr, Field
from typing import Any, Optional

class RegisterIn(BaseModel):
    employee_code: str = Field(default="", max_length=40)
    email: EmailStr
    gift_preference: str = Field(default="Surprise me", max_length=100)
    notes: str = Field(default="", max_length=500)
    # Either an emailed OTP code or a Sign in with Microsoft token is required.
    code: str = Field(default="", max_length=6)
    ms_token: str = Field(default="", max_length=2000)

class MicrosoftTokenIn(BaseModel):
    ms_token: str = Field(min_length=10, max_length=2000)

class EmployeeIn(BaseModel):
    employee_code: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    department: str = Field(default="", max_length=120)
    home_address: str = Field(min_length=5, max_length=500)
    active: bool = True

class EmployeeBulkIn(BaseModel):
    employees: list[dict[str, Any]] = Field(min_length=1, max_length=500)

class DeadlineIn(BaseModel):
    registration_deadline: str

class ResetIn(BaseModel):
    clear_registrations: bool = False
    registration_deadline: Optional[str] = None

class OtpRequest(BaseModel):
    employee_code: str = Field(default="", max_length=40)
    email: EmailStr

class OtpVerify(BaseModel):
    employee_code: str = Field(default="", max_length=40)
    email: EmailStr
    code: str

class RegistrationAuthIn(BaseModel):
    """Proves ownership of a registration: an emailed code or a Microsoft token."""
    employee_code: str = Field(default="", max_length=40)
    email: EmailStr
    code: str = Field(default="", max_length=6)
    ms_token: str = Field(default="", max_length=2000)

class RegistrationUpdateIn(BaseModel):
    gift_preference: str = Field(default="Surprise me", max_length=100)
    notes: str = Field(default="", max_length=500)
