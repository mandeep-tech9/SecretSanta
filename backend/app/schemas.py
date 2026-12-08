from pydantic import BaseModel, EmailStr, Field
from typing import Optional

class RegisterIn(BaseModel):
    employee_code: str = Field(min_length=2, max_length=40)
    email: EmailStr
    gift_preference: str = Field(default="Surprise me", max_length=100)
    notes: str = Field(default="", max_length=500)

class EmployeeIn(BaseModel):
    employee_code: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    department: str = ""
    active: bool = True

class DeadlineIn(BaseModel):
    registration_deadline: str

class OtpRequest(BaseModel):
    employee_code: str
    email: EmailStr

class OtpVerify(BaseModel):
    employee_code: str
    email: EmailStr
    code: str
