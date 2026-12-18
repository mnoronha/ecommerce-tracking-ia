"""
Anotações na timeline — o gestor marca eventos no gráfico de linha do dashboard
("Black Friday", "mudamos o checkout", "lançamos promoção de inverno") para
explicar variações nos dados.
"""

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..database import get_supabase

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/annotations", tags=["annotations"])


def _resolve(pixel_id: str) -> Optional[str]:
    r = (get_supabase().table("clients").select("id").eq("pixel_id", pixel_id).limit(1).execute())
    return r.data[0]["id"] if (r and r.data) else None


class AnnotationBody(BaseModel):
    date:                    str                # YYYY-MM-DD
    label:                   str
    annotation_type:         str = "event"      # event | audience | budget | creative | bid | feed
    affected_campaign_ids:   list[str] = []
    affected_campaign_names: list[str] = []
    campaigns_confirmed:     bool = False


@router.get("/{pixel_id}", summary="Lista anotações da timeline")
def list_annotations(pixel_id: str, start: Optional[str] = None, end: Optional[str] = None):
    cid = _resolve(pixel_id)
    if not cid:
        raise HTTPException(404, "client not found")
    q = (get_supabase().table("timeline_annotations")
         .select("id, date, label, annotation_type, affected_campaign_ids, affected_campaign_names, campaigns_confirmed, created_at")
         .eq("client_id", cid).order("date", desc=False))
    if start:
        q = q.gte("date", start)
    if end:
        q = q.lte("date", end)
    return {"annotations": q.limit(500).execute().data or []}


@router.post("/{pixel_id}", summary="Cria uma anotação")
def create_annotation(pixel_id: str, body: AnnotationBody):
    cid = _resolve(pixel_id)
    if not cid:
        raise HTTPException(404, "client not found")
    label = (body.label or "").strip()
    date  = (body.date or "").strip()
    if not label or not date:
        raise HTTPException(400, "date e label são obrigatórios")
    res = (get_supabase().table("timeline_annotations")
           .insert({
               "client_id": cid,
               "date": date,
               "label": label[:240],
               "annotation_type": (body.annotation_type or "event").strip().lower()[:32],
               "affected_campaign_ids": list(body.affected_campaign_ids or []),
               "affected_campaign_names": list(body.affected_campaign_names or []),
               "campaigns_confirmed": bool(body.campaigns_confirmed),
           })
           .execute())
    return (res.data or [{}])[0]


@router.post("/{pixel_id}/{annotation_id}/evaluate", summary="Avalia impacto observado de uma anotação (D+7 ou D+14)")
def evaluate_annotation_endpoint(pixel_id: str, annotation_id: str, window_days: int = 7):
    from ..core.annotation_evaluation import evaluate_annotation

    cid = _resolve(pixel_id)
    if not cid:
        raise HTTPException(404, "client not found")
    if window_days not in (7, 14):
        raise HTTPException(422, "window_days must be 7 or 14")
    try:
        return evaluate_annotation(annotation_id, window_days=window_days, enqueue_hermes=True)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/{pixel_id}/{annotation_id}/evaluations", summary="Lista avaliações (D+7/D+14) de uma anotação")
def list_annotation_evaluations(pixel_id: str, annotation_id: str):
    cid = _resolve(pixel_id)
    if not cid:
        raise HTTPException(404, "client not found")
    rows = (
        get_supabase().table("annotation_evaluations")
        .select("*")
        .eq("client_id", cid)
        .eq("annotation_id", annotation_id)
        .order("window_days", desc=False)
        .execute()
    ).data or []
    return {"evaluations": rows}


@router.delete("/{pixel_id}/{annotation_id}", summary="Remove uma anotação")
def delete_annotation(pixel_id: str, annotation_id: str):
    cid = _resolve(pixel_id)
    if not cid:
        raise HTTPException(404, "client not found")
    (get_supabase().table("timeline_annotations")
     .delete().eq("id", annotation_id).eq("client_id", cid).execute())
    return {"deleted": True}
