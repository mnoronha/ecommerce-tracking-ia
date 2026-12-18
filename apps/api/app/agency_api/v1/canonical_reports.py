"""Canonical report API; no calls into legacy publication or transport code."""
import logging
from datetime import datetime,timezone
from fastapi import APIRouter,Depends,Header,HTTPException,Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel,Field,ConfigDict
from typing import Literal,Optional
from .auth import SCOPE_ADMIN_ONLY,SCOPE_READ_ANY,SCOPE_HERMES_WRITE,SCOPE_PLATFORM_WRITE,SCOPE_ANALYSIS_QUEUE,AuthContext
from ...core.canonical_reports import Reports,CoreStore,Flags,ReportError
logger=logging.getLogger(__name__)
router=APIRouter(prefix='/agency/v1/canonical-reports',tags=['canonical-reports'])

def service():
 from ...database import get_supabase
 return Reports(CoreStore(get_supabase()))

def fail(exc):raise HTTPException(404 if str(exc)=='REPORT_NOT_FOUND' else 409,detail=str(exc))

def scope(auth,client):
 if auth.client_ids is not None and client not in auth.client_ids:raise HTTPException(403,'CLIENT_SCOPE_DENIED')

class Artifact(BaseModel):
 model_config=ConfigDict(extra='forbid')
 client_id:str=Field(min_length=1)
 canonical_engine:Literal['H7','H8']
 engine_version:str=Field(min_length=1)
 version:int=Field(ge=1)
 generated_at:str
 period_start:str
 period_end:str
 source_state:list[dict]
 certification_status:list[dict]
 review_status:Literal['READY','PARTIAL','COMPLETE']
 content:dict
 evidence_refs:list[dict|str]=Field(min_length=1)
class ReportVersion(Artifact):
 report_id:str
 report_type:Literal['weekly','monthly']
 artifact_hash:str
 idempotency_key:str
 status:Literal['DRAFT','READY_FOR_REVIEW','APPROVED','PUBLISHED','SUPERSEDED']
 approved_at:str|None=None
 approved_by:str|None=None
 published_at:str|None=None
 approval_hash:str|None=None
 superseded_at:str|None=None
 superseded_by_actor:str|None=None
 superseded_by_version:int|None=None
 analysis_request_id:str|None=None
 quality_scores:Optional[dict]=None
 internal_agency_notes:list[dict]=Field(default_factory=list)
class Generate(BaseModel):
 artifact:Artifact
class Transition(BaseModel):
 target:str
 actor:str=Field(min_length=1)
 artifact_hash:str=Field(pattern='^[a-f0-9]{64}$')
class Delivery(BaseModel):
 delivery_id:Optional[str]=None
 report_id:str
 report_version:int=Field(ge=1)
 channel:str
 recipient_hash:str=Field(pattern='^[a-f0-9]{64}$')
 actor:str=Field(min_length=1)
class DeliveryExecute(BaseModel):
 recipient:str=Field(min_length=3)
 actor:str=Field(min_length=1)
class RecipientIn(BaseModel):
 model_config=ConfigDict(extra='forbid')
 id:Optional[str]=None
 name:str=Field(min_length=1,max_length=120)
 email:str=Field(min_length=3,max_length=254)
 active:bool=True
class DeliverySettingsIn(BaseModel):
 model_config=ConfigDict(extra='forbid')
 weekly_enabled:bool=False
 monthly_enabled:bool=False
 weekly_day_of_week:int=Field(default=0,ge=0,le=6)
 weekly_hour:int=Field(default=8,ge=0,le=23)
 monthly_day_of_month:int=Field(default=1,ge=1,le=28)
 monthly_hour:int=Field(default=8,ge=0,le=23)
 report_timezone:str='America/Sao_Paulo'
 recipients:list[RecipientIn]=[]
class HermesAnalysis(BaseModel):
 model_config=ConfigDict(extra='forbid')
 analysis_request_id:str=Field(min_length=1)
 report_version:int=Field(ge=1)
 executive_summary:dict
 channel_analysis:dict
 performance_drilldown:Optional[dict]=None
 diagnosis:list[dict]
 recommendations:list[dict]
 priorities:list[dict]
 limitations:Optional[str]=None
 change_digest_section:Optional[dict]=None
 monthly_comparison:Optional[dict]=None
 trends:Optional[dict]=None
 actions:Optional[dict]=None
 outcomes:Optional[dict]=None
 learnings:Optional[dict]=None
 next_month_priorities:Optional[list]=None
 internal_agency_notes:Optional[list[dict|str]]=None
 analysis_quality:Optional[float]=Field(None,ge=0.0,le=10.0)
 analysis_engine_metadata:Optional[dict]=None
from ...core.canonical_reports import ARTIFACT_HASH_EXCLUDE as _ARTIFACT_HASH_EXCLUDE, verify_artifact_hash as _verify_artifact_hash

def _extract_internal_notes(doc:dict)->list[dict]:
 try:
  from ...core.analysis_layer import extract_internal_agency_notes
  return extract_internal_agency_notes(doc)
 except Exception:
  al=((doc or {}).get('content') or {}).get('analysis_layer') or {}
  raw=al.get('internal_agency_notes') if isinstance(al,dict) else []
  return [x for x in raw if isinstance(x,dict)] if isinstance(raw,list) else []

def _is_internal_agency_scope(auth:AuthContext)->bool:
 return auth.scope in ('agency_admin','platform_web','hermes_service')

def _redact_internal_notes_from_doc(doc:dict)->dict:
 """Strip INTERNAL_ONLY fields from a report copy when served to client_viewer."""
 content=doc.get('content')
 if isinstance(content,dict) and isinstance(content.get('analysis_layer'),dict):
  al={k:v for k,v in content['analysis_layer'].items() if k!='internal_agency_notes'}
  return {**doc,'content':{**content,'analysis_layer':al}}
 return dict(doc)

@router.get('/list',tags=['canonical-reports'])
def list_canonical_reports(
 client_id:str=Query(...,description='Client slug or pixel_id'),
 status:Optional[str]=Query(None,description='DRAFT|READY_FOR_REVIEW|APPROVED|PUBLISHED|SUPERSEDED'),
 report_type:Optional[str]=Query(None,description='weekly|monthly'),
 limit:int=Query(30,ge=1,le=100),
 auth:AuthContext=Depends(SCOPE_READ_ANY),
)->list[dict]:
 from ...database import get_supabase
 from ..v1.router import _resolve_slug
 slug=_resolve_slug(client_id) or client_id
 scope(auth,slug)
 sb=get_supabase()
 try:
  rows=sb.table('core_canonical_report_records').select('entity_key,document').like('entity_key','report:%').contains('document',{'client_id':slug}).execute().data or []
 except Exception as exc:
  raise HTTPException(503,'database error')
 out=[]
 can_see_internal=_is_internal_agency_scope(auth)
 for r in rows:
  if not str(r.get('entity_key') or '').startswith('report:'):continue
  doc=r.get('document') or {}
  if status and doc.get('status')!=status.upper():continue
  if report_type and doc.get('report_type')!=report_type.lower():continue
  if can_see_internal:
   notes=_extract_internal_notes(doc)
   out.append({**doc,'internal_agency_notes':notes,'has_internal_agency_notes':bool(notes),'internal_agency_notes_count':len(notes)})
  else:
   out.append(_redact_internal_notes_from_doc(doc))
 out.sort(key=lambda d:(d.get('period_start',''),d.get('version',1)),reverse=True)
 return out[:limit]

@router.get('/delivery-settings',tags=['canonical-reports'])
def get_delivery_settings(client_id:str=Query(...),auth:AuthContext=Depends(SCOPE_READ_ANY))->dict:
 from ...database import get_supabase
 from ..v1.router import _resolve_slug
 slug=_resolve_slug(client_id) or client_id
 scope(auth,slug)
 sb=get_supabase()
 try:rows=sb.table('core_report_delivery_settings').select('*').eq('client_id',slug).limit(1).execute().data or []
 except Exception:raise HTTPException(503,'database error')
 _timing_defaults={'weekly_day_of_week':0,'weekly_hour':8,'monthly_day_of_month':1,'monthly_hour':8,'report_timezone':'America/Sao_Paulo'}
 if not rows:return{'client_id':slug,'weekly_enabled':False,'monthly_enabled':False,'human_approval_required':True,'recipients':[],'updated_at':None,**_timing_defaults}
 r=rows[0];return{'client_id':r['client_id'],'weekly_enabled':r['weekly_enabled'],'monthly_enabled':r['monthly_enabled'],'human_approval_required':True,'recipients':r.get('recipients') or [],'weekly_day_of_week':r.get('weekly_day_of_week',0),'weekly_hour':r.get('weekly_hour',8),'monthly_day_of_month':r.get('monthly_day_of_month',1),'monthly_hour':r.get('monthly_hour',8),'report_timezone':r.get('report_timezone','America/Sao_Paulo'),'updated_at':r.get('updated_at')}

@router.put('/delivery-settings',tags=['canonical-reports'])
def put_delivery_settings(client_id:str=Query(...),body:DeliverySettingsIn=...,auth:AuthContext=Depends(SCOPE_PLATFORM_WRITE))->dict:
 import uuid as _uuid
 from datetime import datetime as _dt,timezone as _tz
 from ...database import get_supabase
 from ..v1.router import _resolve_slug
 slug=_resolve_slug(client_id) or client_id
 scope(auth,slug)
 sb=get_supabase()
 now=_dt.now(_tz.utc).isoformat()
 try:
  existing=sb.table('core_report_delivery_settings').select('id,recipients').eq('client_id',slug).limit(1).execute().data or []
  old_by_id={r['id']:r for r in(existing[0].get('recipients') or [])}if existing else{}
  recs=[]
  for ri in body.recipients:
   rid=ri.id or str(_uuid.uuid4())
   old=old_by_id.get(rid,{})
   recs.append({'id':rid,'name':ri.name.strip(),'email':ri.email.strip().lower(),'active':ri.active,'created_at':old.get('created_at',now),'updated_at':now})
  payload={'weekly_enabled':body.weekly_enabled,'monthly_enabled':body.monthly_enabled,'human_approval_required':True,'recipients':recs,'weekly_day_of_week':body.weekly_day_of_week,'weekly_hour':body.weekly_hour,'monthly_day_of_month':body.monthly_day_of_month,'monthly_hour':body.monthly_hour,'report_timezone':body.report_timezone,'updated_at':now}
  if existing:sb.table('core_report_delivery_settings').update(payload).eq('client_id',slug).execute()
  else:sb.table('core_report_delivery_settings').insert({**payload,'client_id':slug}).execute()
 except Exception as exc:raise HTTPException(503,f'database error:{str(exc)[:80]}')
 return{'client_id':slug,**payload}

@router.post('/versions',response_model=ReportVersion)
def generate(body:Generate,auth:AuthContext=Depends(SCOPE_ADMIN_ONLY)):
 artifact=body.artifact.model_dump()
 scope(auth,artifact['client_id'])
 engine=artifact['canonical_engine'];flags=Flags.environment()
 enabled=flags.CANONICAL_WEEKLY_REVIEW_ENABLED if engine=='H7' else flags.CANONICAL_MONTHLY_REVIEW_ENABLED if engine=='H8' else False
 if not enabled:raise HTTPException(409,'GENERATION_DISABLED')
 try:return service().generate(artifact)
 except (ReportError,ValueError,TypeError) as e:fail(e)

@router.get('/{report_id}/versions/{version}',response_model=ReportVersion)
def read(report_id:str,version:int,auth:AuthContext=Depends(SCOPE_READ_ANY)):
 flags=Flags.environment()
 if not (flags.CANONICAL_WEEKLY_REVIEW_ENABLED or flags.CANONICAL_MONTHLY_REVIEW_ENABLED or flags.REPORT_PUBLISH_ENABLED or flags.REPORT_DELIVERY_ENABLED):raise HTTPException(404,'CANONICAL_REPORTS_DISABLED')
 try:r=service().get(report_id,version)
 except ReportError as e:fail(e)
 scope(auth,r['client_id'])
 if _is_internal_agency_scope(auth):
  return {**r,'internal_agency_notes':_extract_internal_notes(r)}
 return {**_redact_internal_notes_from_doc(r),'internal_agency_notes':[]}

@router.post('/{report_id}/versions/{version}/transitions',response_model=ReportVersion)
def transition(report_id:str,version:int,body:Transition,auth:AuthContext=Depends(SCOPE_PLATFORM_WRITE)):
 flags=Flags.environment()
 if not any(getattr(flags,k) for k in ('CANONICAL_WEEKLY_REVIEW_ENABLED','CANONICAL_MONTHLY_REVIEW_ENABLED','REPORT_PUBLISH_ENABLED')):raise HTTPException(409,'CANONICAL_REPORTS_DISABLED')
 if body.target=='PUBLISHED' and not Flags.environment().REPORT_PUBLISH_ENABLED:raise HTTPException(409,'PUBLICATION_DISABLED')
 s=service()
 try:
  scope(auth,s.get(report_id,version)['client_id'])
  updated=s.transition(report_id,version,body.target,actor=auth.subject or body.actor,at=datetime.now(timezone.utc).isoformat(),expected_hash=body.artifact_hash)
  if body.target=='PUBLISHED':
   try:
    from ...database import get_supabase as _get_sb
    from ...core.client_learnings import extract_learnings_from_report
    extract_learnings_from_report(_get_sb(),updated['client_id'],updated,created_by=auth.subject or body.actor or 'report_closeout')
   except Exception as _exc:
    logger.debug('canonical_reports: post-publish learnings extraction skipped: %s',_exc)
  return updated
 except ReportError as e:fail(e)

@router.get('/{report_id}/deliveries',tags=['canonical-reports'])
def list_report_deliveries(
 report_id:str,
 auth:AuthContext=Depends(SCOPE_READ_ANY),
)->list[dict]:
 from ...database import get_supabase
 sb=get_supabase()
 try:
  rows=sb.table('core_canonical_report_records').select('entity_key,document').like('entity_key','delivery:%').contains('document',{'report_id':report_id}).execute().data or []
 except Exception:
  raise HTTPException(503,'database error')
 out=[]
 for r in rows:
  doc=r.get('document') or {}
  try:scope(auth,doc.get('client_id',''))
  except HTTPException:continue
  # Never expose recipient plaintext; expose only validated 64-hex SHA-256 hash
  raw_rcpt=str(doc.get('recipient') or '').strip().lower()
  safe_hash=raw_rcpt if len(raw_rcpt)==64 and all(c in '0123456789abcdef' for c in raw_rcpt) else None
  item={k:v for k,v in doc.items() if k!='recipient'}
  item['recipient_hash']=safe_hash
  out.append(item)
 out.sort(key=lambda d:d.get('requested_at',''),reverse=True)
 return out

@router.get('/{report_id}/artifact',tags=['canonical-reports'])
def get_artifact(report_id:str,version:int=Query(1,ge=1),auth:AuthContext=Depends(SCOPE_READ_ANY))->dict:
 flags=Flags.environment()
 if not any(getattr(flags,k) for k in('CANONICAL_WEEKLY_REVIEW_ENABLED','CANONICAL_MONTHLY_REVIEW_ENABLED','REPORT_PUBLISH_ENABLED','REPORT_DELIVERY_ENABLED')):raise HTTPException(404,'CANONICAL_REPORTS_DISABLED')
 try:doc=service().get(report_id,version)
 except ReportError as e:fail(e)
 scope(auth,doc['client_id'])
 if not _verify_artifact_hash(doc):raise HTTPException(409,'ARTIFACT_INTEGRITY_ERROR')
 if _is_internal_agency_scope(auth):
  notes=_extract_internal_notes(doc)
  return{'report':doc,'integrity':'VERIFIED','download_note':'SUPERSEDED' if doc.get('status')=='SUPERSEDED' else None,'internal_agency_notes':notes,'has_internal_agency_notes':bool(notes)}
 return{'report':_redact_internal_notes_from_doc(doc),'integrity':'VERIFIED','download_note':'SUPERSEDED' if doc.get('status')=='SUPERSEDED' else None}

@router.get('/{report_id}/preview-html',response_class=HTMLResponse,tags=['canonical-reports'],summary='Render report as HTML for internal preview — cta_authorized=False, never delivers')
def preview_html(report_id:str,version:int=Query(1,ge=1),auth:AuthContext=Depends(SCOPE_READ_ANY))->HTMLResponse:
 flags=Flags.environment()
 if not any(getattr(flags,k) for k in('CANONICAL_WEEKLY_REVIEW_ENABLED','CANONICAL_MONTHLY_REVIEW_ENABLED','REPORT_PUBLISH_ENABLED','REPORT_DELIVERY_ENABLED')):raise HTTPException(404,'CANONICAL_REPORTS_DISABLED')
 try:doc=service().get(report_id,version)
 except ReportError as e:fail(e)
 scope(auth,doc['client_id'])
 if not _verify_artifact_hash(doc):raise HTTPException(409,'ARTIFACT_INTEGRITY_ERROR')
 artifact={
  'report_id':doc.get('report_id'),
  'client_id':doc.get('client_id'),
  'period_start':(doc.get('period_start') or '')[:10],
  'period_end':(doc.get('period_end') or '')[:10],
  'report_type':doc.get('report_type'),
  'version':doc.get('version'),
  'status':doc.get('status'),
  'content':doc.get('content') or {},
  'quality_scores':doc.get('quality_scores') or {},
  'cta_authorized':False,
 }
 from ...core.canonical_email_renderer import render_weekly_email,render_monthly_email
 try:
  if doc.get('report_type')=='weekly':html,_=render_weekly_email(artifact)
  else:html,_=render_monthly_email(artifact)
 except Exception as exc:raise HTTPException(500,f'RENDER_ERROR:{str(exc)[:120]}')
 return HTMLResponse(content=html)

@router.post('/delivery-receipts')
def prepare_delivery(body:Delivery,auth:AuthContext=Depends(SCOPE_PLATFORM_WRITE)):
 if not Flags.environment().REPORT_DELIVERY_ENABLED:raise HTTPException(409,'DELIVERY_DISABLED')
 from ...core.canonical_reports import deterministic_delivery_id
 s=service()
 try:
  scope(auth,s.get(body.report_id,body.report_version)['client_id'])
  if s.has_delivered(body.report_id,body.report_version,body.recipient_hash):
   raise ReportError('ALREADY_DELIVERED')
  canonical_id=deterministic_delivery_id(body.report_id,body.report_version,body.recipient_hash)
  receipt=s.prepare_delivery(canonical_id,body.report_id,body.report_version,channel=body.channel,recipient_hash=body.recipient_hash,actor=auth.subject or body.actor,at=datetime.now(timezone.utc).isoformat())
  if receipt.get('status')=='DELIVERED':
   raise ReportError('ALREADY_DELIVERED')
  return receipt
 except ReportError as e:fail(e)

@router.post('/pilot-run',tags=['canonical-reports'],summary='Manual H7/H8 generation — bypasses env flags, agency admin only')
def pilot_run(
 client_id:str=Query(...,description='Client slug'),
 report_type:str=Query(...,pattern='^(weekly|monthly)$'),
 period_start:Optional[str]=Query(None,description='YYYY-MM-DD override'),
 period_end:Optional[str]=Query(None,description='YYYY-MM-DD override'),
 version:Optional[int]=Query(None,ge=1,description='Artifact version; auto-increments past existing immutable records if omitted'),
 auth:AuthContext=Depends(SCOPE_ADMIN_ONLY),
)->dict:
 from ...database import get_supabase
 from ...core.canonical_reports import CoreStore,Flags,Reports,ReportError
 from datetime import date,timedelta as _td
 scope(auth,client_id)
 sb=get_supabase()
 today=date.today()
 if period_start and period_end:
  ps=date.fromisoformat(period_start);pe=date.fromisoformat(period_end)
 elif report_type=='weekly':
  pe=today-_td(days=today.weekday()+1);ps=pe-_td(days=6)
 else:
  first=date(today.year,today.month,1);pe=first-_td(days=1);ps=date(pe.year,pe.month,1)
 if report_type=='weekly':
  from ...core.canonical_weekly_scheduler import (
   _build_artifact as _ba,
   _load_context as _lc,
   materialize_closed_week as _materialize_week,
  )
  try:
   _materialize_week(client_id,ps,pe,include_campaigns=True,sb=sb)
  except Exception as exc:
   logger.warning('pilot_run: materialize_closed_week failed %s %s..%s: %s',client_id,ps,pe,exc)
 else:
  from ...core.canonical_monthly_scheduler import _build_artifact as _ba,_load_context as _lc
  from ...core.monthly_backfill import materialize_closed_month as _materialize_month
  try:
   _materialize_month(client_id,ps.year,ps.month,timezone='America/Sao_Paulo',include_campaigns=True)
  except Exception as exc:
   logger.warning('pilot_run: materialize_closed_month failed %s %s..%s: %s',client_id,ps,pe,exc)
 pilot_flags=Flags(CANONICAL_WEEKLY_REVIEW_ENABLED=True,CANONICAL_MONTHLY_REVIEW_ENABLED=True,REPORT_PUBLISH_ENABLED=False,REPORT_DELIVERY_ENABLED=False)
 rpts=Reports(CoreStore(sb),flags=pilot_flags)
 # Try specified version; if omitted, start at 1 and auto-increment past immutable conflicts.
 start_v=version or 1;max_v=start_v+19
 for v in range(start_v,max_v+1):
  artifact=_ba(client_id,ps,pe,sb,version=v)
  try:
   doc=rpts.generate(artifact);break
  except ReportError as exc:
   s=str(exc)
   if 'IMMUTABLE_VERSION_CONFLICT' in s:
    if version is not None or v==max_v:return{'status':'ALREADY_EXISTS','client_id':client_id,'report_type':report_type,'period_start':str(ps),'period_end':str(pe),'version':v}
    continue
   raise HTTPException(409,s)
 import uuid as _uuid
 from ...core.analysis_layer import build_hermes_handoff_from_artifact as _build_handoff
 ver=doc['version']
 if doc['status']=='DRAFT':
  analysis_status=doc.get('content',{}).get('analysis_layer',{}).get('status')
  if analysis_status=='WAITING_FOR_HERMES_ANALYSIS':
   analysis_request_id=str(_uuid.uuid5(_uuid.NAMESPACE_URL,f'analysis-request:{doc["report_id"]}:v{ver}'))
   handoff_context=_lc(sb,client_id,ps,pe)
   handoff=_build_handoff(analysis_request_id,doc['report_id'],ver,doc,period_type=report_type,context=handoff_context)
   rpts.write_analysis_request(analysis_request_id,handoff)
   return{'client_id':client_id,'report_type':report_type,'report_id':doc['report_id'],'version':ver,'status':'WAITING_FOR_HERMES_ANALYSIS','analysis_request_id':analysis_request_id,'period_start':str(ps),'period_end':str(pe)}
  try:
   doc=rpts.transition(doc['report_id'],ver,'READY_FOR_REVIEW',actor='canonical_pilot_run',at=datetime.now(timezone.utc).isoformat(),expected_hash=doc['artifact_hash'])
  except ReportError:pass
 return{'client_id':client_id,'report_type':report_type,'report_id':doc['report_id'],'version':ver,'status':doc['status'],'period_start':str(ps),'period_end':str(pe)}

@router.get('/analysis-requests/pending',tags=['canonical-reports'],summary='List pending Hermes analysis requests — polled by Hermes worker')
def list_pending_analysis_requests(
 client_id:Optional[str]=Query(None),
 limit:int=Query(50,ge=1,le=200),
 auth:AuthContext=Depends(SCOPE_ANALYSIS_QUEUE),
)->list[dict]:
 from ...database import get_supabase
 sb=get_supabase()
 try:
  rows=(sb.table('core_canonical_report_records')
   .select('entity_key,document')
   .like('entity_key','analysis-request:%')
   .contains('document',{'status':'PENDING'})
   .order('entity_key',desc=False)
   .limit(limit)
   .execute()).data or []
 except Exception as exc:
  raise HTTPException(503,f'database error:{str(exc)[:80]}')
 # Deduplication by artifact_hash: collect hashes already COMPLETED so Hermes never reprocesses them.
 completed_hashes:set[str]=set()
 try:
  done_rows=(sb.table('core_canonical_report_records')
   .select('document')
   .like('entity_key','analysis-request:%')
   .contains('document',{'status':'COMPLETED'})
   .limit(500)
   .execute()).data or []
  for dr in done_rows:
   dh=(dr.get('document') or {}).get('artifact_hash')
   if dh:completed_hashes.add(str(dh))
 except Exception:pass
 out=[]
 for row in rows:
  doc=row.get('document') or {}
  if client_id and doc.get('client_id')!=client_id:continue
  if auth.client_ids is not None and doc.get('client_id') not in auth.client_ids:continue
  rid=doc.get('report_id');rver=doc.get('report_version')
  if not rid or rver is None:continue
  req_hash=doc.get('artifact_hash')
  if req_hash and str(req_hash) in completed_hashes:continue
  # SUPERSEDED filter: skip if v(N+1) already exists (analysis was processed or draft superseded).
  next_key=f'report:{rid}:v{rver+1}'
  try:
   next_exists=sb.table('core_canonical_report_records').select('entity_key').eq('entity_key',next_key).limit(1).execute().data
   if next_exists:continue
  except Exception:pass
  # BLOCKED_BY_DATA + base artifact_hash dedup filter
  base_key=f'report:{rid}:v{rver}'
  try:
   base_rows=sb.table('core_canonical_report_records').select('document').eq('entity_key',base_key).limit(1).execute().data or []
   if base_rows:
    base_doc=base_rows[0].get('document') or {}
    qs=base_doc.get('quality_scores') or {}
    if qs.get('data_label')=='BLOCKED':continue
    base_hash=base_doc.get('artifact_hash')
    if base_hash and str(base_hash) in completed_hashes:continue
  except Exception:pass
  out.append({'analysis_request_id':doc.get('analysis_request_id'),'report_id':rid,'client_id':doc.get('client_id'),'report_type':doc.get('report_type'),'report_version':rver,'artifact_hash':req_hash,'source_snapshot_id':doc.get('source_snapshot_id') or (doc.get('context_manifest') or {}).get('source_snapshot_id'),'recommended_model_tier':doc.get('recommended_model_tier','strategic'),'period_start':doc.get('period_start'),'period_end':doc.get('period_end'),'created_at':doc.get('requested_at')})
 return out

@router.post('/{report_id}/analysis',tags=['canonical-reports'],summary='Hermes analysis callback — posts structured analysis for a WAITING report')
def post_analysis(report_id:str,body:HermesAnalysis,auth:AuthContext=Depends(SCOPE_HERMES_WRITE))->dict:
 import uuid as _uuid
 from ...core.analysis_layer import validate_hermes_response
 s=service()
 try:
  base=s.get(report_id,body.report_version)
 except ReportError as e:fail(e)
 scope(auth,base['client_id'])
 analysis_status=base.get('content',{}).get('analysis_layer',{}).get('status')
 if analysis_status not in ('WAITING_FOR_HERMES_ANALYSIS',):
  raise HTTPException(409,f'REPORT_NOT_WAITING_FOR_ANALYSIS:{analysis_status}')
 try:
  validate_hermes_response(body.model_dump())
 except ValueError as e:
  raise HTTPException(422,f'INVALID_HERMES_PAYLOAD:{str(e)[:200]}')
 try:
  doc=s.apply_analysis(
   report_id,body.report_version,body.model_dump(),body.analysis_request_id,
   actor='canonical_analysis_callback',at=datetime.now(timezone.utc).isoformat(),
  )
 except ReportError as e:fail(e)
 return{'report_id':report_id,'version':doc['version'],'status':doc['status'],'analysis_request_id':body.analysis_request_id,'internal_agency_notes_count':len(_extract_internal_notes(doc))}

@router.get('/{report_id}/analysis-request',tags=['canonical-reports'],summary='Get pending Hermes handoff contract for a report')
def get_analysis_request(report_id:str,version:int=Query(1,ge=1),auth:AuthContext=Depends(SCOPE_READ_ANY))->dict:
 import uuid as _uuid
 s=service()
 try:
  base=s.get(report_id,version)
 except ReportError as e:fail(e)
 scope(auth,base['client_id'])
 analysis_request_id=str(_uuid.uuid5(_uuid.NAMESPACE_URL,f'analysis-request:{report_id}:v{version}'))
 try:
  return s.get_analysis_request(analysis_request_id)
 except ReportError as e:
  raise HTTPException(404,str(e))

class TestEmailRequest(BaseModel):
 model_config=ConfigDict(extra='forbid')
 client_id:str=Field(min_length=1)
 actor:str=Field(min_length=1)
 recipient:Optional[str]=None

def test_audit_store():
 from ...database import get_supabase
 from ...core.report_email_transport import SupabaseTestDeliveryAuditStore
 return SupabaseTestDeliveryAuditStore(get_supabase())

@router.post('/{report_id}/versions/{version}/test-email',summary='Internal test email send — allowlisted to contato@norolabs.com.br, CTA=false, independent of REPORT_DELIVERY_ENABLED')
def send_test_email(
 report_id:str,
 version:int,
 body:TestEmailRequest,
 idempotency_key:str=Header(...,alias='Idempotency-Key',min_length=8,max_length=128),
 auth:AuthContext=Depends(SCOPE_PLATFORM_WRITE),
)->dict:
 from ...core.report_email_transport import dispatch_test_email,TEST_DELIVERY_COOLDOWN_SECONDS
 resolved=body.client_id
 try:
  from .router import _resolve_slug
  resolved=_resolve_slug(body.client_id) or body.client_id
 except Exception:
  pass
 scope(auth,resolved)
 s=service()
 try:
  return dispatch_test_email(
   report_id=report_id,
   report_version=version,
   client_id=resolved,
   actor=auth.subject or body.actor,
   idempotency_key=idempotency_key,
   reports=s,
   audit_store=test_audit_store(),
   requested_recipient=body.recipient,
  )
 except ReportError as e:
  err=str(e)
  if err=='REPORT_NOT_FOUND':raise HTTPException(404,err)
  if err in ('INTERNAL_TEST_RECIPIENT_ONLY','CLIENT_SCOPE_MISMATCH'):raise HTTPException(403,err)
  if err=='TEST_DELIVERY_RATE_LIMITED':
   raise HTTPException(429,err,headers={'Retry-After':str(TEST_DELIVERY_COOLDOWN_SECONDS)})
  raise HTTPException(409,err)

@router.get('/{report_id}/test-deliveries',summary='List internal TEST_DELIVERY audit entries for a report')
def list_test_deliveries(
 report_id:str,
 version:int=Query(1,ge=1),
 limit:int=Query(20,ge=1,le=100),
 auth:AuthContext=Depends(SCOPE_READ_ANY),
)->list[dict]:
 s=service()
 try:
  doc=s.get(report_id,version)
 except ReportError as e:fail(e)
 scope(auth,doc['client_id'])
 return test_audit_store().list_for_report(report_id,limit=limit)

@router.post('/delivery-receipts/{delivery_id}/send')
def send_delivery(delivery_id:str,body:DeliveryExecute,auth:AuthContext=Depends(SCOPE_PLATFORM_WRITE)):
 if not Flags.environment().REPORT_DELIVERY_ENABLED:raise HTTPException(409,'DELIVERY_DISABLED')
 from ...core.report_email_transport import dispatch_delivery
 s=service()
 try:
  receipt=s.get_delivery(delivery_id)
  scope(auth,receipt['client_id'])
  if receipt.get('status')=='DELIVERED':
   return {**receipt,'already_delivered':True,'code':'ALREADY_DELIVERED'}
  if s.has_delivered(receipt['report_id'],receipt['report_version'],receipt['recipient']):
   raise ReportError('ALREADY_DELIVERED')
  result=dispatch_delivery(delivery_id,body.recipient.strip().lower(),s)
  if result['status']=='DELIVERY_FAILED':
   raise HTTPException(409,f"DELIVERY_FAILED:{result.get('error','TRANSPORT_UNAVAILABLE')}")
  return result
 except ReportError as e:
  err=str(e)
  if err=='DELIVERY_NOT_FOUND':raise HTTPException(404,err)
  raise HTTPException(409,err)
