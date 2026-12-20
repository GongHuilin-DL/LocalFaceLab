from pydantic import BaseModel
from datetime import datetime


class QualityOut(BaseModel):
    det_score: float
    interocular_px: float
    sharpness: float
    brightness: float
    contrast: float
    yaw_ratio: float
    roll_deg: float
    score: float
    warnings: list[str]


class FaceOut(BaseModel):
    face_id: str
    bbox: list[float]
    landmarks5: list[list[float]]
    quality: QualityOut


class DetectResponse(BaseModel):
    request_id: str
    width: int
    height: int
    model_id: str
    faces: list[FaceOut]


class VerifyResponse(BaseModel):
    request_id: str
    matched: bool | None = None
    similarity: float | None = None
    threshold: float | None = None
    error: str | None = None


class EmbedResponse(BaseModel):
    request_id: str
    model_id: str
    embedding_dim: int
    embedding_preview: list[float]
    quality: QualityOut | None = None


class IdentityOut(BaseModel):
    id: str
    display_name: str
    external_id: str | None = None
    status: str
    notes: str | None = None
    sample_count: int = 0
    created_at: datetime | None = None


class SampleOut(BaseModel):
    id: str
    identity_id: str | None = None
    source_type: str
    source_ref: str | None = None
    det_score: float = 0.0
    quality_score: float = 0.0
    width: int = 0
    height: int = 0
    created_at: datetime | None = None
    image_url: str | None = None
    aligned_url: str | None = None


class TaskOut(BaseModel):
    id: str
    type: str
    status: str
    progress: float = 0.0
    message: str | None = None
    result: dict | None = None
    created_at: datetime | None = None


class ModelInfoOut(BaseModel):
    id: str
    detector: str | None = None
    embedder: str | None = None
    active: bool = False
    embeddings: int = 0
    index_count: int = 0
    consistent: bool | None = None
