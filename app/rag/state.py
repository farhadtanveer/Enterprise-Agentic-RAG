from typing import List, Literal, Optional
from typing_extensions import TypedDict
from pydantic import BaseModel, Field
from langchain_core.documents import Document

from app.services.access import AccessContext

class RouteDecision(BaseModel):
    route: Literal["kb", "direct"] = Field(description="kb for IT/support questions; direct for greetings/simple chat")

class EvidenceGrade(BaseModel):
    grade: Literal["good", "weak"] = Field(description="Whether evidence is sufficient to answer")

class AgentState(TypedDict):
    question: str
    current_query: str
    kb_docs: List[Document]
    web_results: str
    kb_grade: str
    web_grade: str
    answer: str
    source_used: str
    retry_count: int
    trace: List[str]
    citations: List[dict]
    # P5 (§2.3, DECISION #3): the backend-agnostic identity seam — who is
    # asking. AccessContext(user=<id>) for authenticated chat, ORG_ONLY
    # (user=None) for the legacy path; built server-side from the session
    # (§A7), the client sends nothing. retrieve_kb passes it to the
    # retriever as-is; the audiences it resolves to are derived at search
    # time (the Pinecone adapter's own short session / pgvector's SQL), so
    # a revoke applies to the very next search. Nothing Pinecone-shaped
    # (no $in dict) crosses the graph.
    access_context: Optional[AccessContext]