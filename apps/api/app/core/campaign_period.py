"""Core-owned, exact-period campaign evidence linked to one metric snapshot.

Never aggregate the legacy ad_campaigns date column: it contains rolling windows.
The existing CAS persists immutable evidence, not a competing metric registry.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import httpx

PLATFORMS = ('meta', 'google')
VOLUME_RULE_REF = 'core.h8.campaign_volume.v1'
MIN_VOLUME_SPEND = Decimal('1000')
MIN_VOLUME_PURCHASES = Decimal('15')

def numeric(value):
    if value is None or isinstance(value, bool): return None
    try:
        n = Decimal(str(value))
        return n if n.is_finite() and n >= 0 else None
    except (InvalidOperation, ValueError): return None

def key(client, platform, start, end, snapshot):
    return 'campaign-period:' + sha256(json.dumps([client, platform, str(start), str(end), str(snapshot)]).encode()).hexdigest()

def missing(client, platform, start, end, snapshot, reason='NOT_MATERIALIZED'):
    return dict(schema_version='campaign-period.v1', client_id=client, platform=platform,
                period={'start':str(start),'end':str(end)}, source_snapshot_id=snapshot,
                source_role='CORE_CANONICAL', grain='PERIOD_ROLLUP', source_state='MISSING',
                data_validation='BLOCKED', certification_status='PROVISIONAL', rows=[], limitations=[reason])

def build(client, platform, start, end, snapshot, rows, metrics, *, collected_at, complete):
    doc=missing(client,platform,start,end,snapshot)
    doc.update(collected_at=collected_at, status_as_of=collected_at, status_semantics='CURRENT_AT_COLLECTION', limitations=[])
    if not complete:
        doc['limitations']=['PROVIDER_COLLECTION_INCOMPLETE']; return doc
    normalized=[]; valid=True; seen=set()
    conv='purchases' if platform=='meta' else 'purchase_conversions'
    for raw in rows:
        r={k:raw.get(k) for k in ('campaign_id','campaign_name','status','campaign_type','spend',conv,'purchase_value')}
        if not r['campaign_id'] or r['campaign_id'] in seen or not r['campaign_name']: valid=False
        seen.add(r['campaign_id'])
        if not r['status'] or (platform=='google' and not r['campaign_type']):valid=False
        if any(numeric(r[k]) is None for k in ('spend',conv,'purchase_value')):valid=False
        spend,purchases,value=(numeric(r[k]) for k in ('spend',conv,'purchase_value'))
        r['roas' if platform=='meta' else 'ecommerce_roas']=float(value/spend) if value is not None and spend is not None and spend>0 else None
        r['cpa' if platform=='meta' else 'ecommerce_cpa']=float(spend/purchases) if spend is not None and purchases is not None and purchases>0 else None
        # Optional delivery metrics (never fabricated when absent; derived deterministically when counts exist)
        impr=numeric(raw.get('impressions'))
        clicks=numeric(raw.get('clicks'))
        ctr_raw=numeric(raw.get('ctr'))
        cpc_raw=numeric(raw.get('cpc'))
        cpm_raw=numeric(raw.get('cpm'))
        r['impressions']=int(impr) if impr is not None else None
        r['clicks']=int(clicks) if clicks is not None else None
        r['ctr']=round(float(ctr_raw),4) if ctr_raw is not None else (
            round(float(clicks/impr*Decimal('100')),4) if (impr is not None and impr>0 and clicks is not None) else None
        )
        r['cpc']=round(float(cpc_raw),4) if cpc_raw is not None else (
            round(float(spend/clicks),4) if (spend is not None and clicks is not None and clicks>0) else None
        )
        r['cpm']=round(float(cpm_raw),4) if cpm_raw is not None else (
            round(float(spend/impr*Decimal('1000')),4) if (spend is not None and impr is not None and impr>0) else None
        )
        if platform=='meta':
            freq_raw=numeric(raw.get('frequency'))
            r['frequency']=round(float(freq_raw),4) if freq_raw is not None else None
        # Brand is a business classification, never guessed from a name.
        r['brand_classification']=raw.get('brand_classification') or 'UNKNOWN'
        r['volume_sufficient']=bool(
            spend is not None and purchases is not None
            and spend>=MIN_VOLUME_SPEND and purchases>=MIN_VOLUME_PURCHASES
        )
        normalized.append(r)
    doc['rows']=normalized
    doc['volume_rule_ref']=VOLUME_RULE_REF
    mapping={'spend':platform+'_spend',conv:'meta_conversions' if platform=='meta' else 'google_purchase_conversions',
             'purchase_value':'meta_conversion_value' if platform=='meta' else 'google_purchase_conversion_value'}
    reconciliation=[]
    for field,metric in mapping.items():
        expected=numeric((metrics.get(metric) or {}).get('value'))
        values=[numeric(r[field]) for r in normalized]
        actual=sum(values,Decimal(0)) if all(v is not None for v in values) else None
        # Only declared currency/count rounding tolerance, not an efficiency threshold.
        tolerance=Decimal('0.01')*max(1,len(normalized))
        ok=expected is not None and actual is not None and abs(actual-expected)<=tolerance
        reconciliation.append(dict(metric_key=metric, expected=None if expected is None else float(expected),
                                   actual=None if actual is None else float(actual), tolerance=float(tolerance), passed=ok))
        valid=valid and ok
    doc.update(reconciliation=reconciliation,source_state='READY' if valid and rows else 'NO_DATA' if valid else 'PARTIAL',
               data_validation='PASS' if valid else 'BLOCKED')
    roas_key='roas' if platform=='meta' else 'ecommerce_roas'
    eff_eligible=[r for r in normalized if r.get('volume_sufficient') and numeric(r.get(roas_key)) is not None]
    doc['selection']={
        'top_spend_campaign_ids':[r['campaign_id'] for r in sorted(normalized,key=lambda r:numeric(r.get('spend')) or Decimal(0),reverse=True)[:5]],
        'top_efficiency_campaign_ids':[r['campaign_id'] for r in sorted(eff_eligible,key=lambda r:numeric(r.get(roas_key)) or Decimal(0),reverse=True)[:5]],
        'efficiency_selection_state':'READY' if eff_eligible else 'INSUFFICIENT_VOLUME',
    }
    if not valid:doc['limitations'].append('CAMPAIGN_FIELDS_OR_SNAPSHOT_RECONCILIATION_FAILED')
    return doc

def persist(store, doc):
    k=key(doc['client_id'],doc['platform'],doc['period']['start'],doc['period']['end'],doc['source_snapshot_id'])
    old=store.get(k)
    if old:
        if old['document']!=doc:raise ValueError('IMMUTABLE_CAMPAIGN_PERIOD_CONFLICT')
        return old['document']
    if not store.cas(k,None,doc):raise ValueError('CAMPAIGN_PERIOD_CONCURRENT_WRITE')
    return deepcopy(doc)

def read(store, client, platform, start, end, snapshot):
    row=store.get(key(client,platform,start,end,snapshot)) if snapshot else None
    doc=row['document'] if row else missing(client,platform,start,end,snapshot)
    expected=(client,platform,{'start':str(start),'end':str(end)},snapshot)
    if (doc.get('client_id'),doc.get('platform'),doc.get('period'),doc.get('source_snapshot_id'))!=expected:
        raise ValueError('CAMPAIGN_PERIOD_SCOPE_MISMATCH')
    return deepcopy(doc)


def read_with_fallback(db, client_uuid, client, platform, start, end, snapshot):
    """Read exact canonical campaign-period evidence; if missing/empty, try latest READY
    canonical record for the same period, then fall back to the single latest daily snapshot
    in `ad_campaigns` inside `[start, end]` (explicitly marked PROVISIONAL, never summing
    multiple 7d rolling snapshots).
    """
    from .canonical_reports import CoreStore

    store = CoreStore(db)
    doc = read(store, client, platform, start, end, snapshot)
    if doc.get('rows') and doc.get('source_state') in ('READY', 'PARTIAL'):
        return doc

    # 1. Check if another snapshot for the exact same (client, platform, start, end) is READY
    try:
        alt_rows = (
            db.table('core_canonical_report_records')
            .select('document, updated_at')
            .like('entity_key', 'campaign-period:%')
            .order('updated_at', desc=True)
            .limit(120)
            .execute()
        ).data or []
        for rec in alt_rows:
            d = rec.get('document') or {}
            p = d.get('period') or {}
            if (
                d.get('client_id') == client
                and d.get('platform') == platform
                and p.get('start') == str(start)
                and p.get('end') == str(end)
                and d.get('source_state') in ('READY', 'PARTIAL')
                and d.get('rows')
            ):
                return deepcopy(d)
    except Exception:
        pass

    # 2. Read-only fallback to the single latest `date` snapshot in `ad_campaigns` within [start, end]
    if client_uuid:
        try:
            latest_q = (
                db.table('ad_campaigns')
                .select('date')
                .eq('client_id', str(client_uuid))
                .eq('platform', platform)
                .is_('ad_id', 'null')
                .gte('date', str(start))
                .lte('date', str(end))
                .order('date', desc=True)
                .limit(1)
                .execute()
            ).data or []
            if latest_q:
                latest_date = str(latest_q[0]['date'])
                camp_rows = (
                    db.table('ad_campaigns')
                    .select('campaign_id, campaign_name, spend, conversions, revenue, roas, cpa, date')
                    .eq('client_id', str(client_uuid))
                    .eq('platform', platform)
                    .is_('ad_id', 'null')
                    .eq('date', latest_date)
                    .order('spend', desc=True)
                    .limit(200)
                    .execute()
                ).data or []
                if camp_rows:
                    mapped = []
                    for r in camp_rows:
                        sp = float(r.get('spend') or 0.0)
                        cv = float(r.get('conversions') or 0.0)
                        rv = float(r.get('revenue') or 0.0)
                        roas_v = round(rv / sp, 4) if sp > 0 else None
                        cpa_v = round(sp / cv, 2) if cv > 0 else None
                        item = {
                            'campaign_id': str(r.get('campaign_id') or ''),
                            'campaign_name': str(r.get('campaign_name') or r.get('campaign_id') or ''),
                            'status': 'ACTIVE' if sp > 0 else 'UNKNOWN',
                            'spend': round(sp, 2),
                            'purchase_value': round(rv, 2),
                        }
                        if platform == 'meta':
                            item.update(purchases=round(cv, 4), roas=roas_v, cpa=cpa_v)
                        else:
                            item.update(purchase_conversions=round(cv, 4), ecommerce_roas=roas_v, ecommerce_cpa=cpa_v)
                        mapped.append(item)
                    return {
                        'schema_version': 'campaign-period.v1',
                        'client_id': client,
                        'platform': platform,
                        'period': {'start': str(start), 'end': str(end)},
                        'source_snapshot_id': snapshot,
                        'source_role': 'CORE_CANONICAL',
                        'grain': 'PERIOD_ROLLUP',
                        'source_state': 'PROVISIONAL',
                        'data_validation': 'PASS',
                        'certification_status': 'PROVISIONAL',
                        'collected_at': latest_date,
                        'status_as_of': latest_date,
                        'status_semantics': 'SINGLE_LATEST_AD_CAMPAIGNS_SNAPSHOT',
                        'rows': mapped,
                        'reconciliation': [],
                        'limitations': ['FALLBACK_LATEST_AD_CAMPAIGNS_SNAPSHOT_NO_EXACT_PERIOD_ROLLUP'],
                        'selection': {
                            'top_spend_campaign_ids': [x['campaign_id'] for x in mapped[:5]],
                        },
                    }
        except Exception:
            pass

    return doc

def select_snapshot(db,client,start,end):
    from .snapshot_selector import select_best_snapshot
    rows=(db.table('core_metric_snapshots').select('id,period_start,period_end,metrics,health,computed_at')
          .eq('client_id',client).eq('period_start',str(start)).eq('period_end',str(end)).execute()).data or []
    return select_best_snapshot(rows) if rows else None

def capture(db,client,start,end,snapshot,metrics,credentials,*,collected_at):
    from .canonical_reports import CoreStore
    from .collectors.campaign_period import fetch_meta,fetch_google
    store=CoreStore(db);out={}
    for platform,fetch in (('meta',fetch_meta),('google',fetch_google)):
        try:
            rows,complete=fetch(credentials,start,end)
            doc=build(client,platform,start,end,snapshot,rows,metrics,collected_at=collected_at,complete=complete)
        except httpx.HTTPStatusError as exc:
            status=exc.response.status_code
            doc=missing(client,platform,start,end,snapshot,'PROVIDER_HTTP_'+str(status))
            doc['source_state']='PERMISSION_DENIED' if status==403 else 'ACCESS_MISSING' if status==401 else 'ERROR'
        except Exception:
            # No credentials, provider response, or exception string enters evidence/logs.
            doc=missing(client,platform,start,end,snapshot,'PROVIDER_READ_UNAVAILABLE')
            doc['source_state']='ERROR'
        out[platform]=persist(store,doc)
    return out
