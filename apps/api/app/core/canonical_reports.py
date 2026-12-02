"""Canonical report lifecycle. No generation engine, publisher or send imports.
Core owns this store. Hermes accesses it only through Agency API.
"""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json,os,uuid

FLAG_NAMES=('CANONICAL_WEEKLY_REVIEW_ENABLED','CANONICAL_MONTHLY_REVIEW_ENABLED','REPORT_PUBLISH_ENABLED','REPORT_DELIVERY_ENABLED')
LIFECYCLE={'DRAFT':{'READY_FOR_REVIEW'},'READY_FOR_REVIEW':{'APPROVED','SUPERSEDED'},'APPROVED':{'PUBLISHED','SUPERSEDED'},'PUBLISHED':{'SUPERSEDED'},'SUPERSEDED':set()}
DELIVERY_STATES=('DELIVERY_PENDING','DELIVERED','DELIVERY_FAILED')
class ReportError(ValueError):pass

ARTIFACT_HASH_EXCLUDE=frozenset({
 'report_id','report_type','artifact_hash','idempotency_key',
 'status','approved_at','approved_by','published_at','published_by',
 'approval_hash','generated_at','superseded_at',
 'superseded_by_actor','superseded_by_version',
})

def digest(value):return sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def _canonicalize_for_digest(value):
 """Deterministic numeric normalization immune to PostgreSQL jsonb round-trips.
 Normalizes -0.0/0.0 -> 0 and integer-valued floats (e.g. 9.0) -> int (9)."""
 if isinstance(value,bool) or value is None:return value
 if isinstance(value,float):
  if value==0.0:return 0
  if value.is_integer():return int(value)
  return value
 if isinstance(value,dict):return {k:_canonicalize_for_digest(v) for k,v in value.items()}
 if isinstance(value,(list,tuple)):return [_canonicalize_for_digest(v) for v in value]
 return value

def compute_artifact_hash(doc):
 """Canonical SHA-256 hash of a report document excluding lifecycle/envelope fields."""
 payload={k:v for k,v in doc.items() if k not in ARTIFACT_HASH_EXCLUDE}
 return digest(_canonicalize_for_digest(payload))

def deterministic_delivery_id(report_id,version,recipient_hash):
 """Canonical UUID5 shared by manual send and canonical_delivery_scheduler."""
 return str(uuid.uuid5(uuid.NAMESPACE_URL,f'v2:delivery:{report_id}:v{version}:{str(recipient_hash).strip().lower()}'))

def verify_artifact_hash(doc):
 """Verify stored artifact_hash against canonical normalized hash (with legacy raw-digest fallback)."""
 stored=doc.get('artifact_hash') or ''
 if not stored:return False
 if compute_artifact_hash(doc)==stored:return True
 legacy_payload={k:v for k,v in doc.items() if k not in ARTIFACT_HASH_EXCLUDE}
 return digest(legacy_payload)==stored

@dataclass(frozen=True)
class Flags:
 CANONICAL_WEEKLY_REVIEW_ENABLED:bool=False
 CANONICAL_MONTHLY_REVIEW_ENABLED:bool=False
 REPORT_PUBLISH_ENABLED:bool=False
 REPORT_DELIVERY_ENABLED:bool=False
 @classmethod
 def environment(cls):return cls(**{k:os.getenv(k,'false').strip().lower()=='true' for k in FLAG_NAMES})

class Reports:
 def __init__(self,store,flags=None):self.store=store;self.flags=flags or Flags.environment()
 def get(self,report_id,version):
  row=self.store.get(f'report:{report_id}:v{version}')
  if row is None:raise ReportError('REPORT_NOT_FOUND')
  return deepcopy(row['document'])
 def mutate(self,key,make):
  for _ in range(8):
   old=self.store.get(key); new=make(deepcopy(old['document']) if old else None)
   if old and new==old['document']:return new
   if self.store.cas(key,old['revision'] if old else None,new):return deepcopy(new)
  raise ReportError('CONCURRENT_UPDATE_RETRY_REQUIRED')
 def generate(self,artifact):
  a=deepcopy(artifact);engine=a.get('canonical_engine')
  if engine not in ('H7','H8'):raise ReportError('CANONICAL_ENGINE_REQUIRED')
  if not getattr(self.flags,'CANONICAL_WEEKLY_REVIEW_ENABLED' if engine=='H7' else 'CANONICAL_MONTHLY_REVIEW_ENABLED'):raise ReportError('GENERATION_DISABLED')
  required=('client_id','period_start','period_end','version','generated_at','engine_version','source_state','certification_status','review_status','content','evidence_refs')
  if any(k not in a for k in required):raise ReportError('ARTIFACT_FIELDS_REQUIRED')
  from datetime import date,datetime
  start,end=date.fromisoformat(a['period_start']),date.fromisoformat(a['period_end'])
  if end<start or datetime.fromisoformat(a['generated_at'].replace('Z','+00:00')).tzinfo is None:raise ReportError('INVALID_PERIOD_OR_CLOCK')
  if type(a['version']) is not int or a['version']<1 or not a['client_id'] or not a['engine_version']:raise ReportError('INVALID_VERSION_OR_IDENTITY')
  if end>=datetime.fromisoformat(a['generated_at'].replace('Z','+00:00')).date():raise ReportError('PERIOD_NOT_CLOSED')
  if engine=='H7' and ((end-start).days!=6 or start.weekday()!=0 or end.weekday()!=6):raise ReportError('WEEKLY_PERIOD_REQUIRED')
  if engine=='H8':
   import calendar
   if start.day!=1 or start.year!=end.year or start.month!=end.month or end.day!=calendar.monthrange(start.year,start.month)[1]:raise ReportError('CLOSED_MONTH_REQUIRED')
  if a['review_status']=='BLOCKED' or not a['content'] or not a['evidence_refs']:raise ReportError('REVIEW_NOT_READY')
  c=a['content']
  if not isinstance(c,dict) or c.get('client_id')!=a['client_id'] or c.get('analysis_period')!={'start':a['period_start'],'end':a['period_end']}:raise ReportError('ARTIFACT_SCOPE_MISMATCH')
  if c.get('status')=='BLOCKED' or not any(c.get(k) for k in ('facts','channels','business_truth')):raise ReportError('EMPTY_OR_PLACEHOLDER_CONTENT')
  if 'narrative pending hermes' in json.dumps(c).lower():raise ReportError('PLACEHOLDER_FORBIDDEN')
  typ='weekly' if engine=='H7' else 'monthly'
  rid=str(uuid.uuid5(uuid.NAMESPACE_URL,json.dumps([a['client_id'],typ,a['period_start'],a['period_end']])))
  key=f'report:{rid}:v{a["version"]}'
  # Hash excludes lifecycle/generation metadata and normalizes numbers across jsonb round-trips.
  ah=compute_artifact_hash(a)
  legacy_ah=digest({k:v for k,v in a.items() if k not in ARTIFACT_HASH_EXCLUDE})
  ik=digest([a['client_id'],typ,a['period_start'],a['period_end'],a['engine_version'],a['version']])
  doc={**a,'report_id':rid,'report_type':typ,'artifact_hash':ah,'idempotency_key':ik,'status':'DRAFT','approved_at':None,'approved_by':None,'published_at':None}
  def create(old):
   if old:
    if old['artifact_hash'] not in (ah,legacy_ah) or old['idempotency_key']!=ik:raise ReportError('IMMUTABLE_VERSION_CONFLICT')
    return old
   return doc
  return self.mutate(key,create)
 def transition(self,report_id,version,target,*,actor,at,expected_hash,superseded_by_version=None):
  if not actor or actor.strip().lower() in ('hermes','hermes_service','platform_web','agency_admin','system','scheduler'):raise ReportError('HUMAN_ACTOR_REQUIRED')
  if target=='PUBLISHED' and not self.flags.REPORT_PUBLISH_ENABLED:raise ReportError('PUBLICATION_DISABLED')
  # Only the highest non-superseded version may be approved. Prevents out-of-order approvals.
  if target=='APPROVED':
   max_v=self.store.max_version(report_id)
   if max_v is not None and max_v>version:raise ReportError('OLDER_VERSION_APPROVAL_BLOCKED')
  def change(old):
   if old is None:raise ReportError('REPORT_NOT_FOUND')
   if old['artifact_hash']!=expected_hash:raise ReportError('APPROVAL_HASH_MISMATCH')
   if old['status']=='SUPERSEDED':raise ReportError('INVALID_TRANSITION')
   if old['status']==target:return old
   if target not in LIFECYCLE.get(old['status'],set()):raise ReportError('INVALID_TRANSITION')
   old['status']=target
   if target=='APPROVED':old.update(approved_by=actor,approved_at=at,approval_hash=expected_hash)
   if target=='PUBLISHED':
    if old.get('approval_hash')!=old['artifact_hash']:raise ReportError('APPROVED_VERSION_REQUIRED')
    old['published_at']=at
   if target=='SUPERSEDED':
    old.update(superseded_at=at,superseded_by_actor=actor)
    if superseded_by_version is not None:old['superseded_by_version']=superseded_by_version
   return old
  return self.mutate(f'report:{report_id}:v{version}',change)
 def prepare_delivery(self,delivery_id,report_id,version,*,channel,recipient_hash,actor,at):
  # Preparation is explicit and gated; no network transport exists in this module.
  if not self.flags.REPORT_DELIVERY_ENABLED:raise ReportError('DELIVERY_DISABLED')
  uuid.UUID(delivery_id)
  if not actor or channel not in ('EMAIL','WHATSAPP'):raise ReportError('INVALID_DELIVERY_REQUEST')
  if len(recipient_hash)!=64 or any(c not in '0123456789abcdef' for c in recipient_hash):raise ReportError('HASHED_RECIPIENT_REQUIRED')
  report=self.get(report_id,version)
  if report['status']!='PUBLISHED':raise ReportError('EXACT_PUBLISHED_VERSION_REQUIRED')
  binding={'report_id':report_id,'report_version':version,'artifact_hash':report['artifact_hash'],'client_id':report['client_id'],'channel':channel,'recipient':recipient_hash}
  doc={**binding,'delivery_id':delivery_id,'status':'DELIVERY_PENDING','attempt':0,'sent_at':None,'provider_message_id':None,'error':None,'requested_by':actor,'requested_at':at}
  def create(old):
   if old:
    if any(old.get(k)!=v for k,v in binding.items()):raise ReportError('DELIVERY_ID_CONFLICT')
    return old
   return doc
  return self.mutate('delivery:'+delivery_id,create)
 def get_delivery(self,delivery_id):
  row=self.store.get('delivery:'+delivery_id)
  if row is None:raise ReportError('DELIVERY_NOT_FOUND')
  return deepcopy(row['document'])
 def find_delivered_receipt(self,report_id,version,recipient_hash):
  """Return any DELIVERED receipt for (report_id, version, recipient_hash), checking both
  the canonical deterministic UUID5 key and any legacy random-UUID delivery records."""
  rh=str(recipient_hash or '').strip().lower()
  if not rh:return None
  canonical_key='delivery:'+deterministic_delivery_id(report_id,version,rh)
  row=self.store.get(canonical_key)
  if row and (row.get('document') or {}).get('status')=='DELIVERED':
   return deepcopy(row['document'])
  if hasattr(self.store,'find_delivered_delivery'):
   found=self.store.find_delivered_delivery(report_id,version,rh)
   if found:return deepcopy(found)
  elif hasattr(self.store,'rows') and isinstance(self.store.rows,dict):
   for k,entry in self.store.rows.items():
    if not str(k).startswith('delivery:'):continue
    d=(entry or {}).get('document') or {}
    if (d.get('status')=='DELIVERED' and d.get('report_id')==report_id
        and d.get('report_version')==version and str(d.get('recipient') or '').lower()==rh):
     return deepcopy(d)
  return None
 def has_delivered(self,report_id,version,recipient_hash):
  return self.find_delivered_receipt(report_id,version,recipient_hash) is not None
 def record_delivery_result(self,delivery_id,*,artifact_hash,provider_message_id=None,error_code=None):
  # Trusted future Core worker only. Not an API action, approval or a send.
  if bool(provider_message_id)==bool(error_code):raise ReportError('EXACT_PROVIDER_RESULT_REQUIRED')
  if error_code and error_code not in ('PROVIDER_REJECTED','TIMEOUT_REQUIRES_RECONCILIATION','TRANSPORT_UNAVAILABLE'):raise ReportError('SANITIZED_ERROR_CODE_REQUIRED')
  def finish(old):
   if old is None:raise ReportError('DELIVERY_NOT_FOUND')
   if old['artifact_hash']!=artifact_hash:raise ReportError('DELIVERY_HASH_MISMATCH')
   state='DELIVERED' if provider_message_id else 'DELIVERY_FAILED'
   if old['status']!='DELIVERY_PENDING':
    if old['status']==state and old.get('provider_message_id')==provider_message_id and old.get('error')==error_code:return old
    raise ReportError('DELIVERY_RESULT_CONFLICT')
   from datetime import datetime,timezone
   old.update(status=state,attempt=old.get('attempt',0)+1,provider_message_id=provider_message_id,error=error_code,
    sent_at=datetime.now(timezone.utc).isoformat() if provider_message_id else None)
   return old
  return self.mutate('delivery:'+delivery_id,finish)
 def retry_delivery(self,delivery_id):
  # Reset DELIVERY_FAILED → DELIVERY_PENDING for explicit human retry via /send.
  def reset(old):
   if old is None:raise ReportError('DELIVERY_NOT_FOUND')
   if old['status']=='DELIVERED':raise ReportError('DELIVERY_ALREADY_COMPLETED')
   if old['status']!='DELIVERY_FAILED':raise ReportError('DELIVERY_NOT_FAILED')
   old.update(status='DELIVERY_PENDING',error=None,provider_message_id=None,sent_at=None)
   return old
  return self.mutate('delivery:'+delivery_id,reset)
 def dispatch(self,*args,**kwargs):raise ReportError('NO_DELIVERY_TRANSPORT_INSTALLED')
 def write_analysis_request(self,analysis_request_id,document):
  """Store a Hermes handoff contract in CAS. Idempotent — returns existing if same id
  or if a COMPLETED analysis request already exists for the exact same artifact_hash
  (token cost deduplication: never re-enqueue or re-invoke Hermes for an unchanged artifact).
  When a new PENDING request is written, triggers an async non-blocking Core -> Hermes
  webhook (PRD §3 & §16) while keeping the 10-min polling loop intact as fallback."""
  key=f'analysis-request:{analysis_request_id}'
  # 1. Exact artifact_hash / snapshot deduplication before creating a new PENDING handoff
  target_hash=(document or {}).get('artifact_hash') or ''
  target_snap=(document or {}).get('source_snapshot_id') or (document or {}).get('context_manifest',{}).get('source_snapshot_id') or ''
  if target_hash and hasattr(self.store,'find_completed_analysis_by_hash'):
   try:
    completed=self.store.find_completed_analysis_by_hash(target_hash,source_snapshot_id=target_snap or None,client_id=(document or {}).get('client_id'))
    if completed:
     return{**deepcopy(completed),'deduplicated_by_hash':True}
   except Exception:
    pass
  created_new=[False]
  def create(old):
   if old:return old
   created_new[0]=True
   return document
  saved=self.mutate(key,create)
  if created_new[0] and (saved or {}).get('status','PENDING')=='PENDING':
   try:
    from .hermes_webhook import trigger_hermes_analysis_webhook_async
    trigger_hermes_analysis_webhook_async(analysis_request_id,saved)
   except Exception:
    pass
  return saved
 def get_analysis_request(self,analysis_request_id):
  row=self.store.get(f'analysis-request:{analysis_request_id}')
  if row is None:raise ReportError('ANALYSIS_REQUEST_NOT_FOUND')
  return deepcopy(row['document'])
 def apply_analysis(self,report_id,base_version,hermes_payload,analysis_request_id,*,actor,at):
  """Create v(N+1) with Hermes analysis merged. Transitions to READY_FOR_REVIEW if gate passes."""
  from .analysis_layer import apply_hermes_analysis,validate_hermes_response,check_quality_gate,compute_quality_scores
  validate_hermes_response(hermes_payload)
  next_version=base_version+1
  key=f'report:{report_id}:v{next_version}'
  # Idempotency check — if v(N+1) already exists with same analysis_request_id, return it.
  existing=self.store.get(key)
  if existing and existing['document'].get('analysis_request_id')==analysis_request_id:
   return deepcopy(existing['document'])
  base=self.get(report_id,base_version)
  if base.get('content',{}).get('analysis_layer',{}).get('status') not in ('WAITING_FOR_HERMES_ANALYSIS',):
   raise ReportError('BASE_VERSION_NOT_WAITING_FOR_ANALYSIS')
  new_analysis=apply_hermes_analysis(base.get('content',{}).get('analysis_layer',{}),hermes_payload)
  if base.get('canonical_engine')=='H8':
   from .h8_evidence_guard import bound_context,evaluate
   context=bound_context(base['client_id'],{'start':base['period_start'],'end':base['period_end']},base.get('content',{}))
   gate=evaluate(hermes_payload,context)
   # Missing campaign coverage may produce a limited DRAFT, never client-ready.
   if any(gate[k] for k in ('UNSUPPORTED_RECOMMENDATION_COUNT','UNSUPPORTED_NUMERIC_TARGET_COUNT','ANOMALOUS_SOURCE_USED_AS_EVIDENCE','UNSUPPORTED_BUSINESS_CLAIM_COUNT')):
    raise ReportError('H8_UNSUPPORTED_ANALYTICAL_CLAIMS')
   new_analysis['h8_evidence_quality_gate']=gate
  doc={**base,'version':next_version,'analysis_request_id':analysis_request_id,
   'content':{**base.get('content',{}),'analysis_layer':new_analysis}}
  doc['quality_scores']=compute_quality_scores(doc.get('content') or {})
  ah=compute_artifact_hash(doc)
  doc['artifact_hash']=ah
  def create(old):
   if old and old['document'].get('analysis_request_id')==analysis_request_id:return old['document']
   if old:raise ReportError('VERSION_ALREADY_EXISTS')
   return doc
  new_doc=self.mutate(key,create)
  passes,_=check_quality_gate(new_doc.get('content',{}),analysis_enabled=True)
  if passes:
   new_doc=self.transition(report_id,next_version,'READY_FOR_REVIEW',actor=actor,at=at,expected_hash=ah)
  # Mark handoff contract COMPLETED — removes it from the pending list.
  req_key=f'analysis-request:{analysis_request_id}'
  def mark_complete(old):
   if old is None:return old
   return{**old,'status':'COMPLETED','completed_at':at}
  try:self.mutate(req_key,mark_complete)
  except Exception:pass
  return new_doc

class CoreStore:
 """Used only in Core process; atomic CAS RPC, never exposed directly to Hermes."""
 def __init__(self,db):self.db=db
 def get(self,key):
  rows=self.db.table('core_canonical_report_records').select('revision,document').eq('entity_key',key).limit(1).execute().data or []
  return rows[0] if rows else None
 def max_version(self,report_id):
  """Return the highest version number for a report_id across all statuses, or None."""
  rows=self.db.table('core_canonical_report_records').select('entity_key').like('entity_key',f'report:{report_id}:v%').execute().data or []
  versions=[int(r['entity_key'].rsplit(':v',1)[1]) for r in rows if r.get('entity_key','').rsplit(':v',1)[-1].isdigit()]
  return max(versions) if versions else None
 def cas(self,key,revision,document):
  value=self.db.rpc('canonical_report_cas',{'p_key':key,'p_revision':revision,'p_document':document}).execute().data
  return value is True
 def find_delivered_delivery(self,report_id,version,recipient_hash):
  """Scan delivery:* records for any DELIVERED receipt matching (report_id, version, recipient_hash)."""
  rh=str(recipient_hash or '').strip().lower()
  if not rh:return None
  rows=(self.db.table('core_canonical_report_records')
   .select('document')
   .like('entity_key','delivery:%')
   .contains('document',{'report_id':report_id,'report_version':version,'recipient':rh,'status':'DELIVERED'})
   .limit(1)
   .execute().data or [])
  if rows:return deepcopy(rows[0].get('document'))
  return None
 def find_completed_analysis_by_hash(self,artifact_hash,*,source_snapshot_id=None,client_id=None):
  """Return an existing COMPLETED analysis-request document matching artifact_hash (and optional client_id)."""
  if not artifact_hash:return None
  q=(self.db.table('core_canonical_report_records')
   .select('document')
   .like('entity_key','analysis-request:%')
   .contains('document',{'status':'COMPLETED','artifact_hash':artifact_hash}))
  if client_id:
   q=q.contains('document',{'client_id':client_id})
  rows=q.limit(1).execute().data or []
  if rows:return deepcopy(rows[0].get('document'))
  return None
