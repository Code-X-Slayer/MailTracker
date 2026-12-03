from typing import Literal

from langchain_groq import ChatGroq
from pydantic import BaseModel, Field, SecretStr


class EmailSummary(BaseModel):
    subject: str
    sender_name: str | None = None
    sender_email: str | None = None
    received_at: str
    summary: str
    category: Literal[
        "Jobs and Internships",
        "Interviews and Assessments",
        "Applications and Submissions",
        "Newsletters and Updates",
        "Promotions and Offers",
        "Other",
    ]
    important_details: list[str] = Field(default_factory=list)
    organization: str | None = None
    important_dates: list[str] = Field(default_factory=list)


def create_llm(model_name: str, api_key: str) -> ChatGroq:
    return ChatGroq(model=model_name, api_key=SecretStr(api_key), temperature=0)
